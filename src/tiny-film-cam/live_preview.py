"""On-demand, non-recording viewfinder for the local Wi-Fi web app."""

from __future__ import annotations

import inspect
import logging
from concurrent.futures import Future
from contextlib import contextmanager
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from threading import Condition, Lock, Thread
from time import monotonic
from typing import Callable

from camera import (
    PICAMERA_ARRAY_FORMAT,
    CameraBusyError,
    CameraCaptureError,
    CaptureSettings,
    _camera_controls,
    _image_from_picamera_frame,
    _open_camera,
    _output_path,
    _rotate_image,
    capture_has_priority,
    capture_output_dir_from_env,
    capture_photos,
    capture_settings_from_env,
    env_bool,
    locked_preview_camera,
    save_photo,
)
from warm_camera import PREVIEW_SIZE, WarmCamera

PREVIEW_FPS = 20
BURST_IDLE_SECONDS = 3.0
PREVIEW_IDLE_SECONDS = 2.0
PREVIEW_WAIT_SECONDS = 2.5
FIRST_FRAME_WAIT_SECONDS = 8.0


@contextmanager
def _jpeg_camera(project_root: Path):
    try:
        from picamera2 import Picamera2
    except ImportError as exc:
        raise CameraCaptureError("Live preview needs Picamera2 on the Pi.") from exc

    if (
        env_bool("TINY_FILM_FAST_CAMERA", True)
        and hasattr(Picamera2, "capture_request")
        and "flush" in inspect.signature(Picamera2.capture_request).parameters
    ):
        camera = _open_camera(Picamera2)
        try:
            session = WarmCamera(camera, project_root)
            session.start()
        except Exception as exc:
            camera.close()
            logging.warning("Dual stream unavailable, using separate stills: %s", exc)
        else:
            try:
                yield session
            finally:
                try:
                    session.stop_preview()
                finally:
                    camera.close()
            return

    settings = capture_settings_from_env(project_root)
    picam2 = _open_camera(Picamera2)
    started = False
    try:
        controls = _camera_controls(settings)
        controls["FrameRate"] = float(PREVIEW_FPS)
        config = picam2.create_preview_configuration(
            main={"size": PREVIEW_SIZE, "format": PICAMERA_ARRAY_FORMAT},
            controls=controls,
            buffer_count=3,
            queue=False,
        )
        picam2.configure(config)
        picam2.start()
        started = True

        def read_frame() -> bytes:
            image = _image_from_picamera_frame(picam2.capture_array("main"))
            image = _rotate_image(image, settings.rotation)
            with BytesIO() as jpeg:
                image.save(jpeg, format="JPEG", quality=70)
                return jpeg.getvalue()

        yield read_frame
    finally:
        try:
            if started:
                picam2.stop()
        finally:
            picam2.close()


@dataclass
class _Shot:
    settings: CaptureSettings
    result: Future
    cold: bool


class LivePreview:
    """Share one sensor between the viewfinder and both shutters."""

    def __init__(self, project_root: Path):
        self.project_root = project_root
        self.output_dir = capture_output_dir_from_env(project_root)
        self._condition = Condition()
        self._worker: Thread | None = None
        self._last_request = 0.0
        self._waiting = 0
        self._frame: bytes | None = None
        self._frame_time = 0.0
        self._error: CameraCaptureError | None = None
        self._shot: _Shot | None = None
        self._saving = Lock()
        self._keep_until = 0.0
        self._closed = False
        self.last_capture_mode = None
        self.last_metadata = {}

    def _start(self):
        if self._closed:
            raise CameraCaptureError("Camera service is closing")
        if self._worker is None:
            self._error = None
            self._frame = None
            self._worker = Thread(target=self._run, name="live-preview", daemon=True)
            self._worker.start()

    def close(self):
        with self._condition:
            self._closed = True
            worker = self._worker
            self._condition.notify_all()
        if worker:
            worker.join()
        with self._saving:
            pass

    def capture(
        self, settings: CaptureSettings, on_captured: Callable[[], None] | None = None
    ) -> list[Path]:
        # The caller (HTTP or GPIO worker) saves independently of the sensor
        # thread. Only one full-size array can be in processing at a time.
        with self._saving:
            self.last_metadata = {}
            self.last_capture_mode = "fallback"
            defaults = capture_settings_from_env(self.project_root)
            if (
                settings.exposure_brackets
                or settings.output_dir != self.output_dir
                or (settings.width, settings.height) != (defaults.width, defaults.height)
                or not env_bool("TINY_FILM_FAST_CAMERA", True)
            ):
                return capture_photos(settings, on_captured)
            with self._condition:
                shot = _Shot(settings, Future(), self._worker is None)
                self._start()
                self._shot = shot
                self._condition.notify_all()
            frame = shot.result.result()
            if frame is None:
                return capture_photos(settings, on_captured)
            try:
                if on_captured:
                    on_captured()
                path = _output_path(settings)
                image = _image_from_picamera_frame(frame)
                del frame, shot
                save_photo(image, settings, path)
                return [path]
            finally:
                with self._condition:
                    self._keep_until = monotonic() + BURST_IDLE_SECONDS
                    self._condition.notify_all()

    def frame(self) -> bytes:
        with self._condition:
            now = monotonic()
            self._last_request = now
            self._start()
            self._condition.notify_all()
            worker = self._worker
            # Importing Picamera2 on a cold Zero can outlast the preview idle timer.
            timeout = FIRST_FRAME_WAIT_SECONDS if self._frame is None else PREVIEW_WAIT_SECONDS
            self._waiting += 1
            try:
                self._condition.wait_for(
                    lambda: self._worker is not worker or self._frame_time >= now,
                    timeout=timeout,
                )
            finally:
                self._waiting -= 1
                self._last_request = monotonic()
            if self._worker is not worker and self._error is not None:
                raise self._error
            if self._worker is worker and self._frame is not None and self._frame_time >= now:
                return self._frame
            raise CameraBusyError("Waiting for the camera.")

    def _run(self) -> None:
        error = None
        try:
            with (
                locked_preview_camera(self.output_dir),
                _jpeg_camera(self.project_root) as read_frame,
            ):
                self._serve(read_frame)
        except BlockingIOError:
            error = CameraBusyError("Photo or video capture is in progress.")
        except CameraCaptureError as exc:
            error = exc
        except Exception as exc:
            error = CameraCaptureError(f"Live preview could not start or read the camera: {exc}")
        finally:
            with self._condition:
                self._frame = None
                self._error = error
                self._worker = None
                if self._shot is not None:
                    self._shot.result.set_result(None)
                    self._shot = None
                self._condition.notify_all()

    def _serve(self, session):
        warm = isinstance(session, WarmCamera)
        while not capture_has_priority(self.output_dir):
            with self._condition:
                now = monotonic()
                shot = self._shot
                live = self._waiting > 0 or now - self._last_request < PREVIEW_IDLE_SECONDS
                if shot is not None:
                    if not warm:
                        return
                    self._shot = None
                elif self._closed or not (live or now < self._keep_until):
                    return

            if shot is not None:
                try:
                    array, waited, metadata = session.acquire(shot.settings)
                    self.last_capture_mode = (
                        "cold" if shot.cold else "settling" if waited else "warm"
                    )
                    self.last_metadata = {
                        k: metadata[k]
                        for k in (
                            "ExposureTime",
                            "LensPosition",
                            "AnalogueGain",
                            "ColourGains",
                            "SensorTimestamp",
                        )
                        if k in metadata
                    }
                    if "AfState" in metadata:
                        self.last_metadata["AfState"] = int(metadata["AfState"])
                    # A filtered save can take longer than the entire idle window.
                    self._keep_until = float("inf")
                    shot.result.set_result(array)
                    del array, shot
                except Exception as exc:
                    shot.result.set_exception(exc)
                    raise
                continue

            if warm:
                session.follow_switch()
            if live:
                jpeg = session()
                if capture_has_priority(self.output_dir):
                    raise CameraBusyError("Photo or video capture is in progress.")
                with self._condition:
                    self._frame = jpeg
                    self._frame_time = monotonic()
                    self._condition.notify_all()
            elif warm:
                session.stop_preview()
            interval = 1.0 / PREVIEW_FPS if live else 0.1
            with self._condition:
                if self._shot is None and not self._closed:
                    self._condition.wait_for(
                        lambda: (
                            self._shot is not None
                            or self._closed
                            or (not live and self._last_request > now)
                        ),
                        timeout=max(0.0, interval - (monotonic() - now)),
                    )

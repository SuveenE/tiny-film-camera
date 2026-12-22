"""On-demand, non-recording viewfinder for the local Wi-Fi web app."""

from __future__ import annotations

from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
from threading import Condition, Thread
from time import monotonic, sleep

from camera import (
    PICAMERA_ARRAY_FORMAT,
    CameraBusyError,
    CameraCaptureError,
    _camera_controls,
    _image_from_picamera_frame,
    _open_camera,
    _rotate_image,
    capture_has_priority,
    capture_output_dir_from_env,
    capture_settings_from_env,
    locked_preview_camera,
)

PREVIEW_SIZE = (640, 360)
PREVIEW_FPS = 6
PREVIEW_IDLE_SECONDS = 2.0
PREVIEW_WAIT_SECONDS = 2.5


@contextmanager
def _jpeg_camera(project_root: Path):
    try:
        from picamera2 import Picamera2
    except ImportError as exc:
        raise CameraCaptureError("Live preview needs Picamera2 on the Pi.") from exc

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


class LivePreview:
    """Keep one camera session open only while browsers ask for frames."""

    def __init__(self, project_root: Path):
        self.project_root = project_root
        self.output_dir = capture_output_dir_from_env(project_root)
        self._condition = Condition()
        self._worker: Thread | None = None
        self._last_request = 0.0
        self._frame: bytes | None = None
        self._frame_time = 0.0
        self._error: CameraCaptureError | None = None

    def frame(self) -> bytes:
        with self._condition:
            now = monotonic()
            self._last_request = now
            if self._worker is None:
                self._error = None
                self._frame = None
                self._worker = Thread(target=self._run, name="live-preview", daemon=True)
                self._worker.start()
            worker = self._worker
            self._condition.wait_for(
                lambda: self._worker is not worker or self._frame_time >= now,
                timeout=PREVIEW_WAIT_SECONDS,
            )
            if self._worker is not worker and self._error is not None:
                raise self._error
            if (
                self._worker is worker
                and self._frame is not None
                and self._frame_time >= now
            ):
                return self._frame
            raise CameraBusyError("Waiting for the camera.")

    def _run(self) -> None:
        error = None
        try:
            with (
                locked_preview_camera(self.output_dir),
                _jpeg_camera(self.project_root) as read_frame,
            ):
                while True:
                    with self._condition:
                        if monotonic() - self._last_request >= PREVIEW_IDLE_SECONDS:
                            break
                    if capture_has_priority(self.output_dir):
                        raise CameraBusyError("Photo or video capture is in progress.")
                    started = monotonic()
                    frame = read_frame()
                    if capture_has_priority(self.output_dir):
                        raise CameraBusyError("Photo or video capture is in progress.")
                    with self._condition:
                        self._frame = frame
                        self._frame_time = monotonic()
                        self._condition.notify_all()
                    sleep(max(0.0, 1.0 / PREVIEW_FPS - (monotonic() - started)))
        except BlockingIOError:
            error = CameraBusyError("Photo or video capture is in progress.")
        except CameraCaptureError as exc:
            error = exc
        except Exception as exc:
            error = CameraCaptureError(
                f"Live preview could not start or read the camera: {exc}"
            )
        finally:
            with self._condition:
                self._frame = None
                self._error = error
                self._worker = None
                self._condition.notify_all()

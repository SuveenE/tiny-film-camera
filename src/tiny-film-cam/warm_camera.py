"""One still-mode sensor session with a separate, disposable viewfinder stream."""

from __future__ import annotations

import logging
from dataclasses import replace
from io import BufferedIOBase, BytesIO
from threading import Condition
from time import monotonic, sleep

from camera import (
    PICAMERA_ARRAY_FORMAT,
    CaptureSettings,
    _camera_controls,
    capture_settings_from_env,
    env_bool,
    resolve_photo_capture_settings,
)
from photo_filters import selected_photo_filter_from_cache

PREVIEW_SIZE = (640, 360)
LOG = logging.getLogger(__name__)


class LatestJPEG(BufferedIOBase):
    """Never block the camera encoder on a slow network client."""

    def __init__(self):
        super().__init__()
        self.condition = Condition()
        self.frame = None

    def writable(self):
        return True

    def write(self, data):
        with self.condition:
            self.frame = bytes(data)
            self.condition.notify()
        return len(data)

    def read_next(self):
        with self.condition:
            self.frame = None
            self.condition.wait_for(lambda: self.frame is not None, timeout=0.65)
            return self.frame


def preview_jpeg(yuv, rotation):
    import numpy as np

    width, height = PREVIEW_SIZE
    stride = yuv.shape[1]
    planes = yuv.reshape(-1, stride // 2)
    y = yuv[:height, :width]
    u = planes[2 * height : 5 * height // 2, : width // 2]
    v = planes[5 * height // 2 : 3 * height, : width // 2]
    turns = -(rotation // 90)
    y, u, v = (np.ascontiguousarray(np.rot90(p, turns)) for p in (y, u, v))
    try:
        from simplejpeg import encode_jpeg_yuv_planes
    except ImportError:
        pass
    else:
        try:
            return encode_jpeg_yuv_planes(y, u, v, 70)
        except (TypeError, ValueError):
            pass
    from PIL import Image

    size = (y.shape[1], y.shape[0])
    channels = [Image.fromarray(p).resize(size, Image.Resampling.NEAREST) for p in (y, u, v)]
    with BytesIO() as out:
        Image.merge("YCbCr", channels).save(out, "JPEG", quality=70)
        return out.getvalue()


class WarmCamera:
    def __init__(self, picam, project_root):
        self.picam = picam
        self.root = project_root
        self.settings = capture_settings_from_env(project_root)
        self.encoder = None
        self.hardware = self.settings.rotation == 0 and env_bool("TINY_FILM_MJPEG_HARDWARE", False)
        self.last_check = 0.0
        self.controls = _camera_controls(self.selected())
        self.ready_since = 0.0

    def selected(self):
        return replace(self.settings, photo_filter=selected_photo_filter_from_cache(self.root))

    def start(self):
        main = {"format": PICAMERA_ARRAY_FORMAT}
        if self.settings.width and self.settings.height:
            main["size"] = (self.settings.width, self.settings.height)
        # Keep the sensor mode, noise reduction and exposure range of a still.
        # A preview frame rate limit here would also cap exposure in low light.
        config = self.picam.create_still_configuration(
            main=main,
            lores={"size": PREVIEW_SIZE, "format": "YUV420"},
            controls=self.controls.copy(),
            buffer_count=2,
            queue=False,
        )
        self.picam.configure(config)
        self.picam.start()
        self.ready_since = monotonic()

    def prepare(self, settings):
        controls = _camera_controls(settings)
        if controls != self.controls:
            self.picam.set_controls(controls)
            self.controls = controls
            self.ready_since = monotonic()

    def follow_switch(self):
        if monotonic() - self.last_check >= 0.1:
            self.prepare(self.selected())
            self.last_check = monotonic()

    def stop_preview(self):
        if self.encoder is not None:
            self.picam.stop_encoder(self.encoder)
            self.encoder = None

    def __call__(self):
        if self.hardware:
            if self.encoder is None:
                try:
                    from picamera2.encoders import MJPEGEncoder
                    from picamera2.outputs import FileOutput

                    self.sink = LatestJPEG()
                    encoder = MJPEGEncoder()
                    self.picam.start_encoder(encoder, FileOutput(self.sink), name="lores")
                    self.encoder = encoder
                except (ImportError, RuntimeError, OSError, ValueError, TypeError) as exc:
                    LOG.warning("Using software viewfinder JPEG: %s", exc)
                    self.hardware = False
            if self.encoder is not None:
                data = self.sink.read_next()
                if data:
                    return data
                self.stop_preview()
                self.hardware = False
                LOG.warning("MJPEG encoder produced no frames. Using software JPEG.")
        return preview_jpeg(self.picam.capture_array("lores"), self.settings.rotation)

    def acquire(self, settings: CaptureSettings):
        settings = resolve_photo_capture_settings(settings)
        self.prepare(settings)
        remaining = self.ready_since + settings.warmup_seconds - monotonic()
        if remaining > 0:
            sleep(remaining)
        if settings.awb_lock:
            self.picam.set_controls({"AwbEnable": False})
        try:
            # Picamera2 flush excludes frames whose exposure started before the press.
            focus_deadline = monotonic() + 0.5
            while True:
                request = self.picam.capture_request(flush=True)
                try:
                    metadata = request.get_metadata()
                    # AfStateScanning is 1. Never spin indefinitely in poor light.
                    if (
                        settings.focus_mode == "continuous"
                        and int(metadata.get("AfState", 0)) == 1
                        and monotonic() < focus_deadline
                    ):
                        continue
                    frame = request.make_array("main")
                    break
                finally:
                    request.release()
        finally:
            if settings.awb_lock:
                self.picam.set_controls({"AwbEnable": True})
        return frame, remaining > 0, metadata

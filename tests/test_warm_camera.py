from __future__ import annotations

import os
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src/tiny-film-cam"))
import camera
from filter_variants import filter_source_path
from live_preview import LivePreview
from warm_camera import WarmCamera, preview_jpeg


class Sensor:
    opened = []

    def __init__(self):
        self.controls = []
        self.opened.append(self)
        self.releases = 0
        self.closed = False

    def create_still_configuration(self, **kwargs):
        return kwargs

    def configure(self, config):
        self.config = config

    def start(self):
        pass

    def set_controls(self, controls):
        self.controls.append(controls)

    def close(self):
        self.closed = True

    def capture_array(self, name):
        assert name == "lores"
        return np.full((540, 640), 128, dtype=np.uint8)

    def capture_request(self, *, flush):
        assert flush is True
        return self

    def make_array(self, name):
        assert name == "main"
        return np.arange(32 * 24 * 3, dtype=np.uint8).reshape(24, 32, 3)

    def get_metadata(self):
        return {"SensorTimestamp": 42, "AfState": 2}

    def release(self):
        self.releases += 1


class WarmTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(
            patch.dict(
                os.environ,
                {"TINY_FILM_CAPTURE_ROTATION": "0", "TINY_FILM_MJPEG_HARDWARE": "0"},
                clear=True,
            )
        )
        self.enterContext(patch.dict(sys.modules, picamera2=SimpleNamespace(Picamera2=Sensor)))
        Sensor.opened.clear()
        self.live = LivePreview(self.root)
        self.addCleanup(self.live.close)
        self.settings = replace(camera.capture_settings_from_env(self.root), warmup_seconds=0)

    def test_one_owner_keeps_stills_full_size_and_preview_independent(self):
        with Image.open(BytesIO(self.live.frame())) as preview:
            self.assertEqual(preview.size, (640, 360))
        captured = []
        for i in range(2):
            (photo,) = self.live.capture(self.settings, lambda: captured.append(i))
            with Image.open(photo) as image:
                self.assertEqual(image.size, (32, 24))
                image.load()
        self.assertEqual(len(Sensor.opened), 1)
        (sensor,) = Sensor.opened
        self.assertEqual(sensor.releases, 2)
        self.assertEqual(sensor.config["main"], {"format": "RGB888"})
        self.assertNotIn("FrameRate", sensor.config["controls"])
        self.assertEqual(sensor.controls[-1], {"AwbEnable": True})
        self.assertEqual(captured, [0, 1])
        self.live.close()
        self.assertTrue(sensor.closed)

    def test_changing_profile_resets_warmup_and_reuse_skips_it(self):
        sensor = Sensor()
        session = WarmCamera(sensor, self.root)
        with patch("warm_camera.monotonic", return_value=10.0), patch("warm_camera.sleep") as wait:
            session.start()
            session.prepare(replace(self.settings, photo_filter="cool"))
            settings = replace(self.settings, photo_filter="cool", warmup_seconds=None)
            session.acquire(settings)
            wait.assert_called_once_with(4.0)
        with patch("warm_camera.monotonic", return_value=15.0), patch("warm_camera.sleep") as wait:
            session.acquire(settings)
            wait.assert_not_called()
        self.assertEqual(sensor.controls[0]["ExposureValue"], 0.0)

    def test_each_save_restarts_three_second_idle_window(self):
        with patch("live_preview.monotonic", return_value=100.0) as clock:
            self.live.capture(self.settings)
            worker = self.live._worker
            clock.return_value = 102.9
            worker.join(0.2)
            self.live.capture(self.settings)
            self.assertEqual(self.live.last_capture_mode, "warm")
            self.assertEqual(len(Sensor.opened), 1)

            clock.return_value = 105.8
            worker.join(0.2)
            self.assertFalse(Sensor.opened[0].closed)
            clock.return_value = 106.0
            worker.join(1)
            self.assertTrue(Sensor.opened[0].closed)

    def test_slow_save_keeps_camera_until_idle_after_completion(self):
        started, release = Event(), Event()

        def delay_save(*args):
            started.set()
            release.wait(3)

        with (
            patch("live_preview.BURST_IDLE_SECONDS", 0.05),
            patch("live_preview.save_photo", side_effect=delay_save),
            ThreadPoolExecutor(1) as pool,
        ):
            job = pool.submit(self.live.capture, self.settings)
            self.assertTrue(started.wait(2))
            worker = self.live._worker
            try:
                worker.join(0.3)
                self.assertFalse(Sensor.opened[0].closed)
            finally:
                release.set()
            job.result(2)
            self.live.capture(self.settings)
            self.assertEqual(len(Sensor.opened), 1)
            worker.join(2)
            self.assertTrue(Sensor.opened[0].closed)

    def test_save_does_not_stop_preview_and_failure_is_reported(self):
        started, release = Event(), Event()

        def fail(*args):
            started.set()
            release.wait(3)
            raise OSError("disk full")

        with patch("live_preview.save_photo", side_effect=fail), ThreadPoolExecutor(1) as pool:
            job = pool.submit(self.live.capture, self.settings)
            self.assertTrue(started.wait(2))
            try:
                self.assertTrue(self.live.frame().startswith(b"\xff\xd8"))
            finally:
                release.set()
            with self.assertRaisesRegex(OSError, "disk full"):
                job.result(2)
        self.assertTrue(self.live.capture(self.settings)[0].is_file())

    def test_error_releases_request_and_never_retries_acquired_shot(self):
        with (
            patch.object(Sensor, "make_array", side_effect=RuntimeError("failed frame")),
            patch("live_preview.capture_photos") as fallback,
        ):
            with self.assertRaisesRegex(RuntimeError, "failed frame"):
                self.live.capture(self.settings)
            fallback.assert_not_called()
        self.live.close()
        self.assertEqual(Sensor.opened[0].releases, 1)
        self.assertTrue(Sensor.opened[0].closed)

    def test_brackets_and_disabled_session_stay_on_direct_path(self):
        with patch("live_preview.capture_photos", return_value=[Path("ok")]) as direct:
            self.live.capture(replace(self.settings, exposure_brackets=(0, 1)))
            os.environ["TINY_FILM_FAST_CAMERA"] = "0"
            self.live.capture(self.settings)
            self.assertEqual(direct.call_count, 2)
        self.assertFalse(Sensor.opened)

    def test_refocusing_drops_scanning_request_before_using_pixels(self):
        states = [{"AfState": 1}, {"AfState": 2, "SensorTimestamp": 888}]
        with patch.object(Sensor, "get_metadata", side_effect=states):
            self.live.capture(self.settings)
        self.assertEqual(self.live.last_metadata["SensorTimestamp"], 888)
        self.assertEqual(Sensor.opened[0].releases, 2)

    def test_unavailable_dual_stream_falls_back_without_reducing_stills(self):
        with (
            patch.object(WarmCamera, "start", side_effect=RuntimeError("CMA")),
            patch.object(Sensor, "create_preview_configuration", create=True),
            patch.object(Sensor, "stop", create=True),
            patch("live_preview.capture_photos", return_value=[Path("ok")]) as direct,
        ):
            self.assertEqual(self.live.capture(self.settings), [Path("ok")])
            self.assertEqual(self.live.last_capture_mode, "fallback")
            direct.assert_called_once_with(self.settings, None)
        self.assertTrue(all(s.closed for s in Sensor.opened))

    def test_external_camera_intent_releases_a_warm_session(self):
        self.live.capture(self.settings)
        with camera._locked_camera(self.settings.output_dir):
            self.assertTrue(Sensor.opened[0].closed)
        self.live.capture(self.settings)
        self.assertEqual(len(Sensor.opened), 2)

    def test_preview_rotations_and_stride(self):
        padded = np.full((540, 672), 128, dtype=np.uint8)
        padded[:180, :640] = 230
        for angle in (0, 90, 180, 270):
            with Image.open(BytesIO(preview_jpeg(padded, angle))) as im:
                self.assertEqual(im.size, (640, 360) if angle % 180 == 0 else (360, 640))
                self.assertEqual(im.getpixel((10, 10))[0] > 190, angle in (0, 270))

    def test_saved_pixels_and_original_match_previous_rgb_pipeline(self):
        from photo_filters import apply_photo_filter

        frame = Sensor().make_array("main")
        for look in ("normal", "black_and_white", "cool"):
            for rotation in (0, 90, 180, 270):
                original = Image.fromarray(frame[:, :, [2, 1, 0]], "RGB")
                original = camera._rotate_image(original, rotation)
                settings = replace(self.settings, rotation=rotation, photo_filter=look)
                (photo,) = self.live.capture(settings)
                expected = BytesIO()
                apply_photo_filter(original, look).save(expected, "JPEG", quality=95)
                self.assertEqual(photo.read_bytes(), expected.getvalue())
                if look != "normal":
                    raw = BytesIO()
                    original.save(raw, "JPEG", quality=95)
                    self.assertEqual(filter_source_path(photo).read_bytes(), raw.getvalue())

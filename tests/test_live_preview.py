from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread
import unittest
from unittest.mock import patch

SOURCE_ROOT = Path(__file__).resolve().parents[1] / "src" / "tiny-film-cam"
if str(SOURCE_ROOT) not in sys.path:
    sys.path.insert(0, str(SOURCE_ROOT))

from camera import CameraBusyError, CameraCaptureError, _locked_camera
from live_preview import LivePreview


class LivePreviewTest(unittest.TestCase):
    def setUp(self) -> None:
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.preview = LivePreview(Path(folder.name))
        self.preview.output_dir = Path(folder.name) / "captures"
        self.opened = 0
        self.closed = Event()

        @contextmanager
        def fake_camera(_project_root):
            self.opened += 1
            frames = iter(range(100))
            try:
                yield lambda: f"frame {next(frames)}".encode()
            finally:
                self.closed.set()

        fake = patch("live_preview._jpeg_camera", fake_camera)
        fake.start()
        self.addCleanup(fake.stop)
        self.addCleanup(self.join_preview)

    def join_preview(self) -> None:
        worker = self.preview._worker
        if worker is not None:
            worker.join(timeout=4)
            self.assertFalse(worker.is_alive())

    def test_reuses_sensor_and_releases_it_after_polling_stops(self) -> None:
        first = self.preview.frame()
        second = self.preview.frame()
        self.assertNotEqual(first, second)
        self.assertEqual(self.opened, 1)
        self.assertTrue(self.closed.wait(4))
        self.assertEqual(list(self.preview.output_dir.glob("*.jpg")), [])

    def test_first_request_survives_startup_longer_than_idle_deadline(self) -> None:
        with patch("live_preview.PREVIEW_IDLE_SECONDS", 0):
            self.assertEqual(self.preview.frame(), b"frame 0")
            self.assertTrue(self.closed.wait(1))
            self.assertEqual(self.opened, 1)

    def test_capture_preempts_preview_and_preview_can_resume(self) -> None:
        self.preview.frame()
        capturing = Event()
        release = Event()

        def capture():
            with _locked_camera(self.preview.output_dir):
                capturing.set()
                release.wait(4)

        worker = Thread(target=capture, daemon=True)
        worker.start()
        try:
            self.assertTrue(capturing.wait(1.5))
            self.assertTrue(self.closed.is_set())
            self.join_preview()
            with self.assertRaises(CameraBusyError):
                self.preview.frame()
        finally:
            release.set()
            worker.join(timeout=2)

        self.assertTrue(self.preview.frame().startswith(b"frame"))
        self.assertEqual(self.opened, 2)

    def test_camera_error_releases_lock(self) -> None:
        broken = RuntimeError("sensor unavailable")
        with patch("live_preview._jpeg_camera", side_effect=broken):
            with self.assertRaisesRegex(CameraCaptureError, "sensor unavailable"):
                self.preview.frame()
        self.assertTrue(self.preview.frame().startswith(b"frame"))

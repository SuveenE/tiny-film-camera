from __future__ import annotations

import json
import sys
import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src/tiny-film-cam"))

import benchmark_camera as bench
import camera
from capture_metadata import write_photo_filter_metadata
from filter_variants import filter_source_path
from photo_filters import selected_photo_filter_from_cache


class BenchmarkTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.tick = 0
        self.sample = BytesIO()
        Image.new("RGB", (32, 16), "red").save(self.sample, format="JPEG")
        self.settings = camera.CaptureSettings(output_dir=self.root, keep_filter_source=True)
        self.looks = []

    def next_frame(self):
        self.tick += 0.25
        return self.sample.getvalue()

    def save(self, settings, on_captured):
        self.assertEqual(selected_photo_filter_from_cache(self.root), settings.photo_filter)
        self.looks.append(settings.photo_filter)
        self.tick += 0.25
        on_captured()
        self.tick += 0.5
        path = self.root / f"{len(self.looks)}.jpg"
        path.write_bytes(self.sample.getvalue())
        write_photo_filter_metadata(path, settings.photo_filter)
        if settings.keep_filter_source and settings.photo_filter != "normal":
            filter_source_path(path).write_bytes(self.sample.getvalue())
        return [path]

    def measure(self, side):
        live = SimpleNamespace(
            frame=self.next_frame, capture=self.save, last_capture_mode="warm", close=lambda: None
        )
        with (
            patch.object(bench, "monotonic", side_effect=lambda: self.tick),
            patch.object(bench, "machine", return_value={}),
            patch.object(camera, "capture_settings_from_env", return_value=self.settings),
            patch.object(camera, "capture_photos", side_effect=self.save),
            patch("live_preview.LivePreview", return_value=live),
        ):
            return dict(bench.measure(self.root, side, repeat_cool=True), side=side)

    def test_capture_and_save_have_separate_clocks_and_profile_state(self):
        row = self.measure("candidate")
        self.assertEqual(self.looks, ["normal", "normal", "black_and_white", "cool", "cool"])
        self.assertEqual(row["preview"]["first_ms"], 250)
        self.assertEqual(row["preview"]["fps"], 4)
        self.assertEqual(row["shots"]["normal"]["acquired_ms"], 250)
        self.assertEqual(row["shots"]["normal"]["saved_ms"], 750)
        self.assertEqual(row["shots"]["cool"]["source"]["size"], [32, 16])
        self.assertIsNone(row["shots"]["cold_normal"]["source"])

    def test_mismatched_jpeg_or_missing_samples_suppress_speedup(self):
        left, right = self.measure("baseline"), self.measure("candidate")
        samples = [left, right] * 5
        summary = bench.summarize(samples)
        self.assertTrue(summary["matched_settings_and_jpegs"])
        self.assertEqual(summary["metrics"]["cool.saved_ms"]["speedup"], 1)
        for incomplete in ([left, right], samples + [{"error": "missing frame"}]):
            self.assertNotIn("speedup", bench.summarize(incomplete)["metrics"]["cool.saved_ms"])
        right["shots"]["cool"]["mode"] = "fallback"
        self.assertNotIn("speedup", bench.summarize(samples)["metrics"]["cool.saved_ms"])
        right["shots"]["cool"]["source"]["tables"] = "changed"
        self.assertFalse(bench.summarize(samples)["matched_settings_and_jpegs"])

    def test_cli_alternates_checkouts_and_preserves_existing_report(self):
        (self.root / "src/tiny-film-cam").mkdir(parents=True)
        (self.root / "src/tiny-film-cam/camera.py").touch()
        report = self.root / "report.json"
        args = ["script", "--baseline", str(self.root), "--runs", "2", "--output", str(report)]
        with (
            patch.object(sys, "argv", args),
            patch("builtins.print"),
            patch.object(bench, "run_sample", side_effect=lambda *a: self.measure(a[2])),
        ):
            self.assertEqual(bench.main(), 0)
            rows = json.loads(report.read_text())["samples"]
            self.assertEqual([row["side"] for row in rows], ["baseline", "candidate"] * 2)
            with self.assertRaises(FileExistsError):
                bench.main()

    def test_rejects_corrupt_jpeg(self):
        path = self.root / "unreadable.jpg"
        path.write_bytes(self.sample.getvalue()[:-25])
        with self.assertRaises(OSError):
            bench.inspect_jpeg(path)


if __name__ == "__main__":
    unittest.main()

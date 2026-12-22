from __future__ import annotations

from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from PIL import Image

SOURCE_ROOT = Path(__file__).resolve().parents[1] / "src" / "tiny-film-cam"
if str(SOURCE_ROOT) not in sys.path:
    sys.path.insert(0, str(SOURCE_ROOT))

from camera import CaptureSettings, _capture_and_save_image
from capture_metadata import read_capture_metadata
from filter_variants import FilterVariantsUnavailable, filter_source_path, save_filter_variants
import web


class FilterVariantsTest(unittest.TestCase):
    def setUp(self) -> None:
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path = web.captures_root(self.root) / "2026-12-22/shot.jpg"
        self.path.parent.mkdir(parents=True)

    def make_shot(self, photo_filter, keep_source):
        camera = Mock()
        color = Image.new("RGB", (20, 30), (209, 85, 51))
        with patch("camera._image_from_picamera_frame", return_value=color):
            _capture_and_save_image(
                camera, CaptureSettings(rotation=90, photo_filter=photo_filter,
                                        keep_filter_source=keep_source),
                self.path, None,
            )
        camera.capture_array.assert_called_once_with("main")

    def test_color_variants_of_bw_come_from_the_same_ungraded_capture(self) -> None:
        self.make_shot("black_and_white", True)
        original_bytes = self.path.read_bytes()
        self.assertEqual(web.iter_capture_images(self.root), [self.path])
        self.assertIsNone(web.get_capture_image_by_relative_path(
            self.root, "2026-12-22/" + filter_source_path(self.path).name
        ))
        bw, normal, cool = save_filter_variants(self.path, 95)
        self.assertEqual(bw, self.path)
        self.assertEqual(bw.read_bytes(), original_bytes)
        for variant, expected_look in ((normal, "normal"), (cool, "cool")):
            with Image.open(variant) as image:
                self.assertEqual(image.size, (30, 20))
                r, _, b = image.getpixel((4, 4))
                self.assertNotEqual(r, b, "colored render must not come from the B&W JPEG")
            self.assertEqual(read_capture_metadata(variant)["photo_filter"]["id"], expected_look)
            self.assertIsNone(web.build_capture_image(self.root, variant)["filter_variants_url"])
        self.assertEqual(web.get_latest_capture_path(self.root), bw)
        mtimes = [path.stat().st_mtime_ns for path in (bw, normal, cool)]
        self.assertEqual(save_filter_variants(self.path, 95), [bw, normal, cool])
        self.assertEqual([path.stat().st_mtime_ns for path in (bw, normal, cool)], mtimes)
        web.delete_capture_image(self.root, "2026-12-22/shot.jpg")
        self.assertFalse(filter_source_path(self.path).exists())
        self.assertTrue(normal.is_file() and cool.is_file())

    def test_existing_normal_works_without_extra_file(self) -> None:
        self.make_shot("normal", True)
        self.assertFalse(filter_source_path(self.path).exists())
        bw, normal, cool = save_filter_variants(self.path, 90)
        self.assertEqual(normal, self.path)
        self.assertTrue(bw.is_file() and cool.is_file())
        with Image.open(bw) as image:
            self.assertEqual(len(set(image.getpixel((0, 0)))), 1)

    def test_old_filtered_photo_requires_a_color_source(self) -> None:
        self.make_shot("black_and_white", False)
        with self.assertRaises(FilterVariantsUnavailable):
            save_filter_variants(self.path, 95)
        self.assertIsNone(web.build_capture_image(self.root, self.path)["filter_variants_url"])

    def test_conflicting_file_is_not_overwritten(self) -> None:
        self.make_shot("normal", False)
        existing = self.path.with_name("shot-cool.jpg")
        existing.write_bytes(b"unrelated")
        with self.assertRaises(FileExistsError):
            save_filter_variants(self.path, 95)
        self.assertEqual(existing.read_bytes(), b"unrelated")
        self.assertFalse(self.path.with_name("shot-bw.jpg").exists())

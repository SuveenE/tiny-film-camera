from __future__ import annotations

import http.client
import json
from pathlib import Path
import sys
import threading
from tempfile import TemporaryDirectory
import unittest

from PIL import Image

SOURCE_ROOT = Path(__file__).resolve().parents[1] / "src" / "tiny-film-cam"
if str(SOURCE_ROOT) not in sys.path:
    sys.path.insert(0, str(SOURCE_ROOT))

import web
from capture_metadata import read_capture_metadata, write_photo_filter_metadata
from favorites import favorite_marker, is_favorite
from filter_variants import save_filter_variants


class FavoritesTest(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.gallery = web.captures_root(self.root)
        self.old = self.make_photo("2026-12-01/shot with space.jpg")
        self.new = self.make_photo("2026-12-02/shot with space.jpg")
        self.video = self.gallery / "2026-12-02/clip.mp4"
        self.video.write_bytes(b"video")
        self.poster = self.video.with_name(self.video.name + ".poster.jpg")
        Image.new("RGB", (10, 10), "red").save(self.poster)
        self.server = web.ThreadingHTTPServer(("127.0.0.1", 0), web.build_handler(self.root, 0))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.thread.join, 2)
        self.addCleanup(self.server.shutdown)

    def make_photo(self, relative_path: str) -> Path:
        photo = self.gallery / relative_path
        photo.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (20, 15), "blue").save(photo)
        write_photo_filter_metadata(photo, "normal")
        return photo

    def request(self, method: str, path: str, headers=None):
        connection = http.client.HTTPConnection(*self.server.server_address)
        try:
            connection.request(method, path, headers=headers or {})
            response = connection.getresponse()
            return response.status, response.read()
        finally:
            connection.close()

    def update(self, photo: Path, favorite: bool):
        url = web.build_capture_image(self.root, photo)["favorite_url"]
        return self.request("POST", f"{url}?favorite={int(favorite)}",
                            {"X-Tiny-Film-Favorite": "1"})

    def images(self, query=""):
        status, body = self.request("GET", "/api/images" + query)
        self.assertEqual(status, 200)
        return json.loads(body)

    def test_favorite_persists_by_relative_path_and_preserves_original(self):
        original = self.old.read_bytes()
        old_stat = self.old.stat().st_mtime_ns
        metadata = read_capture_metadata(self.old)
        self.assertEqual(self.update(self.old, True)[0], 200)
        self.assertEqual(self.update(self.old, True)[0], 200)
        self.assertTrue(is_favorite(self.old))
        self.assertFalse(is_favorite(self.new))
        # A fresh handler/list invocation reads persistent on-disk state.
        items = {item["relative_path"]: item for item in web.build_capture_image_list(self.root)}
        self.assertTrue(items["2026-12-01/shot with space.jpg"]["favorite"])
        self.assertFalse(items["2026-12-02/shot with space.jpg"]["favorite"])
        self.assertEqual(self.old.read_bytes(), original)
        self.assertEqual(self.old.stat().st_mtime_ns, old_stat)
        self.assertEqual(read_capture_metadata(self.old), metadata)
        self.assertEqual(self.images()["total"], 3)
        self.assertEqual(self.images("?favorites=1")["total"], 1)

    def test_favorites_are_filtered_before_limit_and_unfavorite_does_not_delete(self):
        self.update(self.old, True)
        for index in range(55):
            self.make_photo(f"2026-12-03/photo-{index}.jpg")
        self.assertFalse(any(photo["favorite"] for photo in self.images("?limit=50")["images"]))
        result = self.images("?favorites=1&limit=1")
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["images"][0]["relative_path"], "2026-12-01/shot with space.jpg")
        self.assertEqual(result["related_looks"], [])
        self.assertEqual(self.update(self.old, False)[0], 200)
        self.assertEqual(self.update(self.old, False)[0], 200)
        self.assertTrue(self.old.exists())
        self.assertEqual(self.images("?favorites=1")["total"], 0)

    def test_rejects_cross_site_missing_invalid_and_non_photo_requests(self):
        headers = {"X-Tiny-Film-Favorite": "1"}
        url = web.build_capture_image(self.root, self.old)["favorite_url"]
        self.assertEqual(self.request("POST", url + "?favorite=1")[0], 403)
        for suffix in ("", "?favorite=yes", "?favorite=0&favorite=1"):
            self.assertEqual(self.request("POST", url + suffix, headers)[0], 400)
        private = self.gallery.parent / "secret.jpg"
        private.write_bytes(b"private")
        (self.gallery / "alias.jpg").symlink_to(private)
        for path in ("../secret.jpg", "%2E%2E/secret.jpg", "alias.jpg", "%00.jpg", "missing.jpg",
                     "2026-12-02/clip.mp4", "2026-12-02/clip.mp4.poster.jpg"):
            with self.subTest(path=path):
                self.assertEqual(self.request("POST", "/api/favorites/" + path + "?favorite=1", headers)[0], 404)
        self.assertFalse(favorite_marker(private).exists())

    def test_delete_cleans_marker_and_looks_are_independent(self):
        self.update(self.old, True)
        bw, _, cool = save_filter_variants(self.old, 95)
        self.assertTrue(is_favorite(self.old))
        self.assertFalse(is_favorite(bw))
        self.assertFalse(is_favorite(cool))
        self.update(cool, True)
        result = self.images("?favorites=1")
        self.assertEqual({item["filename"] for item in result["images"]}, {self.old.name, cool.name})
        url = web.build_capture_image(self.root, self.old)["delete_url"]
        self.assertEqual(self.request("DELETE", url)[0], 200)
        self.assertFalse(favorite_marker(self.old).exists())
        self.assertTrue(is_favorite(cool))
        self.assertEqual(self.images("?favorites=1")["total"], 1)

    def test_favorites_page_is_served_with_gallery_navigation(self):
        status, html = self.request("GET", "/favorites")
        self.assertEqual(status, 200)
        self.assertIn(b'href="/favorites"', html)
        self.assertIn(b'href="/gallery"', html)
        self.assertIn(b"No favorites yet", html)
        self.assertIn(b"/api/images?favorites=1", html)

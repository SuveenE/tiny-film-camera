from __future__ import annotations

import http.client
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import threading
import unittest
from urllib.parse import urlsplit

from PIL import Image

SOURCE_ROOT = Path(__file__).resolve().parents[1] / "src" / "tiny-film-cam"
if str(SOURCE_ROOT) not in sys.path:
    sys.path.insert(0, str(SOURCE_ROOT))

import web
from iphone_export import (
    ExportLimitReached, ExportStore, InvalidExport, EXPORT_TTL_SECONDS, MAX_ACTIVE_EXPORTS,
    MAX_EXPORT_PHOTOS, MAX_EXPORT_REQUEST_BYTES, local_export_origin,
)


class ExportStoreTest(unittest.TestCase):
    def test_tokens_expire_and_active_manifest_count_is_bounded(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            photo = root / "photo.jpg"
            Image.new("RGB", (10, 10), "green").save(photo)
            now = [0.0]
            store = ExportStore(root, clock=lambda: now[0])
            tokens = [store.create([photo.name]) for _ in range(MAX_ACTIVE_EXPORTS)]
            self.assertEqual(len(set(tokens)), MAX_ACTIVE_EXPORTS)
            self.assertTrue(all(len(token) == 32 for token in tokens))
            with self.assertRaises(ExportLimitReached):
                store.create([photo.name])
            now[0] = EXPORT_TTL_SECONDS - 1
            self.assertIsNotNone(store.get(tokens[0]))
            now[0] = EXPORT_TTL_SECONDS
            self.assertIsNone(store.get(tokens[0]))
            self.assertNotIn(store.create([photo.name]), tokens)

    def test_origin_uses_local_address_only(self):
        self.assertEqual(local_export_origin("192.168.4.1", 80), "http://192.168.4.1")
        self.assertEqual(local_export_origin("172.20.10.2", 8080), "http://172.20.10.2:8080")
        with self.assertRaises(InvalidExport):
            local_export_origin("8.8.8.8", 80)


class IphoneExportHTTPTest(unittest.TestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.gallery = web.captures_root(self.root)
        self.gallery.mkdir(parents=True)
        self.first = self.make_photo("2026-12-23/a #%.jpg", "red")
        self.second = self.make_photo("2026-12-22/a #%.jpg", "blue")
        self.other = self.make_photo("2026-12-23/unselected.jpg", "green")
        self.server = web.ThreadingHTTPServer(("127.0.0.1", 0), web.build_handler(self.root, 0))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.thread.join, 2)
        self.addCleanup(self.server.shutdown)

    def make_photo(self, name, color):
        file = self.gallery / name
        file.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (15, 12), color).save(file)
        return file

    def relative(self, path):
        return path.relative_to(self.gallery).as_posix()

    def request(self, method, path, payload=None, headers=None):
        connection = http.client.HTTPConnection(*self.server.server_address)
        try:
            connection.request(method, path, body=payload, headers=headers or {})
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            connection.close()

    def prepare(self, photos, **headers):
        return self.request("POST", "/api/iphone-export", json.dumps({"photos": photos}),
                            {"X-Tiny-Film-Export": "1", "Content-Type": "application/json", **headers})

    def test_manifest_serves_only_selected_original_jpegs_on_local_origin(self):
        selected = [self.relative(self.second), self.relative(self.first)]
        status, _, payload = self.prepare(selected, Host="evil.example")
        self.assertEqual(status, 201)
        prepared = json.loads(payload)
        self.assertEqual(prepared["count"], 2)
        self.assertEqual(prepared["expires_in"], EXPORT_TTL_SECONDS)
        origin = f"http://127.0.0.1:{self.server.server_port}"
        manifest_url = prepared["manifest_url"]
        self.assertTrue(manifest_url.startswith(origin))
        path = urlsplit(manifest_url).path
        status, headers, payload = self.request("GET", path, headers={"Host": "evil.example"})
        self.assertEqual(status, 200)
        self.assertEqual(headers["Cache-Control"], "no-store")
        urls = json.loads(payload)["photos"]
        self.assertEqual(len(urls), 2)
        self.assertTrue(all(url.startswith(origin) for url in urls))
        for url, photo in zip(urls, [self.second, self.first]):
            status, headers, payload = self.request("GET", urlsplit(url).path)
            self.assertEqual(status, 200)
            self.assertEqual(headers["Content-Type"], "image/jpeg")
            self.assertEqual(payload, photo.read_bytes())
            status, _, body = self.request("HEAD", urlsplit(url).path)
            self.assertEqual((status, body), (200, b""))
        self.assertEqual(self.request("GET", path.replace("manifest.json", "2.jpg"))[0], 404)
        self.assertEqual(self.request("GET", "/api/iphone-export/" + "A" * 32 + "/0.jpg")[0], 404)
        self.assertTrue(self.other.exists())

    def test_rejects_hidden_traversal_symlink_video_and_non_jpeg(self):
        self.make_photo(".hidden.jpg", "yellow")
        self.make_photo(".hidden/photo.jpg", "yellow")
        self.make_photo("clip.mp4.poster.jpg", "black")
        self.make_photo("image.png", "black")
        (self.gallery / "clip.mp4").write_bytes(b"video")
        (self.gallery / "fake.jpg").write_bytes(b"not a jpeg")
        (self.gallery / "alias.jpg").symlink_to(self.first)
        (self.gallery / "alias-dir").symlink_to(self.first.parent)
        paths = [
            ".hidden.jpg", ".hidden/photo.jpg", "clip.mp4.poster.jpg", "image.png", "clip.mp4",
            "fake.jpg", "../outside.jpg", "/etc/photo.jpg", "alias.jpg", "alias-dir/" + self.first.name,
            "2026-12-23/../2026-12-23/unselected.jpg", "missing.jpg", "\0.jpg", "%2e%2e/outside.jpg",
        ]
        for path in paths:
            with self.subTest(path=path):
                self.assertEqual(self.prepare([self.relative(self.first), path])[0], 400)

    def test_rejects_bad_selection_and_requires_explicit_action(self):
        path = self.relative(self.first)
        for invalid in ([], [path, path], [None], [path] * (MAX_EXPORT_PHOTOS + 1), path):
            with self.subTest(invalid=invalid):
                self.assertEqual(self.prepare(invalid)[0], 400)
        self.assertEqual(self.request("POST", "/api/iphone-export", "{}")[0], 403)
        self.assertEqual(self.request("POST", "/api/iphone-export", "bad JSON",
                                      {"X-Tiny-Film-Export": "1"})[0], 400)
        self.assertEqual(self.request("POST", "/api/iphone-export", "",
                                      {"X-Tiny-Film-Export": "1",
                                       "Content-Length": str(MAX_EXPORT_REQUEST_BYTES + 1)})[0], 413)

    def test_manifest_or_photo_rejects_changed_or_deleted_photo(self):
        selected = [self.relative(self.first), self.relative(self.second)]
        _, _, prepared = self.prepare(selected)
        manifest = urlsplit(json.loads(prepared)["manifest_url"]).path
        self.assertEqual(self.request("GET", manifest)[0], 200)
        self.make_photo(self.relative(self.first), "purple")
        self.assertEqual(self.request("GET", manifest.replace("manifest.json", "0.jpg"))[0], 409)
        self.assertEqual(self.request("GET", manifest)[0], 409)
        self.second.unlink()
        self.assertEqual(self.request("GET", manifest.replace("manifest.json", "1.jpg"))[0], 409)

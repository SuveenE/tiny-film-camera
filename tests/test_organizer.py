from __future__ import annotations

import http.client
import json
import sys
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "tiny-film-cam"))
import web
from capture_metadata import metadata_path_for, write_photo_filter_metadata
from filter_variants import filter_source_path, save_filter_variants


class OrganizerTest(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.captures = self.root / "data" / "captures"
        day = self.captures / "2026-12-24"
        day.mkdir(parents=True)
        self.photo = day / "20261224-084500-000001.jpg"
        self.second = day / "20261224-154500-000002.jpg"
        for path in (self.photo, self.second):
            Image.new("RGB", (12, 12), (120, 40, 10)).save(path)
            write_photo_filter_metadata(path, "normal")
        self.looks = save_filter_variants(self.photo, 95)
        self.video = day / "20261224-184500-000003.mp4"
        self.video.write_bytes(b"video")
        self.server = web.ThreadingHTTPServer(("127.0.0.1", 0), web.build_handler(self.root, 0))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.directory.cleanup()

    def request(self, method="GET", path="/api/organizer", payload=None, header=True):
        conn = http.client.HTTPConnection(*self.server.server_address)
        headers = {"X-Tiny-Film-Organizer": "1"} if header else {}
        body = None if payload is None else json.dumps(payload)
        conn.request(method, path, body, headers)
        response = conn.getresponse()
        result = response.status, response.read()
        conn.close()
        return result

    def get(self):
        status, body = self.request()
        self.assertEqual(status, 200)
        return json.loads(body)

    def post(self, payload, status=200, header=True):
        result, body = self.request("POST", payload=payload, header=header)
        self.assertEqual(result, status, body)
        return json.loads(body)

    def photo_id(self, path):
        return path.relative_to(self.captures).as_posix()

    def test_gallery_organizer_entry_and_family_dates(self):
        self.assertIn(b'href="/organize"', self.request(path="/gallery")[1])
        self.assertIn(b'Capture date', self.request(path="/organize")[1])
        photos = self.get()["photos"]
        self.assertEqual([p["time"] for p in photos], ["15:45:00", "08:45:00"])
        self.assertEqual([p["date"] for p in photos], ["2026-12-24", "2026-12-24"])
        self.assertEqual(len(photos[1]["looks"]), 3)
        self.assertEqual(photos[1]["id"], self.photo_id(self.photo))

    def test_folder_create_move_remove_and_persistence(self):
        original_bytes = self.photo.read_bytes()
        key = self.photo_id(self.photo)
        state = self.post({"action": "create", "name": "Family trip", "photos": [key]})
        folder = state["folders"][0]["id"]
        self.assertEqual(state["folders"][0]["count"], 1)
        self.assertEqual(self.get()["photos"][1]["folder"], folder)
        self.assertEqual(self.photo.read_bytes(), original_bytes)
        self.assertTrue(all(path.exists() for path in self.looks))
        self.assertTrue(all(metadata_path_for(path).exists() for path in self.looks))
        self.post({"action": "move", "folder": folder, "photos": [self.photo_id(self.second)]})
        self.assertEqual(self.get()["folders"][0]["count"], 2)
        self.post({"action": "move", "folder": None, "photos": [key]})
        self.assertIsNone(self.get()["photos"][1]["folder"])
        state = self.post({"action": "remove_folder", "folder": folder})
        self.assertFalse(state["folders"])
        self.assertTrue(all(p["folder"] is None for p in state["photos"]))
        self.assertTrue(self.second.exists())
        self.assertTrue(self.photo.exists())

    def test_requires_header_and_rejects_unrecognized_keys(self):
        key = self.photo_id(self.photo)
        self.post({"action": "create", "name": "Test"}, 403, header=False)
        self.post({"action": "create", "name": "Test", "photos": [key, "../../file.jpg"]}, 400)
        self.assertFalse(self.get()["folders"])
        self.post({"action": "create", "name": "Test"})
        self.post({"action": "create", "name": "test"}, 400)

    def test_bulk_delete_checks_confirmation_and_family_then_removes_all(self):
        key = self.photo_id(self.photo)
        hidden_source = filter_source_path(self.photo)
        hidden_source.write_bytes(b"ungraded color")
        state = self.post({"action": "create", "name": "Delete me", "photos": [key]})
        payload = {"action": "delete", "photos": [key]}
        self.post(payload, 400)
        self.post({**payload, "confirmed": True, "expected": {key: [key]}}, 400)
        self.assertTrue(all(path.exists() for path in self.looks))
        payload.update(confirmed=True, expected={key: [self.photo_id(path) for path in self.looks]})
        self.post({**payload, "photos": [key, "missing.jpg"]}, 400)
        self.assertTrue(self.photo.exists())
        result = self.post(payload)
        self.assertEqual(result["folders"][0]["count"], 0)
        self.assertTrue(all(not path.exists() for path in self.looks))
        self.assertTrue(all(not metadata_path_for(path).exists() for path in self.looks))
        self.assertFalse(hidden_source.exists())
        self.assertTrue(self.second.exists())
        self.assertTrue(self.video.exists())
        self.assertEqual(self.get()["photos"], result["photos"])

    def test_ordinary_gallery_delete_leaves_no_visible_folder_entry(self):
        key = self.photo_id(self.second)
        self.post({"action": "create", "name": "Trip", "photos": [key]})
        self.assertEqual(self.request("DELETE", path="/api/captures/" + key)[0], 200)
        self.assertEqual(self.get()["folders"][0]["count"], 0)

    def test_corrupt_store_is_not_overwritten(self):
        store = self.captures / ".photo-folders.json"
        store.write_text("not json")
        self.assertEqual(self.request()[0], 500)
        self.post({"action": "create", "name": "Test"}, 500)
        self.assertEqual(store.read_text(), "not json")


if __name__ == "__main__":
    unittest.main()

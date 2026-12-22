import http.client
import shutil
import subprocess
import sys
import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "tiny-film-cam"))
import web


class PreviewTransportTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.handler = web.build_handler(self.root, 8000)

    def request(self, path="/api/preview-stream", method="POST", opt_in=True):
        header = "X-Tiny-Film-Preview: 1\r\n" if opt_in else ""
        message = (
            f"{method} {path} HTTP/1.1\r\nHost: localhost\r\n{header}Connection: close\r\n\r\n"
        )
        wire = BytesIO()
        sock = Mock()
        sock.makefile.return_value = BytesIO(message.encode("ascii"))
        sock.sendall.side_effect = wire.write
        self.handler(sock, ("127.0.0.1", 0), Mock())
        wire.seek(0)
        sock.makefile.return_value = wire
        response = http.client.HTTPResponse(sock)
        response.begin()
        return response.status, response.headers, response.read()

    def test_stream_requires_header_and_checks_camera_before_sending_headers(self):
        with patch.object(
            web.LivePreview, "frame", side_effect=web.CameraBusyError("in use")
        ) as frame:
            self.assertEqual(self.request(opt_in=False)[0], 403)
            self.assertEqual(self.request(method="GET")[0], 404)
            frame.assert_not_called()
            self.assertEqual(self.request()[0], 409)

    def stream(self):
        frames = [b"abc\r\n", b"def", web.CameraBusyError("photo")]
        with patch.object(web.LivePreview, "frame", side_effect=frames):
            return self.request()

    def test_stream_yields_complete_parts_and_closes_when_preempted(self):
        status, headers, body = self.stream()
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "multipart/x-mixed-replace; boundary=frame")
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(headers["Cross-Origin-Resource-Policy"], "same-origin")
        self.assertEqual(
            body,
            (
                b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: 5\r\n\r\nabc\r\n\r\n"
                b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: 3\r\n\r\ndef\r\n"
                b"--frame--\r\n"
            ),
        )

    @unittest.skipUnless(shutil.which("node"), "Node is required for the browser parser")
    def test_browser_parser_against_server_at_every_split_point(self):
        _, _, payload = self.stream()
        script = web.render_page().decode().split("<script>")[1].split("</script>")[0]
        parser = script[
            script.index("async function readPreviewStream") : script.index(
                "async function startPreviewPolling"
            )
        ]
        subprocess.run(["node", "--check"], input=script, text=True, check=True)
        subprocess.run(
            [
                "node",
                "-e",
                parser
                + r"""
            const assert = require("node:assert/strict");
            const bytes = require("node:fs").readFileSync(0);
            async function read(chunks) {
              const frames = [];
              const body = new ReadableStream({start(c) {
                for (const bytes of chunks) c.enqueue(bytes);
                c.close();
              }});
              await readPreviewStream(body, blob => frames.push(blob.text()));
              return Promise.all(frames);
            }
            (async () => {
              for (let i = 0; i <= bytes.length; i++) {
                const decoded = await read([bytes.subarray(0, i), bytes.subarray(i)]);
                assert.deepEqual(decoded, ["abc\r\n", "def"]);
              }
              await assert.rejects(read([Buffer.from("Content-Length: 9999999\r\n\r\n")]));
            })();
        """,
            ],
            input=payload,
            check=True,
            timeout=10,
        )

    def test_thumbnail_is_small_cached_and_invalidated_when_original_changes(self):
        path = web.captures_root(self.root) / "a b.jpg"
        path.parent.mkdir(parents=True)
        Image.new("RGB", (1920, 1080), "red").save(path)
        raw = path.read_bytes()
        image = web.build_capture_image(self.root, path)
        url = image["thumbnail_url"]
        status, _, result = self.request(url, "GET")
        self.assertEqual(status, 200)
        with Image.open(BytesIO(result)) as preview:
            self.assertEqual(preview.size, (256, 144))
        with patch("PIL.Image.open", side_effect=AssertionError("unnecessary decode")):
            self.assertEqual(self.request(url, "GET")[2], result)
        self.assertEqual(self.request(image["view_url"], "GET")[2], raw)
        self.assertEqual(self.request(image["download_url"], "GET")[2], raw)
        Image.new("RGB", (1920, 1080), "blue").save(path)
        self.assertNotEqual(self.request(url, "GET")[2], result)
        path.unlink()
        self.assertEqual(self.request(url, "GET")[0], 404)

    def test_thumbnail_rejects_non_photos_and_paths_outside_gallery(self):
        gallery = web.captures_root(self.root)
        gallery.mkdir(parents=True)
        Image.new("RGB", (5, 5), "blue").save(gallery.parent / "private.jpg")
        (gallery / "link.jpg").symlink_to(gallery.parent / "private.jpg")
        (gallery / "video.mp4").touch()
        for name in ("link.jpg", "video.mp4", "%2E%2E/private.jpg"):
            with self.subTest(name=name):
                self.assertEqual(self.request("/thumbnail/" + name, "GET")[0], 404)

import os
import socket
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "tiny-film-cam"))

import shutter_bridge as bridge
from camera import CameraCaptureError, CaptureSettings


class ShutterBridgeTest(unittest.TestCase):
    def setUp(self):
        self.settings = CaptureSettings(quality=95, photo_filter="cool")
        self.cue = Mock()
        self.client = Mock()
        self.client.__enter__ = Mock(return_value=self.client)
        self.client.__exit__ = Mock(return_value=False)
        self.enterContext(patch.object(bridge, "_enabled", return_value=True))
        self.same_user = self.enterContext(patch.object(bridge, "_same_user", return_value=True))
        self.enterContext(patch.object(bridge, "socket")).socket.return_value = self.client

    def test_only_filter_can_change_within_one_owner(self):
        normal = replace(self.settings, photo_filter="normal")
        self.assertEqual(bridge._address(normal), bridge._address(self.settings))
        for override in (dict(quality=80), dict(output_dir=Path("/other")), dict(warmup_seconds=0)):
            self.assertNotEqual(
                bridge._address(normal), bridge._address(replace(normal, **override))
            )

    def test_offline_or_foreign_owner_falls_back_before_submission(self):
        self.client.connect.side_effect = ConnectionRefusedError
        self.assertIsNone(bridge.capture_if_available(self.settings, self.cue))
        self.client.connect.side_effect = None
        self.same_user.return_value = False
        self.assertIsNone(bridge.capture_if_available(self.settings, self.cue))
        self.client.sendall.assert_not_called()
        self.cue.assert_not_called()

    def test_no_retry_after_disconnect_or_save_failure(self):
        self.client.recv.side_effect = [b"", b"captured", b"failed"]
        for _ in range(2):
            with self.assertRaises(CameraCaptureError):
                bridge.capture_if_available(self.settings, self.cue)
        self.cue.assert_called_once_with()
        self.client.sendall.side_effect = BrokenPipeError
        with self.assertRaises(BrokenPipeError):
            bridge.capture_if_available(self.settings, self.cue)

    def test_unavailable_socket_does_not_block_web_startup(self):
        self.client.bind.side_effect = OSError("in use")
        with self.assertLogs(level="WARNING"), bridge.serve(Path.cwd(), Mock()):
            self.client.close.assert_called_once_with()

    def test_foreign_requests_and_unknown_filters_never_capture(self):
        capture = Mock()
        self.client.recv.return_value = b"../shot"
        bridge._handle(self.client, self.settings, capture)
        self.same_user.return_value = False
        self.client.recv.return_value = b"normal"
        bridge._handle(self.client, self.settings, capture)
        capture.assert_not_called()

    def test_acknowledges_before_save_and_uses_local_settings(self):
        # Datagram pairs preserve packet boundaries on macOS and Linux.
        peer, client = socket.socketpair(type=socket.SOCK_DGRAM)
        self.addCleanup(peer.close)
        self.addCleanup(client.close)
        self.client.sendall.side_effect = client.send
        client.settimeout(3)
        self.client.recv.side_effect = client.recv
        notified = Event()
        saved = Path("data/captures/photo.jpg")
        received = []

        def capture(settings, on_captured):
            received.append(settings)
            on_captured()
            if notified.wait(2):
                return [saved]
            return [Path("missing-cue")]

        defaults = replace(self.settings, photo_filter="normal")
        worker = Thread(target=bridge._handle, args=(peer, defaults, capture))
        worker.start()
        paths = bridge.capture_if_available(self.settings, notified.set)
        worker.join(3)
        self.assertEqual(paths, [saved])
        self.assertEqual(received, [self.settings])


@unittest.skipUnless(sys.platform == "linux", "Linux abstract sockets")
class LinuxBridgeTest(unittest.TestCase):
    def test_roundtrip_and_offline_fallback(self):
        with TemporaryDirectory() as folder, patch.dict(os.environ, {}, clear=True):
            root = Path(folder)
            expected = replace(bridge.capture_settings_from_env(root), keep_filter_source=False)
            saved = expected.output_dir / "photo.jpg"
            captures = []
            cue = Mock()

            def capture(settings, on_captured):
                captures.append(settings)
                on_captured()
                return [saved]

            with bridge.serve(root, capture):
                self.assertIsNone(bridge.capture_if_available(replace(expected, quality=81), cue))
                self.assertEqual(bridge.capture_if_available(expected, cue), [saved])
            self.assertIsNone(bridge.capture_if_available(expected, cue))
            cue.assert_called_once_with()
            self.assertEqual(captures, [expected])


if __name__ == "__main__":
    unittest.main()

"""Let the GPIO shutter borrow the web service's warm camera on Linux."""

from __future__ import annotations

import logging
import os
import socket
import struct
import sys
from contextlib import contextmanager, suppress
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from threading import Event, Thread
from typing import Callable, Iterator

from camera import (
    CameraCaptureError,
    CaptureSettings,
    capture_settings_from_env,
    env_bool,
)
from photo_filters import PHOTO_FILTER_NAMES


def _enabled() -> bool:
    return sys.platform == "linux" and env_bool("TINY_FILM_FAST_CAMERA", True)


def _address(settings: CaptureSettings) -> bytes:
    # Different settings (including CLI overrides) must miss before submission.
    config = replace(settings, photo_filter="normal")
    key = sha256(repr(config).encode()).hexdigest()
    return f"\0tiny-film-v1-{os.getuid()}-{key}".encode()


def _same_user(peer: socket.socket) -> bool:
    creds = peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
    return struct.unpack("iII", creds)[1] == os.getuid()


def capture_if_available(
    settings: CaptureSettings, on_captured: Callable[[], None]
) -> list[Path] | None:
    """Return None only when no capture request could have reached the owner."""
    if not _enabled() or settings.exposure_brackets:
        return None
    try:
        peer = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    except OSError:
        return None
    with peer:
        try:
            peer.settimeout(1)
            peer.connect(_address(settings))
            if not _same_user(peer):
                return None
        except OSError:
            return None

        # A lost acknowledgement after this point must never trigger a second shot.
        peer.settimeout(60)
        peer.sendall(settings.photo_filter.encode("ascii"))
        if peer.recv(16) != b"captured":
            raise CameraCaptureError("Camera owner did not confirm capture")
        on_captured()
        result = peer.recv(4096)
        if not result.startswith(b"saved "):
            raise CameraCaptureError("Camera owner did not confirm save")
        return [Path(os.fsdecode(result[6:]))]


def _handle(peer: socket.socket, settings: CaptureSettings, capture: Callable) -> None:
    peer.settimeout(2)
    if not _same_user(peer):
        return
    name = peer.recv(64).decode("ascii")
    if name not in PHOTO_FILTER_NAMES:
        return

    def notify() -> None:
        # Always finish saving an acquired frame, even if the shutter exits.
        with suppress(OSError):
            peer.sendall(b"captured")

    paths = capture(replace(settings, photo_filter=name), on_captured=notify)
    peer.sendall(b"saved " + os.fsencode(paths[0]))


@contextmanager
def serve(project_root: Path, capture: Callable) -> Iterator[None]:
    if not _enabled():
        yield
        return
    settings = replace(capture_settings_from_env(project_root), keep_filter_source=False)
    try:
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        try:
            listener.bind(_address(settings))
            listener.listen(1)
            listener.settimeout(0.25)
        except OSError:
            listener.close()
            raise
    except OSError as exc:
        logging.warning("GPIO shutter will use direct capture: %s", exc)
        yield
        return

    stop = Event()

    def run() -> None:
        while not stop.is_set():
            try:
                peer, _ = listener.accept()
            except TimeoutError:
                continue
            except OSError:
                logging.exception("Shutter listener stopped")
                listener.close()
                return
            with peer:
                try:
                    _handle(peer, settings, capture)
                except Exception:
                    logging.exception("Physical photo failed")
                    with suppress(OSError):
                        peer.sendall(b"failed")

    with listener:
        worker = Thread(target=run, name="tiny-film-gpio-bridge", daemon=True)
        worker.start()
        try:
            yield
        finally:
            stop.set()
            worker.join()

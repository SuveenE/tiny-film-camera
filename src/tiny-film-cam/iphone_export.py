"""Short-lived local manifests for transferring camera JPEGs to Apple Shortcuts.

Only filenames and fingerprints stay in RAM; no copies or uploads are made.
"""
from __future__ import annotations

import ipaddress
from pathlib import Path
import re
import secrets
from stat import S_ISREG
from threading import Lock
from time import monotonic
from dataclasses import dataclass

MAX_EXPORT_PHOTOS = 50
MAX_EXPORT_REQUEST_BYTES = 64 * 1024
EXPORT_TTL_SECONDS = 600
MAX_ACTIVE_EXPORTS = 32
EXPORT_PREFIX = "/api/iphone-export"
EXPORT_ROUTE = re.compile(r"/api/iphone-export/([A-Za-z0-9_-]{32})/(manifest\.json|[0-9]{1,2}\.jpg)")


class InvalidExport(ValueError):
    pass


class ExportLimitReached(RuntimeError):
    pass


def is_exportable_path(relative_path: str) -> bool:
    """Match camera JPEGs, but not hidden state, video posters or alternate paths."""
    if not relative_path or "\0" in relative_path or "\\" in relative_path:
        return False
    parts = relative_path.split("/")
    return (
        all(part and not part.startswith(".") for part in parts)
        and Path(relative_path).suffix.lower() in {".jpg", ".jpeg"}
        and not relative_path.lower().endswith(".mp4.poster.jpg")
    )


def local_export_origin(address: str, port: int) -> str:
    """Use the receiving local socket, not the untrusted HTTP Host header."""
    ip = ipaddress.ip_address(address)
    if ip.is_unspecified or ip.is_multicast or not (ip.is_private or ip.is_link_local or ip.is_loopback):
        raise InvalidExport("Connect directly to the camera's local Wi-Fi first.")
    host = f"[{ip}]" if ip.version == 6 else str(ip)
    return f"http://{host}" + (f":{port}" if port != 80 else "")


@dataclass(frozen=True)
class ExportPhoto:
    relative_path: str
    fingerprint: tuple[int, int, int, int, int]


@dataclass(frozen=True)
class ExportManifest:
    photos: tuple[ExportPhoto, ...]
    expires_at: float


class ExportStore:
    def __init__(self, captures_root: Path, clock=monotonic):
        self.root = captures_root.resolve()
        self.clock = clock
        self._lock = Lock()
        self._manifests: dict[str, ExportManifest] = {}

    def _photo(self, relative_path: str) -> tuple[ExportPhoto, Path]:
        if not isinstance(relative_path, str) or not is_exportable_path(relative_path):
            raise InvalidExport("Select only camera JPEG photos.")
        candidate = self.root / relative_path
        try:
            # No symlinks (including intermediate directories), traversal or
            # changes in the canonical selected path are accepted.
            if candidate.resolve(strict=True) != candidate:
                raise InvalidExport("Select only camera JPEG photos.")
            stat = candidate.stat()
            if not S_ISREG(stat.st_mode):
                raise InvalidExport("Select only camera JPEG photos.")
            with candidate.open("rb") as photo:
                if photo.read(2) != b"\xff\xd8":
                    raise InvalidExport("Select only valid JPEG photos.")
        except (OSError, RuntimeError, ValueError) as exc:
            if isinstance(exc, InvalidExport):
                raise
            raise InvalidExport("A selected photo is unavailable. Refresh and select again.") from exc
        fingerprint = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
        return ExportPhoto(relative_path, fingerprint), candidate

    def _prune(self, now: float) -> None:
        for token, manifest in list(self._manifests.items()):
            if now >= manifest.expires_at:
                del self._manifests[token]

    def create(self, paths: object) -> str:
        if not isinstance(paths, list) or not 1 <= len(paths) <= MAX_EXPORT_PHOTOS:
            raise InvalidExport(f"Select 1 to {MAX_EXPORT_PHOTOS} photos per transfer.")
        if not all(isinstance(path, str) for path in paths) or len(set(paths)) != len(paths):
            raise InvalidExport("Select each JPEG photo only once.")
        photos = tuple(self._photo(path)[0] for path in paths)
        with self._lock:
            now = self.clock()
            self._prune(now)
            if len(self._manifests) >= MAX_ACTIVE_EXPORTS:
                raise ExportLimitReached("Too many active transfers. Wait a few minutes and try again.")
            token = secrets.token_urlsafe(24)
            while token in self._manifests:
                token = secrets.token_urlsafe(24)
            self._manifests[token] = ExportManifest(photos, now + EXPORT_TTL_SECONDS)
            return token

    def get(self, token: str) -> ExportManifest | None:
        with self._lock:
            self._prune(self.clock())
            return self._manifests.get(token)

    def photo_path(self, photo: ExportPhoto) -> Path:
        current, path = self._photo(photo.relative_path)
        if current != photo:
            raise InvalidExport("A selected photo has changed. Prepare a new transfer.")
        return path

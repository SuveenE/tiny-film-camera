"""Small, lazy gallery images. Never change a captured file."""

import os
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from threading import Lock

# Serialize decodes on the Zero, including concurrent misses for the same photo.
_decode_lock = Lock()


def thumbnail(path: Path) -> bytes:
    with _decode_lock:
        info = path.stat(follow_symlinks=False)
        return _render(path, info.st_ino, info.st_mtime_ns, info.st_ctime_ns, info.st_size)


@lru_cache(maxsize=64)
def _render(path: Path, *revision: int) -> bytes:
    from PIL import Image, ImageOps

    size = (256, 256)
    # Never follow a link swapped in after the handler resolved this path.
    with (
        os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as src,
        Image.open(src) as image,
    ):
        image.draft("RGB", size)
        image.thumbnail(size, Image.Resampling.LANCZOS)
        with BytesIO() as output:
            ImageOps.exif_transpose(image).convert("RGB").save(output, "JPEG", quality=82)
            return output.getvalue()

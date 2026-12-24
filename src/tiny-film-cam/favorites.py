"""Persistent, per-photo favorites stored beside the original media.

Separate hidden markers leave filter metadata and original JPEGs untouched.
A filter variant is a distinct photo, and only the chosen look is favorited.
"""
from pathlib import Path


def favorite_marker(photo: Path) -> Path:
    return photo.with_name(f".{photo.name}.favorite")


def is_favorite(photo: Path) -> bool:
    marker = favorite_marker(photo)
    return not marker.is_symlink() and marker.is_file()


def set_favorite(photo: Path, favorite: bool) -> bool:
    marker = favorite_marker(photo)
    if favorite:
        # Exclusive creation avoids following a pre-existing symlink and
        # leaves repeated requests idempotent.
        try:
            with marker.open("xb"):
                pass
        except FileExistsError:
            if not is_favorite(photo):
                raise
    else:
        marker.unlink(missing_ok=True)
    return favorite

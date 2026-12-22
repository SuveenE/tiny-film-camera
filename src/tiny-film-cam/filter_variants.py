"""Render the three camera-switch looks from a single already captured frame."""

from __future__ import annotations

import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from capture_metadata import delete_capture_metadata, read_capture_metadata, write_photo_filter_metadata
from photo_filters import PhotoFilterName, apply_photo_filter


SWITCH_LOOKS: tuple[PhotoFilterName, ...] = ("black_and_white", "normal", "cool")


class FilterVariantsUnavailable(ValueError):
    """The capture doesn't have a usable ungraded color source."""


def filter_source_path(capture_path: Path) -> Path:
    # An internal JPEG, never a gallery item or a downloadable capture.
    return capture_path.with_name(f".{capture_path.name}.filter-source")


def save_jpeg(path: Path, image, quality: int, *, timestamp_ns: int | None = None) -> None:
    """Publish only complete JPEGs, in a filesystem-atomic rename."""
    with NamedTemporaryFile(dir=path.parent, prefix=".filter-", delete=False) as temp:
        temp_path = Path(temp.name)
        try:
            image.save(temp, format="JPEG", quality=max(1, min(100, quality)))
            temp.close()
            if timestamp_ns is not None:
                os.utime(temp_path, ns=(timestamp_ns, timestamp_ns))
            temp_path.replace(path)
        finally:
            temp_path.unlink(missing_ok=True)


def _filter_id(metadata: dict[str, object]) -> object:
    details = metadata.get("photo_filter")
    return details.get("id") if isinstance(details, dict) else None


def ungraded_source(capture_path: Path, metadata: dict[str, object]) -> Path | None:
    if metadata.get("filter_variant_of"):
        return None
    if _filter_id(metadata) == "normal":
        return capture_path
    # Support older experimental captures with a lossless original, too.
    legacy = capture_path.with_name(f"{capture_path.stem}.original.png")
    for candidate in (legacy, filter_source_path(capture_path)):
        if not candidate.is_symlink() and candidate.is_file():
            return candidate
    return None


def look_copy_path(capture_path: Path, name: PhotoFilterName) -> Path:
    suffix = "bw" if name == "black_and_white" else name
    return capture_path.with_name(f"{capture_path.stem}-{suffix}.jpg")


def save_filter_variants(capture_path: Path, quality: int) -> list[Path]:
    """Return the three looks, including the untouched original if applicable."""
    from PIL import Image

    metadata = read_capture_metadata(capture_path)
    source = ungraded_source(capture_path, metadata)
    if source is None:
        raise FilterVariantsUnavailable("No unfiltered color source was saved for this photo.")

    original_look = _filter_id(metadata)
    outputs: list[Path] = []
    pending: list[tuple[PhotoFilterName, Path, int]] = []
    for index, name in enumerate(SWITCH_LOOKS):
        if name == original_look:
            outputs.append(capture_path)
            continue
        output = look_copy_path(capture_path, name)
        outputs.append(output)
        if output.is_symlink():
            raise FileExistsError(f"A different file already uses {output.name}.")
        if output.exists():
            existing = read_capture_metadata(output)
            if (
                not output.is_file()
                or existing.get("filter_variant_of") != capture_path.name
                or _filter_id(existing) != name
            ):
                raise FileExistsError(f"A different file already uses {output.name}.")
        else:
            pending.append((name, output, index))

    if pending:
        timestamp_ns = capture_path.stat().st_mtime_ns
        with Image.open(source) as opened:
            # Camera-managed files are already rotated. Don't rotate them again.
            with opened.convert("RGB") as image:
                for name, output, index in pending:
                    rendered = apply_photo_filter(image, name)
                    try:
                        # Write metadata first so gallery readers can't see an
                        # output with the wrong filter badge during generation.
                        write_photo_filter_metadata(output, name, variant_of=capture_path.name)
                        try:
                            save_jpeg(output, rendered, quality, timestamp_ns=timestamp_ns - index - 1)
                        except Exception:
                            delete_capture_metadata(output)
                            raise
                    finally:
                        if rendered is not image:
                            rendered.close()
    return outputs

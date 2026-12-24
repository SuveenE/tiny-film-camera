from __future__ import annotations

import argparse
import json
import mimetypes
import shutil
import socket
from dataclasses import replace
from email.utils import formatdate
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock
from urllib.parse import parse_qs, quote, unquote, urlsplit

from battery import battery_status_from_cache
from capture_metadata import delete_capture_metadata, read_capture_metadata
from camera import (
    CameraBusyError,
    CameraCaptureError,
    CameraUnavailableError,
    capture_output_dir_from_env,
    capture_photo,
    capture_settings_from_env,
    record_video,
    video_poster_path,
    video_settings_from_env,
)
from filter_variants import (
    SWITCH_LOOKS,
    FilterVariantsUnavailable,
    filter_source_path,
    look_copy_path,
    save_filter_variants,
    ungraded_source,
)
from favorites import is_favorite, set_favorite
from iphone_export import (
    EXPORT_PREFIX,
    EXPORT_ROUTE,
    EXPORT_TTL_SECONDS,
    MAX_EXPORT_PHOTOS,
    MAX_EXPORT_REQUEST_BYTES,
    ExportLimitReached,
    ExportStore,
    InvalidExport,
    is_exportable_path,
    local_export_origin,
)
from live_preview import LivePreview
import shutter_bridge
from thumbnails import thumbnail
from photo_filters import (
    photo_filter_status_from_cache,
    selected_photo_filter_from_cache,
)


IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}
VIDEO_SUFFIXES = {".mp4"}
CAPTURE_SUFFIXES = IMAGE_SUFFIXES | VIDEO_SUFFIXES
HOME_GALLERY_LIMIT = 50


def media_type_for(path: Path) -> str:
    return "video" if path.suffix.lower() in VIDEO_SUFFIXES else "image"


def default_project_root() -> Path:
    return Path(__file__).resolve().parents[2]


def captures_root(project_root: Path) -> Path:
    return capture_output_dir_from_env(project_root)


def is_capture_image_file(path: Path) -> bool:
    return (
        path.is_file()
        and not path.name.startswith(".")
        and not path.name.lower().endswith(".mp4.poster.jpg")
        and path.suffix.lower() in CAPTURE_SUFFIXES
    )


def is_video_poster_file(path: Path) -> bool:
    return (
        path.is_file()
        and not path.name.startswith(".")
        and path.name.lower().endswith(".mp4.poster.jpg")
    )


def iter_capture_images(project_root: Path) -> list[Path]:
    root = captures_root(project_root)
    if not root.exists():
        return []
    return sorted(
        (path for path in root.rglob("*") if is_capture_image_file(path)),
        key=lambda path: path.stat().st_mtime_ns,
        reverse=True,
    )


def get_capture_image_by_relative_path(
    project_root: Path, relative_path: str
) -> Path | None:
    root = captures_root(project_root)
    decoded_relative = unquote(relative_path).lstrip("/")
    candidate = (root / decoded_relative).resolve()
    try:
        candidate.relative_to(root.resolve())
    except ValueError:
        return None
    if is_capture_image_file(candidate):
        return candidate
    return None


def get_capture_media_by_relative_path(
    project_root: Path, relative_path: str
) -> Path | None:
    root = captures_root(project_root)
    decoded_relative = unquote(relative_path).lstrip("/")
    candidate = (root / decoded_relative).resolve()
    try:
        candidate.relative_to(root.resolve())
    except ValueError:
        return None
    if is_capture_image_file(candidate) or is_video_poster_file(candidate):
        return candidate
    return None


def get_latest_capture_path(project_root: Path) -> Path | None:
    images = iter_capture_images(project_root)
    if not images:
        return None
    return images[0]


def build_capture_image_list(
    project_root: Path, limit: int | None = None
) -> list[dict[str, object]]:
    image_paths = iter_capture_images(project_root)
    if limit is not None:
        image_paths = image_paths[: max(0, limit)]
    return [
        build_capture_image(project_root, image_path)
        for image_path in image_paths
    ]


def parse_capture_list_limit(query: str) -> int | None:
    raw_limit = parse_qs(query).get("limit", [None])[0]
    if raw_limit is None:
        return None
    try:
        limit = int(raw_limit)
    except (TypeError, ValueError):
        return None
    if limit <= 0:
        return None
    return min(limit, HOME_GALLERY_LIMIT)


def build_capture_image(project_root: Path, image_path: Path) -> dict[str, object]:
    root = captures_root(project_root).resolve()
    relative_path = image_path.resolve().relative_to(root).as_posix()
    stat = image_path.stat()
    metadata = read_capture_metadata(image_path)
    photo_filter = metadata.get("photo_filter")
    poster_path = video_poster_path(image_path)
    poster_url = None
    if media_type_for(image_path) == "video" and poster_path.is_file():
        poster_relative_path = poster_path.resolve().relative_to(root).as_posix()
        poster_url = f"/image/captures/{quote(poster_relative_path)}"
    can_export = media_type_for(image_path) == "image" and ungraded_source(image_path, metadata) is not None
    variant_of = metadata.get("filter_variant_of")
    source = (
        Path(relative_path).with_name(variant_of).as_posix()
        if isinstance(variant_of, str) and Path(variant_of).name == variant_of and variant_of not in ("", ".", "..")
        else None
    )
    return {
        "favorite": media_type_for(image_path) == "image" and is_favorite(image_path),
        "favorite_url": f"/api/favorites/{quote(relative_path)}" if media_type_for(image_path) == "image" else None,
        "iphone_exportable": is_exportable_path(relative_path),
        "filter_source": source,
        "filter_variants_url": f"/api/filter-variants/{quote(relative_path)}" if can_export else None,
        "filename": image_path.name,
        "relative_path": relative_path,
        "media_type": media_type_for(image_path),
        "view_url": f"/image/captures/{quote(relative_path)}",
        "thumbnail_url": f"/thumbnail/{quote(relative_path)}" if media_type_for(image_path) == "image" else None,
        "download_url": f"/download/captures/{quote(relative_path)}",
        "delete_url": f"/api/captures/{quote(relative_path)}",
        "modified_unix": stat.st_mtime,
        "size_bytes": stat.st_size,
        "poster_url": poster_url,
        "photo_filter": photo_filter if isinstance(photo_filter, dict) else None,
    }


def related_looks(
    project_root: Path, visible: list[dict[str, object]]
) -> list[dict[str, object]]:
    """Include siblings outside the gallery limit without adding gallery tiles."""
    present = {item["relative_path"] for item in visible}
    source_paths = {
        str(item["filter_source"] or item["relative_path"])
        for item in visible
        if item["filter_source"] or item["filter_variants_url"]
    }
    extra = []
    for name in sorted(source_paths):
        source = get_capture_image_by_relative_path(project_root, quote(name))
        if source is None:
            continue
        candidates = [(name, None)]
        for look in SWITCH_LOOKS:
            copy = look_copy_path(Path(name), look)
            candidates.append((copy.as_posix(), name))
        for relative, parent in candidates:
            if relative in present:
                continue
            path = get_capture_image_by_relative_path(project_root, quote(relative))
            if path is None:
                continue
            photo = build_capture_image(project_root, path)
            if photo["relative_path"] == relative and photo["filter_source"] == parent:
                extra.append(photo)
                present.add(relative)
    return extra


def capture_from_web(project_root: Path, owner: LivePreview | None = None) -> dict[str, object]:
    settings = replace(
        capture_settings_from_env(project_root),
        photo_filter=selected_photo_filter_from_cache(project_root),
    )
    output_path = owner.capture(settings)[0] if owner else capture_photo(settings)
    try:
        output_path.relative_to(captures_root(project_root))
    except ValueError as exc:
        raise RuntimeError(
            "Capture was saved outside the configured captures directory"
        ) from exc
    return build_capture_image(project_root, output_path)


def record_from_web(project_root: Path) -> dict[str, object]:
    output_path = record_video(video_settings_from_env(project_root))
    try:
        output_path.relative_to(captures_root(project_root))
    except ValueError as exc:
        raise RuntimeError(
            "Recording was saved outside the configured captures directory"
        ) from exc
    return build_capture_image(project_root, output_path)


def remove_empty_capture_dirs(project_root: Path, start: Path) -> None:
    root = captures_root(project_root).resolve()
    current = start.resolve()
    while current != root:
        try:
            current.relative_to(root)
        except ValueError:
            return
        try:
            current.rmdir()
        except OSError:
            return
        current = current.parent


def delete_capture_image(
    project_root: Path, relative_path: str
) -> dict[str, object] | None:
    image_path = get_capture_image_by_relative_path(project_root, relative_path)
    if image_path is None:
        return None
    root = captures_root(project_root).resolve()
    deleted_path = image_path.relative_to(root).as_posix()
    deleted_name = image_path.name
    image_path.unlink()
    if media_type_for(image_path) == "video":
        video_poster_path(image_path).unlink(missing_ok=True)
    else:
        filter_source_path(image_path).unlink(missing_ok=True)
        set_favorite(image_path, False)
    delete_capture_metadata(image_path)
    remove_empty_capture_dirs(project_root, image_path.parent)
    return {
        "ok": True,
        "filename": deleted_name,
        "relative_path": deleted_path,
    }


def format_bytes(value: int) -> str:
    amount = float(value)
    for unit in ("B", "KB", "MB", "GB"):
        if amount < 1024 or unit == "GB":
            return f"{amount:.1f} {unit}" if unit != "B" else f"{int(amount)} B"
        amount /= 1024
    return f"{amount:.1f} GB"


def local_ip_address() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(0.2)
            sock.connect(("8.8.8.8", 80))
            return str(sock.getsockname()[0])
    except OSError:
        try:
            return socket.gethostbyname(socket.gethostname())
        except OSError:
            return "127.0.0.1"


def build_device_details(project_root: Path, port: int) -> dict[str, object]:
    disk = shutil.disk_usage(project_root)
    hostname = socket.gethostname().strip() or "tiny-film"
    ip_address = local_ip_address()
    port_suffix = "" if port == 80 else f":{port}"
    images = iter_capture_images(project_root)
    latest = (
        images[0].relative_to(captures_root(project_root)).as_posix()
        if images
        else None
    )
    return {
        "hostname": hostname,
        "ip_address": ip_address,
        "app_url": f"http://{ip_address}{port_suffix}",
        "capture_count": len(images),
        "latest_capture": latest,
        "storage_status": f"{format_bytes(disk.free)} free of {format_bytes(disk.total)}",
        "storage_free_bytes": disk.free,
        "storage_total_bytes": disk.total,
    }


def render_page(page_name: str = "home") -> bytes:
    page = """
    <!doctype html>
    <html lang="en">
      <head>
        <meta charset="utf-8">
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <meta name="theme-color" content="#f7f7f4">
        <title>Suv's Tiny Film Camera</title>
        <style>
          :root {
            color-scheme: light;
            --bg: #f3efe7;
            --surface: #fffdf8;
            --surface-strong: #fff;
            --fg: #1d1b17;
            --muted: #706c63;
            --line: #d9d2c5;
            --accent: #e34f32;
            --accent-dark: #a82f1e;
            --gold: #f3b83f;
            --blue: #4b78c2;
            --shadow: 0 18px 45px rgba(58, 44, 27, 0.09);
          }
          * { box-sizing: border-box; }
          body {
            margin: 0;
            background:
              radial-gradient(circle at 8% -8%, rgba(243, 184, 63, 0.2), transparent 27rem),
              var(--bg);
            color: var(--fg);
            font-family: ui-monospace, "SFMono-Regular", "SF Mono", Consolas, "Liberation Mono", Menlo, monospace;
          }
          main {
            width: min(1080px, 100%);
            margin: 0 auto;
            padding: 20px;
          }
          header {
            display: flex;
            align-items: center;
            justify-content: space-between;
            gap: 18px;
            padding: 9px 0 42px;
          }
          body[data-page="home"] .gallery-only { display: none; }
          body[data-page="gallery"] .home-only { display: none; }
          body[data-page="gallery"] .gallery-only { display: inline-flex; }
          body[data-page="gallery"] header { padding-bottom: 20px; }
          body[data-page="gallery"] .gallery-section {
            border-top: 0;
            padding-top: 6px;
          }
          h1, h2, p { margin: 0; }
          h1 {
            font-size: 20px;
            font-weight: 650;
            letter-spacing: 0;
          }
          h2 { font-size: 22px; line-height: 1.1; font-weight: 650; letter-spacing: 0; }
          section {
            border-top: 1px solid var(--line);
            padding: 20px 0 38px;
          }
          .status {
            color: var(--muted);
            font-size: 14px;
          }
          .visually-hidden {
            border: 0;
            clip: rect(0 0 0 0);
            clip-path: inset(50%);
            height: 1px;
            margin: -1px;
            overflow: hidden;
            padding: 0;
            position: absolute;
            white-space: nowrap;
            width: 1px;
          }
          .latest {
            display: grid;
            gap: 16px;
          }
          .latest-frame {
            min-height: 340px;
            border: 1px solid var(--line);
            border-radius: 20px;
            background: var(--surface-strong);
            display: grid;
            place-items: center;
            overflow: hidden;
            position: relative;
            box-shadow: var(--shadow);
          }
          .latest-frame[data-media="image"] {
            min-height: 0;
            touch-action: pan-y pinch-zoom;
          }
          .latest-frame[data-media="image"] img {
            -webkit-user-drag: none;
          }
          .review-navigation {
            display: grid;
            grid-template-columns: 1fr auto 1fr;
            align-items: center;
            margin: -12px 0;
            gap: 8px;
          }
          .review-navigation[hidden] { display: none; }
          .review-step {
            appearance: none;
            align-items: center;
            background: transparent;
            border: 1px solid transparent;
            border-radius: 999px;
            color: var(--muted);
            cursor: pointer;
            display: inline-flex;
            font: inherit;
            font-size: 12px;
            gap: 3px;
            min-height: 44px;
            min-width: 44px;
            padding: 0 6px;
            justify-self: start;
          }
          .review-step:last-child { justify-self: end; }
          .review-step[aria-disabled="true"] {
            opacity: 0.38;
            cursor: default;
          }
          .review-step svg {
            width: 18px;
            height: 18px;
            fill: none;
            stroke: currentColor;
            stroke-width: 1.8;
            stroke-linecap: round;
            stroke-linejoin: round;
          }
          .review-step:focus-visible,
          .latest-frame:focus-visible {
            outline: 3px solid rgba(75, 120, 194, 0.5);
            outline-offset: 2px;
          }
          .review-counter {
            font-size: 12px;
            color: var(--fg);
            text-align: center;
            white-space: nowrap;
          }
          .review-swipe-hint {
            display: none;
            color: var(--muted);
            font-size: 10px;
            margin-top: 2px;
          }
          @media (pointer: coarse) {
            .review-swipe-hint:not([hidden]) { display: block; }
          }
          .latest-frame img,
          .latest-frame video {
            display: block;
            width: 100%;
            max-height: 68vh;
            object-fit: contain;
          }
          .empty {
            color: var(--muted);
            padding: 42px 16px;
            text-align: center;
          }
          .media-error {
            color: var(--muted);
            display: grid;
            gap: 12px;
            justify-items: center;
            max-width: 380px;
            padding: 44px 24px;
            text-align: center;
          }
          .name {
            overflow-wrap: anywhere;
            font-size: 15px;
          }
          .meta {
            color: var(--muted);
            display: block;
            font-size: 13px;
            margin-top: 4px;
          }
          a.button,
          button.button {
            appearance: none;
            align-items: center;
            background: var(--surface);
            border: 1px solid var(--fg);
            border-radius: 999px;
            color: var(--fg);
            display: inline-flex;
            font-size: 14px;
            font-weight: 600;
            gap: 8px;
            padding: 8px 13px;
            text-decoration: none;
            white-space: nowrap;
          }
          button.button {
            cursor: pointer;
            font-family: inherit;
          }
          a.button.primary,
          button.button.primary {
            background: var(--accent);
            border-color: var(--accent-dark);
            color: #fff;
          }
          .button svg {
            display: block;
            fill: none;
            height: 18px;
            stroke: currentColor;
            stroke-linecap: round;
            stroke-linejoin: round;
            stroke-width: 2;
            width: 18px;
          }
          .button.primary svg {
            color: #ffe7d8;
          }
          button.button:disabled {
            cursor: wait;
            opacity: 0.55;
          }
          .camera-actions {
            display: grid;
            grid-template-columns: minmax(48px, 1fr) minmax(0, 1.6fr) minmax(48px, 1fr);
            gap: 8px;
            margin-inline: auto;
            width: min(100%, 380px);
          }
          .camera-actions .button {
            justify-content: center;
            min-height: 48px;
          }
          .camera-actions .button svg {
            flex: none;
            width: 20px;
            height: 20px;
          }
          .preview-button .preview-stop,
          .preview-button[data-active] .preview-dot { display: none; }
          .preview-button[data-active] .preview-stop { display: inline; }
          .camera-actions .primary {
            justify-content: space-between;
            padding-inline: 12px 10px;
            background: #b83b28;
          }
          .shutter-mode {
            display: grid;
            flex: none;
            place-items: center;
            width: 26px;
            height: 26px;
            border-radius: 50%;
          }
          .camera-actions .primary .shutter-mode svg {
            color: inherit;
            width: 16px;
            height: 16px;
          }
          .shutter-mode[data-fallback] { opacity: 0.72; }
          .shutter-mode [data-glyph] { display: none; }
          .shutter-mode[data-filter="black_and_white"] [data-glyph="black_and_white"],
          .shutter-mode[data-filter="normal"] [data-glyph="normal"],
          .shutter-mode[data-filter="cool"] [data-glyph="cool"] { display: inline; }
          .camera-actions .primary svg {
            width: 26px;
            height: 26px;
          }
          .shutter-mode[data-filter="black_and_white"] {
            background: #34343a;
            color: #fff;
          }
          .shutter-mode[data-filter="normal"] {
            background: #ffe1a0;
            color: #9a5d00;
          }
          .shutter-mode[data-filter="cool"] {
            background: #dce9ff;
            color: #285ba9;
          }
          .battery-summary {
            align-items: center;
            color: #367552;
            display: inline-flex;
            flex: 0 0 auto;
            font-size: 14px;
            font-weight: 650;
            gap: 7px;
            white-space: nowrap;
          }
          .battery-summary.warning {
            color: var(--accent);
          }
          .battery-summary svg {
            display: block;
            fill: none;
            height: 22px;
            stroke: currentColor;
            stroke-linecap: round;
            stroke-linejoin: round;
            stroke-width: 2;
            width: 22px;
          }
          .section-heading {
            display: flex;
            align-items: baseline;
            justify-content: space-between;
            gap: 16px;
            margin-bottom: 14px;
          }
          .gallery-heading-actions {
            align-items: center;
            display: flex;
            flex-wrap: wrap;
            gap: 10px;
          }
          .latest .section-heading {
            margin-bottom: 0;
          }
          .capture-browser {
            display: grid;
            gap: 14px;
            grid-template-columns: repeat(auto-fill, minmax(148px, 1fr));
          }
          body[data-favorites] .capture-browser {
            grid-template-columns: repeat(auto-fill, minmax(190px, 1fr));
          }
          .gallery-tabs {
            display: flex;
            gap: 8px;
            flex-wrap: wrap;
            margin: 0 0 16px;
          }
          .gallery-tabs .button {
            min-height: 40px;
            border-color: var(--line);
          }
          .gallery-tabs .button[aria-current="page"] {
            background: var(--fg);
            border-color: var(--fg);
            color: var(--surface);
          }
          body[data-page="home"] .gallery-tabs .all-captures { display: none; }
          .gallery-tabs .favorites-link svg { color: var(--accent); }
          .gallery-tabs .favorites-link[aria-current="page"] svg {
            fill: var(--accent);
            stroke: var(--accent);
          }
          .favorite-empty {
            grid-column: 1 / -1;
            min-height: 200px;
            background: var(--surface);
            border: 1px dashed var(--line);
            border-radius: 16px;
            padding: 32px 16px;
            text-align: center;
            display: grid;
            place-content: center;
            justify-items: center;
            gap: 10px;
          }
          .favorite-empty svg {
            width: 32px;
            height: 32px;
            fill: none;
            stroke: var(--accent);
            stroke-width: 1.5;
          }
          .favorite-empty p { color: var(--muted); font-size: 13px; }
          .favorite-empty a { margin-top: 4px; }
          .favorite-feedback {
            position: fixed;
            bottom: 16px;
            left: 16px;
            right: 16px;
            margin: 0 auto;
            width: fit-content;
            max-width: calc(100% - 32px);
            z-index: 10;
            background: var(--surface);
            color: var(--accent-dark);
            border: 1px solid var(--accent);
            border-radius: 12px;
            padding: 12px 16px;
            box-shadow: var(--shadow);
            font-size: 13px;
          }
          .favorite-feedback:empty { display: none; }
          .iphone-export-bar {
            position: sticky;
            top: 8px;
            z-index: 4;
            display: flex;
            align-items: center;
            flex-wrap: wrap;
            gap: 8px;
            padding: 10px;
            margin: 0 0 10px;
            background: var(--surface);
            border: 1px solid var(--line);
            border-radius: 12px;
            box-shadow: var(--shadow);
          }
          .iphone-export-bar[hidden],
          .iphone-export-bar [hidden],
          .iphone-export-help[hidden] { display: none; }
          .iphone-export-count {
            flex: 1;
            font-size: 12px;
            font-weight: 650;
          }
          .iphone-export-bar .button { min-height: 40px; justify-content: center; }
          .iphone-export-status {
            flex: 1 0 100%;
            font-size: 11px;
            line-height: 1.4;
            color: var(--muted);
          }
          .iphone-export-status:empty { display: none; }
          .iphone-export-help {
            margin: 0 0 14px;
            color: var(--muted);
            font-size: 12px;
            line-height: 1.5;
          }
          .iphone-export-help summary {
            cursor: pointer;
            text-decoration: underline;
            width: fit-content;
          }
          .iphone-export-help ol { padding-left: 20px; }
          .export-check {
            position: absolute;
            right: 6px;
            top: 6px;
            width: 25px;
            height: 25px;
            display: grid;
            place-items: center;
            border: 1px solid rgba(29, 27, 23, 0.45);
            background: rgba(255, 253, 248, 0.9);
            color: transparent;
            border-radius: 50%;
          }
          .export-check svg {
            width: 16px;
            height: 16px;
            stroke: currentColor;
            fill: none;
            stroke-width: 2.2;
            stroke-linejoin: round;
            stroke-linecap: round;
          }
          .gallery-item.export-selected .gallery-thumb { border-color: var(--blue); }
          .gallery-item.export-selected .export-check {
            background: var(--blue);
            border-color: var(--blue);
            color: #fff;
          }
          .gallery-item.export-unavailable .gallery-preview {
            opacity: 0.48;
            cursor: default;
          }
          .gallery-item {
            contain-intrinsic-size: auto 150px;
            content-visibility: auto;
            display: grid;
            gap: 7px;
            min-width: 0;
            overflow: hidden;
            position: relative;
          }
          .gallery-preview {
            appearance: none;
            background: transparent;
            border: 0;
            color: var(--fg);
            cursor: pointer;
            display: grid;
            font-family: inherit;
            gap: 7px;
            min-width: 0;
            padding: 0;
            text-align: left;
            width: 100%;
          }
          .gallery-thumb {
            aspect-ratio: 4 / 3;
            background: #e8e2d8;
            border: 2px solid transparent;
            border-radius: 14px;
            display: grid;
            overflow: hidden;
            place-items: center;
            position: relative;
            transition: border-color 140ms ease, transform 140ms ease;
          }
          .gallery-item:hover .gallery-thumb {
            transform: translateY(-2px);
          }
          .gallery-item.selected .gallery-thumb {
            border-color: var(--blue);
          }
          .gallery-thumb img {
            display: block;
            height: 100%;
            width: 100%;
            object-fit: cover;
          }
          .gallery-load {
            align-items: center;
            color: var(--muted);
            display: flex;
            flex-direction: column;
            font-size: 12px;
            gap: 7px;
          }
          .gallery-load svg {
            fill: none;
            height: 28px;
            stroke: currentColor;
            stroke-linecap: round;
            stroke-linejoin: round;
            stroke-width: 1.7;
            width: 28px;
          }
          .gallery-video {
            align-content: center;
            background: linear-gradient(145deg, #272b36, #46506c);
            color: #fff;
            display: grid;
            height: 100%;
            justify-items: center;
            width: 100%;
          }
          .gallery-video svg {
            fill: rgba(255, 255, 255, 0.22);
            height: 42px;
            stroke: #fff;
            stroke-linejoin: round;
            stroke-width: 1.5;
            width: 42px;
          }
          .media-badge {
            align-items: center;
            -webkit-backdrop-filter: blur(8px);
            backdrop-filter: blur(8px);
            background: rgba(20, 20, 20, 0.72);
            border-radius: 999px;
            bottom: 7px;
            color: #fff;
            display: inline-flex;
            font-size: 10px;
            gap: 4px;
            padding: 4px 7px;
            position: absolute;
            right: 7px;
          }
          .media-badge svg {
            fill: currentColor;
            height: 9px;
            stroke: none;
            width: 9px;
          }
          .gallery-caption {
            color: var(--muted);
            font-size: 11px;
            overflow: hidden;
            padding: 0 2px;
            text-overflow: ellipsis;
            white-space: nowrap;
          }
          .capture-info {
            display: grid;
            grid-template-columns: minmax(0, 1fr) auto;
            gap: 12px;
            align-items: center;
          }
          .capture-controls {
            display: flex;
            align-items: center;
            gap: 8px;
          }
          .look-tray {
            grid-column: 1 / -1;
            display: grid;
            gap: 12px;
            padding: 13px;
            border: 1px solid #373126;
            border-radius: 16px;
            background: #25221c;
            color: #fff8eb;
          }
          .look-tray-header {
            display: flex;
            flex-wrap: wrap;
            align-items: center;
            justify-content: space-between;
            gap: 8px;
            min-height: 28px;
          }
          .look-tray-title {
            font-size: 14px;
            font-weight: 700;
            letter-spacing: 0.02em;
          }
          .look-tray-subtitle {
            display: block;
            margin-top: 3px;
            color: #cabfab;
            font-size: 11px;
          }
          .look-save {
            appearance: none;
            border: 1px solid transparent;
            border-radius: 999px;
            min-height: 44px;
            padding: 0 13px;
            background: #f0c780;
            color: #302317;
            font-family: inherit;
            font-size: 12px;
            font-weight: 700;
            cursor: pointer;
          }
          .look-save:disabled { opacity: 0.72; cursor: wait; }
          .look-options {
            display: grid;
            grid-template-columns: repeat(3, minmax(0, 1fr));
            gap: 8px;
          }
          .look-choice {
            min-width: 0;
            padding: 3px;
            display: grid;
            gap: 5px;
            text-align: center;
            border: 1px solid #675d4b;
            border-radius: 9px;
            color: #eee3cf;
            background: transparent;
            font-family: inherit;
            font-size: 11px;
            cursor: pointer;
          }
          .look-choice[aria-pressed="true"] {
            border-color: #f0c780;
            background: #4b3c28;
            color: #fff5dd;
          }
          .look-thumb {
            display: block;
            position: relative;
            aspect-ratio: 3 / 2;
            overflow: hidden;
            border-radius: 5px;
            background: #100e0b;
          }
          .look-thumb img {
            display: block;
            width: 100%;
            height: 100%;
            object-fit: cover;
          }
          .look-original {
            position: absolute;
            left: 3px;
            bottom: 3px;
            padding: 2px 4px;
            border-radius: 4px;
            background: #201b14;
            color: #fff8eb;
            font-size: 9px;
          }
          .look-choice-label { padding-bottom: 2px; }
          .look-feedback { margin: 0; font-size: 12px; }
          .look-feedback:empty { display: none; }
          .look-tray .look-feedback { color: #f5cf93; }
          .look-tray button:focus-visible { outline: 2px solid #fff; outline-offset: 3px; }
          .gallery-look-action .look-save {
            min-height: 36px;
            padding: 0 8px;
            border-color: var(--line);
            background: transparent;
            color: var(--fg);
            font-size: 11px;
          }
          .gallery-look-action .look-feedback { color: var(--muted); }
          a.icon-button,
          button.icon-button {
            appearance: none;
            align-items: center;
            background: transparent;
            border: 1px solid var(--fg);
            border-radius: 50%;
            color: var(--fg);
            cursor: pointer;
            display: inline-flex;
            flex: 0 0 auto;
            height: 42px;
            justify-content: center;
            padding: 0;
            text-decoration: none;
            width: 42px;
          }
          button.icon-button {
            font-family: inherit;
          }
          .capture-stage .icon-button {
            background: rgba(247, 247, 244, 0.94);
            margin: 0 8px;
          }
          .icon-button svg {
            display: block;
            fill: none;
            height: 20px;
            stroke: currentColor;
            stroke-linecap: round;
            stroke-linejoin: round;
            stroke-width: 2;
            width: 20px;
          }
          button.icon-button:disabled {
            cursor: default;
            opacity: 0.35;
          }
          .icon-button.favorite-toggle[aria-pressed="true"] {
            color: var(--accent-dark);
            border-color: var(--accent-dark);
            background: #ffeadf;
          }
          .icon-button.favorite-toggle[aria-pressed="true"] svg { fill: currentColor; }
          .icon-button.favorite-toggle[aria-disabled="true"] {
            opacity: 0.65;
            cursor: wait;
          }
          /* Keep the tile heart visually small without shrinking the touch target. */
          .gallery-item .favorite-toggle,
          .gallery-item .favorite-toggle[aria-pressed="true"] {
            position: absolute;
            top: 2px;
            right: 2px;
            z-index: 1;
            width: 44px;
            height: 44px;
            border: 0;
            padding: 0;
            background: transparent;
            color: #fff;
          }
          .gallery-item .favorite-toggle::before {
            content: "";
            position: absolute;
            top: 2px;
            right: 2px;
            width: 26px;
            height: 26px;
            border-radius: 50%;
            background: rgba(24, 22, 19, 0.55);
            pointer-events: none;
          }
          .gallery-item .favorite-toggle svg {
            position: absolute;
            top: 7px;
            right: 7px;
            width: 16px;
            height: 16px;
            stroke-width: 1.8;
            pointer-events: none;
          }
          .gallery-item .favorite-toggle[aria-pressed="true"] {
            color: #ffad98;
          }
          .gallery-item .favorite-toggle:focus-visible {
            outline-offset: -3px;
          }
          .capture-controls .favorite-toggle,
          .capture-controls .favorite-toggle[aria-pressed="true"] {
            border-color: var(--line);
            background: transparent;
          }
          .icon-button.danger {
            border-color: var(--accent);
            color: var(--accent);
          }
          .gallery-preview:focus-visible,
          .button:focus-visible,
          .icon-button:focus-visible {
            outline: 3px solid rgba(75, 120, 194, 0.4);
            outline-offset: 3px;
          }
          .details {
            display: grid;
            border-top: 1px solid var(--line);
          }
          .metric-grid {
            display: grid;
            border-bottom: 1px solid var(--line);
          }
          .metric-grid.primary {
            grid-template-columns: repeat(2, minmax(0, 1fr));
          }
          .metric-grid.secondary {
            grid-template-columns: repeat(3, minmax(0, 1fr));
          }
          .metric {
            min-width: 0;
            padding: 13px 14px;
            border-right: 1px solid var(--line);
          }
          .metric:last-child {
            border-right: 0;
          }
          .metric .value {
            margin-top: 4px;
          }
          .detail {
            display: grid;
            grid-template-columns: 140px 1fr;
            gap: 16px;
            padding: 13px 14px;
            border-bottom: 1px solid var(--line);
          }
          .label {
            color: var(--muted);
            font-size: 12px;
          }
          .value {
            font-size: 13px;
            overflow-wrap: anywhere;
          }
          .value.warning {
            color: var(--accent);
            font-weight: 600;
          }
          @media (max-width: 640px) {
            main { padding: 14px; }
            header {
              align-items: flex-start;
              padding-bottom: 34px;
            }
            h1 { font-size: 18px; }
            .section-heading {
              align-items: flex-start;
              flex-direction: column;
            }
            .gallery-heading-actions { width: 100%; }
            .latest-frame { min-height: 220px; }
            .capture-browser {
              gap: 11px 8px;
              grid-template-columns: repeat(3, minmax(0, 1fr));
            }
            body[data-favorites] .capture-browser {
              grid-template-columns: repeat(2, minmax(0, 1fr));
              gap: 12px;
            }
            .gallery-thumb { border-radius: 10px; }
            .capture-info { grid-template-columns: minmax(0, 1fr) auto; }
            .capture-info .name { font-size: 12px; }
            .capture-info .meta { font-size: 10px; }
            .icon-button { height: 38px; width: 38px; }
            .metric { padding: 13px 10px; }
            .detail { grid-template-columns: 1fr; gap: 3px; }
          }
          .live-preview { margin: 0 0 14px; }
          .live-preview .status:not(:empty) { margin-bottom: 8px; }
          .live-preview img {
            display: block;
            width: 100%;
            max-height: 65vh;
            object-fit: contain;
            background: #111;
            border-radius: 12px;
          }
          .live-preview img[hidden],
          .latest-frame[hidden],
          .capture-info[hidden] { display: none; }
          @media (prefers-reduced-motion: reduce) {
            .gallery-thumb { transition: none; }
          }
        </style>
      </head>
      <body data-page="__PAGE_NAME__">
        <main>
          <p class="status visually-hidden" id="status" aria-live="polite">Checking captures...</p>
          <header>
            <h1 id="page-title">Suv's Tiny Film Camera</h1>
            <a class="button gallery-only" href="/" id="back-button">
              <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m15 18-6-6 6-6"></path></svg>
              Back
            </a>
            <div class="battery-summary home-only" id="battery-summary" aria-label="Battery unavailable" title="Battery unavailable">
              <svg viewBox="0 0 24 24" aria-hidden="true">
                <path d="M20 10v4"></path>
                <rect x="3" y="7" width="15" height="10" rx="2"></rect>
                <path d="M7 11h6"></path>
              </svg>
              <span id="battery-summary-percent">--%</span>
            </div>
          </header>

          <section class="latest home-only">
            <div class="section-heading">
              <div class="camera-actions">
                <button class="button preview-button" id="live-preview-button" type="button"
                        aria-label="Live Preview" title="Live Preview"
                        aria-controls="live-preview-panel" aria-expanded="false">
                  <svg viewBox="0 0 24 24" aria-hidden="true">
                    <path d="M8 4H4v4m12-4h4v4M4 16v4h4m12-4v4h-4"></path>
                    <circle class="preview-dot" cx="12" cy="12" r="2"></circle>
                    <rect class="preview-stop" x="9" y="9" width="6" height="6" rx="1" fill="currentColor"></rect>
                  </svg>
                </button>
                <button class="button primary" id="capture-button" type="button"
                        aria-label="Take Photo" title="Take Photo" aria-describedby="shutter-mode-description">
                  <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h3l2-3h6l2 3h3a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V9a2 2 0 0 1 2-2Z"></path><circle cx="12" cy="13" r="4"></circle></svg>
                  <span class="shutter-mode" id="shutter-mode" data-filter="normal" data-fallback aria-hidden="true">
                    <svg viewBox="0 0 24 24">
                      <g data-glyph="black_and_white"><circle cx="12" cy="12" r="8"></circle><path d="M12 4a8 8 0 0 1 0 16Z"></path></g>
                      <g data-glyph="normal"><circle cx="12" cy="12" r="4"></circle><path d="M12 2v2M12 20v2M4.93 4.93l1.42 1.42M17.66 17.66l1.41 1.41M2 12h2M20 12h2M4.93 19.07l1.42-1.42M17.66 6.34l1.41-1.41"></path></g>
                      <g data-glyph="cool"><path d="M12 2v20M4 6l16 12M20 6 4 18M8.5 4 12 6l3.5-2M8.5 20l3.5-2 3.5 2M3.5 10 7 12l-3.5 2M20.5 10 17 12l3.5 2"></path></g>
                    </svg>
                  </span>
                </button>
                <span class="visually-hidden" id="shutter-mode-description" aria-live="polite">Checking photo filter</span>
                <button class="button record" id="record-button" type="button"
                        aria-label="Record 10s" title="Record 10s">
                  <svg viewBox="0 0 24 24" aria-hidden="true">
                    <rect x="3" y="8" width="12" height="11" rx="2"></rect>
                    <path d="m15 12 6-4v11l-6-4"></path>
                    <circle cx="6" cy="5" r="3"></circle>
                    <circle cx="12" cy="5" r="3"></circle>
                  </svg>
                </button>
              </div>
            </div>
            <div class="live-preview" id="live-preview-panel" hidden>
              <p class="status" id="live-preview-status" role="status"></p>
              <img id="live-preview-image" alt="Live view from the camera" hidden>
            </div>
            <div class="latest-frame" id="latest-frame"></div>
            <div class="review-navigation" id="review-navigation" role="group" aria-label="Review recent captures" hidden>
              <button class="review-step" id="review-newer" type="button" aria-label="Newer capture" aria-controls="latest-frame">
                <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m15 18-6-6 6-6"></path></svg>
                Newer
              </button>
              <div class="review-counter">
                <span id="review-counter" role="status" aria-live="polite" aria-atomic="true"></span>
                <span class="review-swipe-hint" aria-hidden="true">Swipe photo</span>
              </div>
              <button class="review-step" id="review-older" type="button" aria-label="Older capture" aria-controls="latest-frame">
                Older
                <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m9 18 6-6-6-6"></path></svg>
              </button>
            </div>
            <div class="capture-info" id="capture-info"></div>
          </section>

          <section class="gallery-section">
            <div class="section-heading">
              <h2>Gallery</h2>
              <div class="gallery-heading-actions">
                <p class="status" id="gallery-count"></p>
                <a class="button home-only" href="/gallery" id="view-gallery-button">View Gallery</a>
                <button type="button" class="button gallery-only" id="iphone-select" aria-controls="iphone-export-bar" aria-expanded="false">Select photos</button>
              </div>
            </div>
            <nav class="gallery-tabs" aria-label="Gallery collections">
              <a class="button all-captures" href="/gallery" id="all-captures-link">All captures</a>
              <a class="button favorites-link" href="/favorites" id="favorites-link">
                <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20.8 4.6a5.4 5.4 0 0 0-7.6 0L12 5.8l-1.2-1.2a5.4 5.4 0 0 0-7.6 7.6L12 21l8.8-8.8a5.4 5.4 0 0 0 0-7.6Z"></path></svg>
                Favorites
              </a>
            </nav>
            <div class="iphone-export-bar" id="iphone-export-bar" hidden>
              <span class="iphone-export-count" id="iphone-export-count" aria-live="polite">0 selected</span>
              <button class="button primary" type="button" id="iphone-prepare" disabled>Send to iPhone</button>
              <a class="button primary" id="iphone-open-shortcut" hidden>Open Shortcut</a>
              <p class="iphone-export-status" id="iphone-export-status" role="status"></p>
            </div>
            <details class="iphone-export-help" id="iphone-export-help" hidden>
              <summary>One-time Shortcut setup</summary>
              <ol>
                <li>In Photos, create a regular album called <strong>Tiny Film Cam Photos</strong>.</li>
                <li>In Shortcuts, create a shortcut named <strong>Send Tiny Film Photos</strong>.</li>
                <li>Add <strong>Get Contents of URL</strong>; set the URL to the <strong>Shortcut Input</strong> variable (text/URL).</li>
                <li>Add <strong>Get Dictionary Value</strong> for key <strong>photos</strong>, using the first action's result.</li>
                <li>Add <strong>Repeat with Each</strong> for the dictionary value. Within the repeat, add <strong>Get Contents of URL</strong> for <strong>Repeat Item</strong>, then <strong>Save to Photo Album</strong> using that downloaded image. Choose <strong>Tiny Film Cam Photos</strong>.</li>
                <li>Finish the shortcut; allow local network and Photos access when prompted. Stay connected to camera Wi-Fi during transfer.</li>
              </ol>
              <p>Choose JPEGs, prepare the transfer, then tap Open Shortcut. Transfers expire in 10 minutes; running one again may add duplicates. Camera originals are never deleted.</p>
            </details>
            <p class="favorite-feedback" id="favorite-feedback" role="status"></p>
            <div class="capture-browser" id="capture-browser"></div>
          </section>

          <section class="home-only">
            <h2>Battery</h2>
            <div class="details" id="battery-details"></div>
          </section>

          <section class="home-only">
            <h2>Device</h2>
            <div class="details" id="device-details"></div>
          </section>
        </main>

        <script>
          const isGalleryPage = document.body.dataset.page === "gallery";
          const isFavoritesPage = isGalleryPage && window.location.pathname === "/favorites";
          const pendingFavorites = new Set();
          const favoriteFeedback = document.getElementById("favorite-feedback");
          const HOME_GALLERY_LIMIT = __HOME_GALLERY_LIMIT__;
          const MAX_EXPORT_PHOTOS = __MAX_EXPORT_PHOTOS__;
          const iphoneSelect = document.getElementById("iphone-select");
          const iphoneBar = document.getElementById("iphone-export-bar");
          const iphoneCount = document.getElementById("iphone-export-count");
          const iphonePrepare = document.getElementById("iphone-prepare");
          const iphoneOpenShortcut = document.getElementById("iphone-open-shortcut");
          const iphoneStatus = document.getElementById("iphone-export-status");
          const iphoneHelp = document.getElementById("iphone-export-help");
          const selectedExportPaths = new Set();
          let exportMode = false;
          let exportPreparing = false;
          let exportRevision = 0;
          let exportExpiresAt = 0;
          const INITIAL_THUMBNAIL_LIMIT = 3;
          const statusElement = document.getElementById("status");
          const latestFrame = document.getElementById("latest-frame");
          const reviewNavigation = document.getElementById("review-navigation");
          const reviewNewer = document.getElementById("review-newer");
          const reviewOlder = document.getElementById("review-older");
          const reviewCounter = document.getElementById("review-counter");
          const reviewSwipeHint = reviewNavigation.querySelector(".review-swipe-hint");
          const captureInfo = document.getElementById("capture-info");
          const captureBrowser = document.getElementById("capture-browser");
          const galleryCount = document.getElementById("gallery-count");
          const deviceDetails = document.getElementById("device-details");
          const batteryDetails = document.getElementById("battery-details");
          const batterySummary = document.getElementById("battery-summary");
          const batterySummaryPercent = document.getElementById("battery-summary-percent");
          const captureButton = document.getElementById("capture-button");
          const shutterMode = document.getElementById("shutter-mode");
          const shutterModeDescription = document.getElementById("shutter-mode-description");
          const recordButton = document.getElementById("record-button");
          let captureImages = [];
          const loadedThumbnailPaths = new Set();
          const filterExports = new Map();
          const LOOK_MODES = [
            ["black_and_white", "B&W", "Black & white"],
            ["normal", "Normal", "Normal"],
            ["cool", "Cool", "Cool"],
          ];
          const lookFamilies = new Map();
          let totalCaptureCount = 0;
          let selectedCaptureIndex = 0;
          let reviewSwipe = null;
          let renderedCaptureKey = "";
          let renderedGalleryKey = "";
          let imageRequestId = 0;

          if (isGalleryPage) {
            document.title = isFavoritesPage ? "Favorites · Suv's Tiny Film Camera" : "Gallery · Suv's Tiny Film Camera";
            document.getElementById(isFavoritesPage ? "favorites-link" : "all-captures-link")
              .setAttribute("aria-current", "page");
            if (isFavoritesPage) {
              document.body.setAttribute("data-favorites", "");
              document.querySelector(".gallery-section h2").textContent = "Favorites";
            }
          }

          function formatBytes(value) {
            if (!Number.isFinite(value)) return "";
            const units = ["B", "KB", "MB", "GB"];
            let amount = value;
            let index = 0;
            while (amount >= 1024 && index < units.length - 1) {
              amount /= 1024;
              index += 1;
            }
            return index === 0 ? `${amount} ${units[index]}` : `${amount.toFixed(1)} ${units[index]}`;
          }

          function formatDate(seconds) {
            if (!seconds) return "";
            return new Date(seconds * 1000).toLocaleString();
          }

          function formatFixed(value, digits, unit) {
            const number = Number(value);
            if (!Number.isFinite(number)) return "";
            return `${number.toFixed(digits)} ${unit}`;
          }

          function formatPercent(value) {
            const number = Number(value);
            if (!Number.isFinite(number)) return "";
            return `${number.toFixed(1)}%`;
          }

          function titleCase(value) {
            if (!value) return "";
            return String(value).replace(/\\b\\w/g, (letter) => letter.toUpperCase());
          }

          function iconSvg(name) {
            const icons = {
              heart: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20.8 4.6a5.4 5.4 0 0 0-7.6 0L12 5.8l-1.2-1.2a5.4 5.4 0 0 0-7.6 7.6L12 21l8.8-8.8a5.4 5.4 0 0 0 0-7.6Z"></path></svg>',
              delete: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 6h18"></path><path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"></path><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"></path><path d="M10 11v6"></path><path d="M14 11v6"></path></svg>',
              download: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"></path><path d="M7 10l5 5 5-5"></path><path d="M12 15V3"></path></svg>',
              load: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="2"></rect><path d="m3 16 5-5 4 4 3-3 6 6"></path></svg>',
              video: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="5" width="13" height="14" rx="2"></rect><path d="m16 10 5-3v10l-5-3Z"></path></svg>',
              play: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m9 7 8 5-8 5Z"></path></svg>',
            };
            return icons[name] || "";
          }

          function makeIconButton(tagName, iconName, label) {
            const element = document.createElement(tagName);
            element.className = "icon-button";
            element.title = label;
            element.setAttribute("aria-label", label);
            element.innerHTML = iconSvg(iconName);
            if (tagName === "button") {
              element.type = "button";
            }
            return element;
          }

          function syncFavoriteButtons() {
            const photos = new Map(captureImages.map((photo) => [photo.relative_path, photo]));
            for (const button of document.querySelectorAll(".favorite-toggle")) {
              const photo = photos.get(button.dataset.path);
              if (!photo) continue;
              button.setAttribute("aria-pressed", String(Boolean(photo.favorite)));
              button.title = photo.favorite ? "Remove from Favorites" : "Add to Favorites";
              button.setAttribute("aria-disabled", String(pendingFavorites.has(photo.relative_path)));
            }
          }

          function makeFavoriteButton(image) {
            const button = makeIconButton("button", "heart", `Favorite ${image.filename}`);
            button.classList.add("favorite-toggle");
            button.dataset.path = image.relative_path;
            button.setAttribute("aria-pressed", String(Boolean(image.favorite)));
            button.title = image.favorite ? "Remove from Favorites" : "Add to Favorites";
            button.setAttribute("aria-disabled", String(pendingFavorites.has(image.relative_path)));
            button.addEventListener("click", async () => {
              const path = image.relative_path;
              const photo = captureImages.find((entry) => entry.relative_path === path);
              if (!photo || pendingFavorites.has(path)) return;
              const desired = !photo.favorite;
              const hadFocus = document.activeElement === button;
              pendingFavorites.add(path);
              favoriteFeedback.textContent = "";
              syncFavoriteButtons();
              try {
                const response = await fetch(`${photo.favorite_url}?favorite=${desired ? 1 : 0}`, {
                  method: "POST",
                  headers: { "X-Tiny-Film-Favorite": "1" },
                });
                const data = await response.json();
                if (!response.ok) throw new Error(data.error || "Could not update Favorites.");
                // Discard any polling response that started before the update.
                imageRequestId += 1;
                for (const entry of captureImages) {
                  if (entry.relative_path === path) entry.favorite = Boolean(data.favorite);
                }
                if (isFavoritesPage && !data.favorite) {
                  const focus = hadFocus && (document.activeElement === button || document.activeElement === document.body);
                  const index = captureImages.findIndex((entry) => entry.relative_path === path);
                  captureImages = captureImages.filter((entry) => entry.relative_path !== path);
                  totalCaptureCount = captureImages.length;
                  renderGallery();
                  if (focus) {
                    const remaining = captureBrowser.querySelectorAll(".favorite-toggle");
                    (remaining[Math.min(index, remaining.length - 1)] || document.getElementById("all-captures-link"))
                      .focus({ preventScroll: true });
                  }
                }
                statusElement.textContent = data.favorite ? "Added to Favorites" : "Removed from Favorites";
              } catch (error) {
                favoriteFeedback.textContent = error.message || "Could not update Favorites. Try again.";
                statusElement.textContent = favoriteFeedback.textContent;
              } finally {
                pendingFavorites.delete(path);
                syncFavoriteButtons();
              }
            });
            return button;
          }

          function selectCapture(index) {
            if (index < 0 || index >= captureImages.length) return;
            selectedCaptureIndex = index;
            renderSelectedCapture();
            renderGallery();
          }

          function renderReviewNavigation() {
            const image = captureImages[selectedCaptureIndex];
            const reviewing = !isGalleryPage && !previewRequested && Boolean(image);
            const count = captureImages.length;
            reviewNavigation.hidden = !reviewing || count < 2;
            const canSwipe = reviewing && image.media_type === "image" && count > 1;
            reviewSwipeHint.hidden = !canSwipe;
            if (canSwipe) {
              latestFrame.tabIndex = 0;
              latestFrame.setAttribute("role", "group");
              latestFrame.setAttribute("aria-label", "Photo review. Swipe or use left and right arrow keys to browse.");
            } else {
              latestFrame.removeAttribute("tabindex");
              latestFrame.removeAttribute("role");
              latestFrame.removeAttribute("aria-label");
            }
            if (reviewNavigation.hidden) return;
            const position = `${selectedCaptureIndex + 1} / ${count}`;
            if (reviewCounter.textContent !== position) reviewCounter.textContent = position;
            reviewNewer.setAttribute("aria-disabled", String(selectedCaptureIndex === 0));
            reviewOlder.setAttribute("aria-disabled", String(selectedCaptureIndex === count - 1));
          }

          function stepReview(step) {
            if (isGalleryPage || previewRequested || reviewNavigation.hidden) return;
            const index = selectedCaptureIndex + step;
            if (index >= 0 && index < captureImages.length) selectCapture(index);
          }

          function reviewSwipeStep(dx, dy) {
            // Let vertical scrolling, taps and diagonal drags pass through.
            if (Math.abs(dx) < 48 || Math.abs(dx) <= 1.35 * Math.abs(dy)) return 0;
            return dx < 0 ? 1 : -1;
          }

          function bindReviewNavigation() {
            reviewOlder.addEventListener("click", () => stepReview(1));
            reviewNewer.addEventListener("click", () => stepReview(-1));
            latestFrame.addEventListener("keydown", (event) => {
              if (event.target !== latestFrame || previewRequested || latestFrame.dataset.media !== "image") return;
              if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
                event.preventDefault();
                stepReview(event.key === "ArrowRight" ? 1 : -1);
              }
            });
            latestFrame.addEventListener("pointerdown", (event) => {
              if (!event.isPrimary) {
                // Ignore multipoint gestures so pinch zoom remains native.
                reviewSwipe = null;
                return;
              }
              if (previewRequested || reviewNavigation.hidden || latestFrame.dataset.media !== "image"
                  || (event.pointerType !== "touch" && event.pointerType !== "pen")
                  || (window.visualViewport?.scale || 1) > 1.01) return;
              reviewSwipe = {
                pointerId: event.pointerId,
                x: event.clientX,
                y: event.clientY,
                path: captureImages[selectedCaptureIndex]?.relative_path,
              };
              latestFrame.setPointerCapture(event.pointerId);
            });
            latestFrame.addEventListener("pointerup", (event) => {
              const start = reviewSwipe;
              if (!start || event.pointerId !== start.pointerId) return;
              reviewSwipe = null;
              if (previewRequested || latestFrame.dataset.media !== "image"
                  || captureImages[selectedCaptureIndex]?.relative_path !== start.path) return;
              const step = reviewSwipeStep(event.clientX - start.x, event.clientY - start.y);
              if (step) stepReview(step);
            });
            for (const event of ["pointercancel", "lostpointercapture"]) {
              latestFrame.addEventListener(event, () => { reviewSwipe = null; });
            }
          }

          function clampCaptureIndex(index, images) {
            if (!images.length) return 0;
            return Math.max(0, Math.min(index, images.length - 1));
          }

          function renderCaptureInfo(image) {
            captureInfo.innerHTML = "";
            const text = document.createElement("div");
            const name = document.createElement("div");
            name.className = "name";
            name.textContent = image.filename || image.relative_path;
            name.title = image.relative_path || "";
            const meta = document.createElement("span");
            meta.className = "meta";
            const filterLabel = image.photo_filter && image.photo_filter.label
              ? image.photo_filter.label
              : "";
            meta.title = formatDate(image.modified_unix);
            meta.textContent = [filterLabel, formatBytes(image.size_bytes)]
              .filter(Boolean)
              .join(" / ");
            text.append(name, meta);

            const controls = document.createElement("div");
            controls.className = "capture-controls";
            const downloadLink = makeIconButton("a", "download", `Download ${image.filename || "capture"}`);
            downloadLink.href = image.download_url;
            downloadLink.download = image.filename || "capture.jpg";
            const deleteButton = makeIconButton("button", "delete", `Delete ${image.filename || "capture"}`);
            deleteButton.classList.add("danger");
            deleteButton.addEventListener("click", () => {
              deleteCapture(image);
            });
            if (image.favorite_url) controls.appendChild(makeFavoriteButton(image));
            controls.append(downloadLink, deleteButton);
            captureInfo.append(text, controls);
            const family = getLookFamily(image);
            if (family && !isGalleryPage) captureInfo.appendChild(makeLookTray(family, image));
          }

          function indexLookFamilies(images) {
            lookFamilies.clear();
            for (const item of images) {
              if (item.filter_variants_url) {
                lookFamilies.set(item.relative_path, { source: item, copies: new Map() });
              }
            }
            for (const item of images) {
              const family = getLookFamily(item);
              if (family && item.photo_filter?.id) family.copies.set(item.photo_filter.id, item);
            }
          }

          function getLookFamily(image) {
            return lookFamilies.get(image.filter_source || image.relative_path);
          }

          function allLooksSaved(family) {
            return LOOK_MODES.every(([id]) => family.copies.has(id));
          }

          function makeLookSave(family, compact = false) {
            const source = family.source;
            const key = source.relative_path;
            const button = document.createElement("button");
            button.type = "button";
            button.className = "look-save";
            if (compact) button.setAttribute("aria-label", `Save looks for ${source.filename}`);
            const feedback = document.createElement("p");
            feedback.className = "look-feedback";
            feedback.setAttribute("role", "status");
            const state = filterExports.get(key);
            button.disabled = Boolean(state?.saving);
            button.textContent = state?.saving ? "Saving…" : compact ? "Save looks" : "Save 3 looks";
            feedback.textContent = state?.error || "";
            button.addEventListener("click", async () => {
              if (filterExports.get(key)?.saving) return;
              filterExports.set(key, { saving: true });
              button.disabled = true;
              button.textContent = "Saving…";
              feedback.textContent = "";
              try {
                const response = await fetch(source.filter_variants_url, {
                  method: "POST",
                  headers: { "X-Tiny-Film-Filter-Variants": "1" },
                });
                if (!response.ok) {
                  const result = await response.json();
                  throw new Error(result.error || "Could not save the looks.");
                }
                filterExports.delete(key);
                await refreshImages().catch(() => {
                  filterExports.set(key, { error: "Saved. Refresh to see the looks." });
                });
                if (!compact && (document.activeElement === button || document.activeElement === document.body)) {
                  captureInfo.querySelector('.look-choice[aria-pressed="true"]')?.focus({ preventScroll: true });
                }
              } catch (error) {
                filterExports.set(key, { error: error.message || "Could not save the looks." });
              } finally {
                if (button.isConnected) {
                  button.disabled = false;
                  button.textContent = compact ? "Save looks" : "Save 3 looks";
                  feedback.textContent = filterExports.get(key)?.error || "";
                }
              }
            });
            return { button, feedback };
          }

          function makeLookTray(family, selected) {
            const tray = document.createElement("div");
            tray.className = "look-tray";
            tray.setAttribute("role", "group");
            tray.setAttribute("aria-label", "Photo looks");
            const header = document.createElement("div");
            header.className = "look-tray-header";
            const heading = document.createElement("div");
            const title = document.createElement("span");
            title.className = "look-tray-title";
            title.textContent = "Looks";
            heading.appendChild(title);
            header.appendChild(heading);
            tray.appendChild(header);

            if (!allLooksSaved(family)) {
              const note = document.createElement("span");
              note.className = "look-tray-subtitle";
              note.textContent = "B&W · Normal · Cool";
              heading.appendChild(note);
              const { button, feedback } = makeLookSave(family);
              header.appendChild(button);
              tray.appendChild(feedback);
            }

            if (family.copies.size > 1) {
              const options = document.createElement("div");
              options.className = "look-options";
              for (const [id, short, label] of LOOK_MODES) {
                const item = family.copies.get(id);
                if (!item) continue;
                const original = item.relative_path === family.source.relative_path;
                const choice = document.createElement("button");
                choice.type = "button";
                choice.className = "look-choice";
                choice.setAttribute("aria-label", original ? `${label}, original` : label);
                choice.setAttribute("aria-pressed", String(item.relative_path === selected.relative_path));
                const thumb = document.createElement("span");
                thumb.className = "look-thumb";
                const photo = document.createElement("img");
                photo.src = item.thumbnail_url;
                photo.alt = "";
                photo.decoding = "async";
                thumb.appendChild(photo);
                if (original) {
                  const badge = document.createElement("span");
                  badge.className = "look-original";
                  badge.textContent = "Original";
                  thumb.appendChild(badge);
                }
                const caption = document.createElement("span");
                caption.className = "look-choice-label";
                caption.textContent = short;
                choice.append(thumb, caption);
                choice.addEventListener("click", () => {
                  const index = captureImages.findIndex((photo) => photo.relative_path === item.relative_path);
                  selectCapture(index);
                  captureInfo.querySelector('.look-choice[aria-pressed="true"]')?.focus({ preventScroll: true });
                });
                options.appendChild(choice);
              }
              tray.appendChild(options);
            }
            return tray;
          }

          function makeGalleryLookAction(family) {
            const action = document.createElement("div");
            action.className = "gallery-look-action";
            const { button, feedback } = makeLookSave(family, true);
            action.append(button, feedback);
            return action;
          }

          function renderMediaError(image) {
            const error = document.createElement("div");
            error.className = "media-error";
            const message = document.createElement("p");
            message.textContent = "This video could not be played in the browser.";
            const downloadLink = document.createElement("a");
            downloadLink.className = "button";
            downloadLink.href = image.download_url;
            downloadLink.download = image.filename || "capture.mp4";
            downloadLink.textContent = "Download video instead";
            error.append(message, downloadLink);
            latestFrame.replaceChildren(error);
          }

          function renderSelectedCapture(force = false) {
            renderReviewNavigation();
            if (isGalleryPage || previewRequested) return;
            if (!captureImages.length) {
              renderedCaptureKey = "";
              delete latestFrame.dataset.media;
              latestFrame.innerHTML = '<div class="empty">No captures yet.</div>';
              captureInfo.innerHTML = "";
              return;
            }

            const image = captureImages[selectedCaptureIndex];
            const viewUrl = image.view_url || image.download_url || "";
            const family = getLookFamily(image);
            const copies = family ? Array.from(family.copies.values(), (item) => item.relative_path).join("|") : "";
            const captureKey = `${image.relative_path || image.filename}:${image.modified_unix || ""}:${copies}`;
            if (!force && renderedCaptureKey === captureKey) return;

            renderedCaptureKey = captureKey;
            latestFrame.dataset.media = image.media_type;
            latestFrame.innerHTML = "";
            const previewSrc = `${viewUrl}?v=${encodeURIComponent(image.modified_unix || "")}`;
            let preview;
            if (image.media_type === "video") {
              preview = document.createElement("video");
              preview.controls = true;
              preview.playsInline = true;
              preview.setAttribute("playsinline", "");
              preview.preload = "auto";
              if (image.poster_url) {
                preview.poster = `${image.poster_url}?v=${encodeURIComponent(image.modified_unix || "")}`;
              }
              preview.src = `${previewSrc}#t=0.001`;
              preview.addEventListener("error", () => {
                // An old video can fail after the user has moved to a new shot.
                if (latestFrame.contains(preview)) renderMediaError(image);
              }, { once: true });
            } else {
              preview = document.createElement("img");
              preview.src = previewSrc;
              preview.alt = image.filename || "Capture";
              preview.decoding = "async";
              preview.draggable = false;
            }
            latestFrame.appendChild(preview);
            renderCaptureInfo(image);
          }

          function updateExportControls(message) {
            const selectLabel = exportMode ? "Cancel" : "Select photos";
            if (iphoneSelect.textContent !== selectLabel) iphoneSelect.textContent = selectLabel;
            iphoneSelect.setAttribute("aria-expanded", String(exportMode));
            iphoneBar.hidden = !exportMode;
            iphoneHelp.hidden = !exportMode;
            const countLabel = `${selectedExportPaths.size} selected`;
            if (iphoneCount.textContent !== countLabel) iphoneCount.textContent = countLabel;
            const ready = iphoneOpenShortcut.hasAttribute("href");
            iphonePrepare.hidden = ready;
            iphoneOpenShortcut.hidden = !ready;
            iphonePrepare.disabled = exportPreparing || selectedExportPaths.size === 0;
            iphonePrepare.textContent = exportPreparing ? "Preparing…" : "Send to iPhone";
            if (message !== undefined) iphoneStatus.textContent = message;
          }

          function invalidateExport() {
            exportRevision += 1;
            exportExpiresAt = 0;
            exportPreparing = false;
            iphoneOpenShortcut.removeAttribute("href");
          }

          function syncExportSelection() {
            if (!exportMode) return;
            for (const button of captureBrowser.querySelectorAll(".gallery-preview[data-export-path]")) {
              const selected = selectedExportPaths.has(button.dataset.exportPath);
              button.setAttribute("aria-pressed", String(selected));
              button.closest(".gallery-item").classList.toggle("export-selected", selected);
            }
            updateExportControls();
          }

          function toggleExportMode() {
            exportMode = !exportMode;
            selectedExportPaths.clear();
            invalidateExport();
            if (!exportMode) iphoneHelp.open = false;
            updateExportControls(exportMode ? `Choose up to ${MAX_EXPORT_PHOTOS} JPEGs.` : "");
            renderGallery();
          }

          function toggleExportPhoto(path) {
            if (!exportMode) return;
            const image = captureImages.find((entry) => entry.relative_path === path);
            if (!image?.iphone_exportable) return;
            if (selectedExportPaths.has(path)) selectedExportPaths.delete(path);
            else if (selectedExportPaths.size >= MAX_EXPORT_PHOTOS) {
              updateExportControls(`Select up to ${MAX_EXPORT_PHOTOS} photos per transfer.`);
              return;
            } else selectedExportPaths.add(path);
            invalidateExport();
            updateExportControls("");
            syncExportSelection();
          }

          function pruneExportSelection() {
            if (!exportMode) return;
            const available = new Set(captureImages.filter((image) => image.iphone_exportable).map((image) => image.relative_path));
            let removed = false;
            for (const path of selectedExportPaths) {
              if (!available.has(path)) {
                selectedExportPaths.delete(path);
                removed = true;
              }
            }
            if (removed) {
              invalidateExport();
              updateExportControls("Some selected photos are no longer available in this view.");
            }
          }

          async function prepareIphoneExport() {
            if (!exportMode || exportPreparing || !selectedExportPaths.size) return;
            const revision = ++exportRevision;
            const hadFocus = document.activeElement === iphonePrepare;
            const photos = [...selectedExportPaths];
            exportPreparing = true;
            updateExportControls("Preparing local transfer…");
            try {
              const response = await fetch("/api/iphone-export", {
                method: "POST",
                headers: { "Content-Type": "application/json", "X-Tiny-Film-Export": "1" },
                body: JSON.stringify({ photos }),
              });
              const data = await response.json();
              if (!response.ok) throw new Error(data.error || "Could not prepare the transfer.");
              if (!exportMode || revision !== exportRevision) return;
              const manifest = new URL(data.manifest_url);
              if (manifest.protocol !== "http:"
                  || !/^\\/api\\/iphone-export\\/[A-Za-z0-9_-]{32}\\/manifest\\.json$/.test(manifest.pathname)
                  || data.count !== photos.length || !Number.isFinite(data.expires_in) || data.expires_in <= 0) {
                throw new Error("Could not prepare the transfer. Try again.");
              }
              exportExpiresAt = Date.now() + data.expires_in * 1000;
              // Use a real second tap to launch the iOS app. Safari may block
              // a custom protocol navigation triggered after an async request.
              iphoneOpenShortcut.href = "shortcuts://run-shortcut?name=" + encodeURIComponent("Send Tiny Film Photos")
                + "&input=text&text=" + encodeURIComponent(manifest.href);
              updateExportControls("Ready. Tap Open Shortcut on your iPhone within 10 minutes.");
              if (hadFocus && (document.activeElement === iphonePrepare || document.activeElement === document.body)) {
                iphoneOpenShortcut.focus({ preventScroll: true });
              }
            } catch (error) {
              if (revision === exportRevision) updateExportControls(error.message || "Could not prepare the transfer.");
            } finally {
              if (revision === exportRevision) {
                exportPreparing = false;
                updateExportControls();
              }
            }
          }

          function expireIphoneExport() {
            if (!exportExpiresAt || Date.now() < exportExpiresAt) return false;
            invalidateExport();
            updateExportControls("Transfer expired. Tap Send to iPhone to prepare again.");
            return true;
          }

          if (isGalleryPage) {
            iphoneSelect.addEventListener("click", toggleExportMode);
            iphonePrepare.addEventListener("click", prepareIphoneExport);
            iphoneOpenShortcut.addEventListener("click", (event) => {
              if (expireIphoneExport()) {
                event.preventDefault();
                iphonePrepare.focus({ preventScroll: true });
                return;
              }
              updateExportControls("Check your photo album after the Shortcut finishes. Running it again may add duplicates.");
            });
            window.addEventListener("focus", expireIphoneExport);
          }

          function renderGallery() {
            const visibleCaptures = isGalleryPage ? captureImages : captureImages.slice(0, HOME_GALLERY_LIMIT);
            const galleryKey = `${isGalleryPage}:${exportMode}:${visibleCaptures
              .map((image) => `${image.relative_path}:${image.modified_unix}`)
              .join("|")}`;
            if (renderedGalleryKey === galleryKey) {
              // A review swipe only moves the selection, not the gallery items.
              if (!isGalleryPage) {
                captureBrowser.querySelectorAll(".gallery-item").forEach((item, index) => {
                  item.classList.toggle("selected", index === selectedCaptureIndex);
                });
              }
              syncExportSelection();
              return;
            }

            renderedGalleryKey = galleryKey;
            captureBrowser.innerHTML = "";
            galleryCount.textContent = totalCaptureCount
              ? isFavoritesPage
                ? `${totalCaptureCount} favorite${totalCaptureCount === 1 ? "" : "s"}`
                : !isGalleryPage && totalCaptureCount > visibleCaptures.length
                ? `Showing ${visibleCaptures.length} of ${totalCaptureCount} items`
                : `${totalCaptureCount} item${totalCaptureCount === 1 ? "" : "s"}`
              : "";
            if (!captureImages.length) {
              captureBrowser.innerHTML = isFavoritesPage
                ? '<div class="favorite-empty">' + iconSvg("heart") +
                  '<strong>No favorites yet</strong><p>Tap the heart on any photo to keep it here.</p>' +
                  '<a class="button" href="/gallery">Browse gallery</a></div>'
                : '<div class="empty">No captures yet.</div>';
              return;
            }

            const fragment = document.createDocumentFragment();
            visibleCaptures.forEach((image, index) => {
              const item = document.createElement("div");
              item.className = [
                "gallery-item",
                !isGalleryPage && index === selectedCaptureIndex ? "selected" : "",
              ].filter(Boolean).join(" ");

              const previewButton = document.createElement("button");
              previewButton.type = "button";
              previewButton.className = "gallery-preview";
              previewButton.setAttribute(
                "aria-label",
                `Preview ${image.filename || "capture"}`,
              );

              const thumb = document.createElement("span");
              thumb.className = "gallery-thumb";
              let thumbnailLoaded = image.media_type === "video"
                || isFavoritesPage
                || exportMode
                || index < INITIAL_THUMBNAIL_LIMIT
                || loadedThumbnailPaths.has(image.relative_path);
              const loadThumbnail = () => {
                if (thumbnailLoaded || image.media_type === "video") return;
                const thumbnail = document.createElement("img");
                thumbnail.src = image.thumbnail_url;
                thumbnail.alt = "";
                thumbnail.decoding = "async";
                thumb.replaceChildren(thumbnail);
                loadedThumbnailPaths.add(image.relative_path);
                thumbnailLoaded = true;
                previewButton.setAttribute("aria-label", `Preview ${image.filename || "capture"}`);
              };
              if (image.media_type === "video") {
                const videoTile = document.createElement("span");
                videoTile.className = "gallery-video";
                videoTile.innerHTML = iconSvg("video");
                const badge = document.createElement("span");
                badge.className = "media-badge";
                badge.innerHTML = `${iconSvg("play")} Video`;
                thumb.append(videoTile, badge);
              } else if (thumbnailLoaded) {
                const thumbnail = document.createElement("img");
                thumbnail.src = image.thumbnail_url;
                thumbnail.alt = "";
                thumbnail.loading = "lazy";
                thumbnail.decoding = "async";
                thumb.appendChild(thumbnail);
              } else {
                const loadPrompt = document.createElement("span");
                loadPrompt.className = "gallery-load";
                loadPrompt.innerHTML = `${iconSvg("load")}<span>Load image</span>`;
                thumb.appendChild(loadPrompt);
                previewButton.setAttribute(
                  "aria-label",
                  `Load ${image.filename || "capture"}`,
                );
              }

              if (exportMode) {
                if (image.iphone_exportable) {
                  previewButton.dataset.exportPath = image.relative_path;
                  previewButton.setAttribute("aria-label", `Select ${image.filename}`);
                  const mark = document.createElement("span");
                  mark.className = "export-check";
                  mark.setAttribute("aria-hidden", "true");
                  mark.innerHTML = '<svg viewBox="0 0 24 24"><path d="m5 12 4 4L19 6"></path></svg>';
                  thumb.appendChild(mark);
                } else {
                  previewButton.disabled = true;
                  previewButton.setAttribute("aria-label", `Not a JPEG photo: ${image.filename}`);
                  item.classList.add("export-unavailable");
                }
              }

              const caption = document.createElement("span");
              caption.className = "gallery-caption";
              caption.textContent = image.filename || image.relative_path || "Capture";
              previewButton.append(thumb, caption);
              previewButton.addEventListener("click", () => {
                if (exportMode) {
                  toggleExportPhoto(image.relative_path);
                  return;
                }
                if (!thumbnailLoaded && image.media_type !== "video") {
                  loadThumbnail();
                  return;
                }
                if (isGalleryPage) {
                  window.open(image.view_url, "_blank", "noopener");
                  return;
                }
                selectCapture(index);
                setPreviewMode(false);
                latestFrame.scrollIntoView({ block: "center" });
              });
              item.appendChild(previewButton);
              if (!exportMode && image.favorite_url) item.appendChild(makeFavoriteButton(image));
              const family = getLookFamily(image);
              if (!exportMode && isGalleryPage && !isFavoritesPage && image.filter_variants_url && family && !allLooksSaved(family)) {
                item.appendChild(makeGalleryLookAction(family));
              }
              fragment.appendChild(item);
            });
            captureBrowser.appendChild(fragment);
            syncExportSelection();
          }

          function renderImages(images, options = {}) {
            const previousSelection = captureImages[selectedCaptureIndex];
            const previousPath = previousSelection && previousSelection.relative_path;
            captureImages = images;
            pruneExportSelection();
            indexLookFamilies(images);
            totalCaptureCount = Number.isFinite(options.totalImages) ? options.totalImages : images.length;
            if (Number.isFinite(options.selectedIndex)) {
              selectedCaptureIndex = clampCaptureIndex(options.selectedIndex, captureImages);
            } else if (options.selectLatest) {
              selectedCaptureIndex = 0;
            } else {
              const preservedIndex = previousPath
                ? captureImages.findIndex((image) => image.relative_path === previousPath)
                : selectedCaptureIndex;
              selectedCaptureIndex = preservedIndex >= 0
                ? clampCaptureIndex(preservedIndex, captureImages)
                : 0;
            }

            statusElement.textContent = `${totalCaptureCount} capture${totalCaptureCount === 1 ? "" : "s"}`;
            renderSelectedCapture();
            renderGallery();
            syncFavoriteButtons();
          }

          function renderDetails(details) {
            const rows = [
              ["App URL", details.app_url],
              ["Storage", details.storage_status],
            ];
            deviceDetails.innerHTML = "";
            rows.forEach(([label, value]) => {
              deviceDetails.appendChild(makeDetailRow(label, value));
            });
          }

          function renderBattery(details) {
            renderBatterySummary(details);
            batteryDetails.innerHTML = "";
            if (details.ok) {
              const primaryMetrics = [
                ["Charge", formatPercent(details.percent_remaining), details.stale],
                ["State", titleCase(details.state), details.stale],
              ];
              const secondaryMetrics = [
                ["Voltage", formatFixed(details.load_voltage_v, 3, "V"), false],
                ["Current", formatFixed(details.current_a, 3, "A"), false],
                ["Power", formatFixed(details.power_w, 3, "W"), false],
              ];
              batteryDetails.appendChild(makeMetricGrid(primaryMetrics, "primary"));
              batteryDetails.appendChild(makeMetricGrid(secondaryMetrics, "secondary"));
              batteryDetails.appendChild(makeDetailRow("Updated", formatDate(details.timestamp_unix), details.stale));
              return;
            }

            [
              ["Status", "Unavailable", true],
              ["Error", details.error, true],
              ["Updated", formatDate(details.timestamp_unix), details.stale],
            ].forEach(([label, value, warning]) => {
              batteryDetails.appendChild(makeDetailRow(label, value, warning));
            });
          }

          function makeMetricGrid(metrics, className) {
            const metricGrid = document.createElement("div");
            metricGrid.className = `metric-grid ${className}`;
            metrics.forEach(([label, value, warning]) => {
              metricGrid.appendChild(makeMetric(label, value, warning));
            });
            return metricGrid;
          }

          function makeMetric(label, value, warning = false) {
            const metric = document.createElement("div");
            metric.className = "metric";
            const labelElement = document.createElement("div");
            labelElement.className = "label";
            labelElement.textContent = label;
            const valueElement = document.createElement("div");
            valueElement.className = warning ? "value warning" : "value";
            valueElement.textContent = value === null || value === undefined || value === "" ? "Unknown" : value;
            metric.append(labelElement, valueElement);
            return metric;
          }

          function makeDetailRow(label, value, warning = false) {
            const row = document.createElement("div");
            row.className = "detail";
            const labelElement = document.createElement("div");
            labelElement.className = "label";
            labelElement.textContent = label;
            const valueElement = document.createElement("div");
            valueElement.className = warning ? "value warning" : "value";
            valueElement.textContent = value === null || value === undefined || value === "" ? "Unknown" : value;
            row.append(labelElement, valueElement);
            return row;
          }

          function renderBatterySummary(details) {
            const percent = details.ok ? formatPercent(details.percent_remaining) : "";
            const label = percent ? `Battery ${percent}` : "Battery unavailable";
            batterySummaryPercent.textContent = percent || "--%";
            batterySummary.className = details.ok && !details.stale ? "battery-summary" : "battery-summary warning";
            batterySummary.setAttribute("aria-label", label);
            batterySummary.title = label;
          }

          function renderFilter(details) {
            const activeFilter = details.active_filter || {};
            const label = activeFilter.label || "Normal";
            const activeFilterId = activeFilter.id || "normal";
            const warning = Boolean(details.using_fallback || details.stale || !details.ok);
            const summary = warning
              ? details.error || "Filter switch unavailable; using Normal"
              : `Current mode: ${label}`;
            const modeLabel = warning ? `Current photo mode: ${label}. ${summary}` : `Current photo mode: ${label}`;
            shutterMode.dataset.filter = ["cool", "wes_anderson", "wes_rose"].includes(activeFilterId)
              ? "cool"
              : activeFilterId === "black_and_white" ? "black_and_white" : "normal";
            shutterMode.toggleAttribute("data-fallback", warning);
            if (!captureButton.disabled) captureButton.title = `Take Photo · ${modeLabel}`;
            if (shutterModeDescription.textContent !== modeLabel) shutterModeDescription.textContent = modeLabel;
          }

          async function refreshImages(options = {}) {
            const requestId = ++imageRequestId;
            const imagesUrl = isFavoritesPage ? "/api/images?favorites=1"
              : isGalleryPage ? "/api/images" : `/api/images?limit=${HOME_GALLERY_LIMIT}`;
            const response = await fetch(imagesUrl, { cache: "no-store" });
            if (!response.ok) throw new Error("Image request failed");
            const data = await response.json();
            if (requestId !== imageRequestId) return;
            const images = [...(data.images || []), ...(data.related_looks || [])];
            renderImages(images, { ...options, totalImages: data.total });
          }

          async function deleteCapture(image) {
            if (!image || !image.delete_url) return;
            const name = image.relative_path || image.filename || "this capture";
            if (!window.confirm(`Delete ${name}?`)) return;

            const deleteIndex = selectedCaptureIndex;
            statusElement.textContent = `Deleting ${name}...`;
            try {
              const response = await fetch(image.delete_url, {
                method: "DELETE",
                cache: "no-store",
              });
              const data = await response.json().catch(() => ({}));
              if (!response.ok) {
                throw new Error(data.error || "Delete failed");
              }
              const nextIndex = Math.min(deleteIndex, Math.max(0, captureImages.length - 2));
              await refreshImages({ selectedIndex: nextIndex });
              await refreshDetails();
              statusElement.textContent = `Deleted ${name}`;
            } catch (error) {
              statusElement.textContent = error instanceof Error ? error.message : "Delete failed";
            }
          }

          async function refreshDetails() {
            const response = await fetch("/api/device-details", { cache: "no-store" });
            if (!response.ok) throw new Error("Device request failed");
            renderDetails(await response.json());
          }

          async function refreshBattery() {
            const response = await fetch("/api/battery", { cache: "no-store" });
            if (!response.ok) throw new Error("Battery request failed");
            renderBattery(await response.json());
          }

          async function refreshFilter() {
            const response = await fetch("/api/filter", { cache: "no-store" });
            if (!response.ok) throw new Error("Filter request failed");
            renderFilter(await response.json());
          }

          const livePreviewButton = document.getElementById("live-preview-button");
          const livePreviewPanel = document.getElementById("live-preview-panel");
          const livePreviewStatus = document.getElementById("live-preview-status");
          const livePreviewImage = document.getElementById("live-preview-image");
          let previewRequested = false;
          let liveController = null;
          let liveFrameUrl = null;

          function setLiveStatus(message) {
            if (livePreviewStatus.textContent !== message) {
              livePreviewStatus.textContent = message;
            }
          }

          function clearLiveFrame() {
            livePreviewImage.hidden = true;
            livePreviewImage.removeAttribute("src");
            if (liveFrameUrl) URL.revokeObjectURL(liveFrameUrl);
            liveFrameUrl = null;
          }

          function stopPreviewPolling() {
            if (liveController) liveController.abort();
            liveController = null;
            clearLiveFrame();
          }

          function setPreviewMode(active, error = "") {
            previewRequested = active;
            reviewSwipe = null;
            renderReviewNavigation();
            latestFrame.hidden = active;
            captureInfo.hidden = active;
            livePreviewPanel.hidden = !active && !error;
            const label = active ? "Stop Preview" : "Live Preview";
            livePreviewButton.setAttribute("aria-expanded", String(!livePreviewPanel.hidden));
            livePreviewButton.toggleAttribute("data-active", active);
            livePreviewButton.setAttribute("aria-label", label);
            livePreviewButton.title = label;
            if (active) {
              latestFrame.querySelector("video")?.pause();
              startPreviewPolling();
            } else {
              stopPreviewPolling();
              setLiveStatus(error);
              renderSelectedCapture();
            }
          }

          async function readPreviewStream(body, show) {
            const reader = body.getReader();
            let header = "", frame = null, offset = 0, received = false;
            // Some browsers buffer multipart fetches until the connection closes.
            const timeout = setTimeout(() => reader.cancel().catch(() => {}), 3000);
            try {
              while (true) {
                const { done, value } = await reader.read();
                if (done) return received;
                // A read may split a header or contain several complete JPEGs.
                let i = 0;
                while (i < value.length) {
                  if (!frame) {
                    header += String.fromCharCode(value[i++]);
                    if (header.length > 256) throw new Error("Invalid preview header");
                    if (!header.endsWith("\\r\\n\\r\\n")) continue;
                    const size = Number(header.match(/Content-Length: ([0-9]+)/i)?.[1]);
                    if (!size || size > 512 * 1024) throw new Error("Invalid preview size");
                    frame = new Uint8Array(size);
                    header = "";
                    offset = 0;
                  }
                  const count = Math.min(frame.length - offset, value.length - i);
                  frame.set(value.subarray(i, i + count), offset);
                  i += count;
                  offset += count;
                  if (offset === frame.length) {
                    if (!received) clearTimeout(timeout);
                    received = true;
                    show(new Blob([frame], { type: "image/jpeg" }));
                    frame = null;
                  }
                }
              }
            } finally {
              clearTimeout(timeout);
              await reader.cancel().catch(() => {});
            }
          }

          async function startPreviewPolling() {
            if (!previewRequested || document.hidden || liveController) return;
            const controller = new AbortController();
            liveController = controller;
            setLiveStatus("Starting live preview...");
            let streaming = typeof ReadableStream !== "undefined" && "body" in Response.prototype;
            let pending = null;
            function show(frame) {
              if (liveController !== controller) return;
              if (!pending) requestAnimationFrame(() => {
                if (liveController !== controller || !pending) return;
                const previousUrl = liveFrameUrl;
                liveFrameUrl = URL.createObjectURL(pending);
                pending = null;
                livePreviewImage.src = liveFrameUrl;
                livePreviewImage.hidden = false;
                setLiveStatus("Live · framing only (no photo filter)");
                if (previousUrl) URL.revokeObjectURL(previousUrl);
              });
              pending = frame;
            }
            while (liveController === controller) {
              try {
                const response = await fetch(streaming ? "/api/preview-stream" : "/api/preview-frame", {
                  method: "POST",
                  headers: { "X-Tiny-Film-Preview": "1" },
                  cache: "no-store",
                  signal: controller.signal,
                });
                if (response.status === 409) {
                  if (liveController !== controller) return;
                  pending = null;
                  clearLiveFrame();
                  setLiveStatus("Waiting for the camera. Preview resumes when it is free.");
                  await new Promise((resolve) => setTimeout(resolve, 500));
                } else if (streaming && response.status === 404) {
                  streaming = false;
                } else if (!response.ok) {
                  const data = await response.json().catch(() => ({}));
                  throw new Error(data.error || "Live preview is unavailable.");
                } else if (streaming) {
                  streaming = await readPreviewStream(response.body, show);
                } else {
                  show(await response.blob());
                }
              } catch (error) {
                if (liveController !== controller) return;
                if (streaming) {
                  streaming = false;
                  continue;
                }
                setPreviewMode(false, error instanceof Error ? error.message : "Live preview is unavailable.");
                return;
              }
            }
          }

          async function takePhoto() {
            if (captureButton.disabled) return;
            const wasRecordDisabled = recordButton.disabled;
            captureButton.disabled = true;
            recordButton.disabled = true;
            captureButton.setAttribute("aria-label", "Taking photo...");
            captureButton.title = "Taking photo...";
            statusElement.textContent = "Taking photo...";
            try {
              const response = await fetch("/api/capture", {
                method: "POST",
                cache: "no-store",
              });
              const data = await response.json().catch(() => ({}));
              if (!response.ok) {
                throw new Error(data.error || "Capture failed");
              }
              const image = data.image;
              if (image && image.relative_path) {
                // The response identifies this exact shot, even if another
                // device captured something newer before the gallery reloads.
                ++imageRequestId;
                const otherImages = captureImages.filter((item) => item.relative_path !== image.relative_path);
                renderImages([image, ...otherImages].slice(0, HOME_GALLERY_LIMIT), {
                  selectLatest: true,
                  totalImages: totalCaptureCount + Number(otherImages.length === captureImages.length),
                });
              }
              setPreviewMode(false);
              refreshImages().catch(() => {});
              refreshDetails().catch(() => {});
              statusElement.textContent = `Saved ${image?.relative_path || "photo"}`;
            } catch (error) {
              statusElement.textContent = error instanceof Error ? error.message : "Capture failed";
            } finally {
              captureButton.disabled = false;
              recordButton.disabled = wasRecordDisabled;
              captureButton.setAttribute("aria-label", "Take Photo");
              captureButton.title = `Take Photo · ${shutterModeDescription.textContent}`;
            }
          }

          let recordingAudioContext = null;

          function prepareRecordingSound() {
            // Unlock audio during the Record tap, before the network request.
            try {
              const AudioContext = window.AudioContext || window.webkitAudioContext;
              if (!AudioContext) return;
              if (!recordingAudioContext || recordingAudioContext.state === "closed") {
                recordingAudioContext = new AudioContext();
              }
              recordingAudioContext.resume().catch(() => {});
            } catch (_) {
              // Sound is optional; recording still works without browser audio.
            }
          }

          function playRecordingSavedSound() {
            try {
              const context = recordingAudioContext;
              if (!context || context.state !== "running") return;
              const start = context.currentTime;
              [880, 660].forEach((frequency, index) => {
                const oscillator = context.createOscillator();
                const gain = context.createGain();
                const time = start + index * 0.18;
                oscillator.frequency.value = frequency;
                gain.gain.setValueAtTime(0, time);
                gain.gain.linearRampToValueAtTime(0.18, time + 0.01);
                gain.gain.linearRampToValueAtTime(0, time + 0.13);
                oscillator.connect(gain);
                gain.connect(context.destination);
                oscillator.onended = () => {
                  oscillator.disconnect();
                  gain.disconnect();
                };
                oscillator.start(time);
                oscillator.stop(time + 0.14);
              });
            } catch (_) {
              // Audio failure must not turn a saved recording into an error.
            }
          }

          async function recordVideo() {
            if (recordButton.disabled) return;
            prepareRecordingSound();
            const wasCaptureDisabled = captureButton.disabled;
            recordButton.disabled = true;
            captureButton.disabled = true;
            recordButton.setAttribute("aria-label", "Recording...");
            recordButton.title = "Recording...";
            statusElement.textContent = "Recording video...";
            try {
              const response = await fetch("/api/record", {
                method: "POST",
                cache: "no-store",
              });
              const data = await response.json().catch(() => ({}));
              if (!response.ok) {
                throw new Error(data.error || "Recording failed");
              }
              const savedPath = data.image && data.image.relative_path ? data.image.relative_path : "video";
              statusElement.textContent = `Saved ${savedPath} — ready to record again`;
              recordButton.disabled = false;
              captureButton.disabled = wasCaptureDisabled;
              playRecordingSavedSound();
              refreshImages().catch(() => {});
              refreshDetails().catch(() => {});
            } catch (error) {
              statusElement.textContent = error instanceof Error ? error.message : "Recording failed";
            } finally {
              recordButton.disabled = false;
              captureButton.disabled = wasCaptureDisabled;
              recordButton.setAttribute("aria-label", "Record 10s");
              recordButton.title = "Record 10s";
            }
          }

          refreshImages().catch(() => {
            statusElement.textContent = "Could not load captures.";
          });
          setInterval(() => refreshImages().catch(() => {}), 5000);
          if (!isGalleryPage) {
            bindReviewNavigation();
            livePreviewButton.addEventListener("click", () => setPreviewMode(!previewRequested));
            document.addEventListener("visibilitychange", () => {
              if (document.hidden) stopPreviewPolling();
              else startPreviewPolling();
            });
            window.addEventListener("pagehide", stopPreviewPolling);
            window.addEventListener("pageshow", startPreviewPolling);
            setPreviewMode(true);
            captureButton.addEventListener("click", () => {
              takePhoto();
            });
            recordButton.addEventListener("click", () => {
              recordVideo();
            });
            refreshDetails().catch(() => {});
            refreshBattery().catch(() => {
              renderBattery({ ok: false, error: "Could not load battery details.", stale: true });
            });
            refreshFilter().catch(() => {
              renderFilter({ ok: false, error: "Could not load filter switch.", stale: true, using_fallback: true });
            });
            setInterval(() => refreshDetails().catch(() => {}), 5000);
            setInterval(() => refreshBattery().catch(() => {}), 5000);
            setInterval(() => refreshFilter().catch(() => {}), 1000);
          }
        </script>
      </body>
    </html>
    """
    return (
        page.replace("__PAGE_NAME__", page_name)
        .replace("__HOME_GALLERY_LIMIT__", str(HOME_GALLERY_LIMIT))
        .replace("__MAX_EXPORT_PHOTOS__", str(MAX_EXPORT_PHOTOS))
        .encode("utf-8")
    )


def attachment_header(filename: str) -> str:
    safe_filename = filename.replace("\\", "_").replace('"', "_")
    return f'attachment; filename="{safe_filename}"'


def parse_byte_range_header(
    value: str | None, file_size: int
) -> tuple[int, int] | None:
    """Parse one HTTP byte range and return its inclusive bounds."""
    if value is None:
        return None
    if file_size <= 0 or not value.startswith("bytes="):
        raise ValueError("Invalid byte range")

    requested_range = value[len("bytes=") :].strip()
    if not requested_range or "," in requested_range:
        raise ValueError("Only one byte range is supported")

    start_text, separator, end_text = requested_range.partition("-")
    if not separator or (not start_text and not end_text):
        raise ValueError("Invalid byte range")

    if start_text:
        start = int(start_text)
        end = int(end_text) if end_text else file_size - 1
        if start < 0 or start >= file_size or end < start:
            raise ValueError("Byte range is outside the file")
        return start, min(end, file_size - 1)

    suffix_length = int(end_text)
    if suffix_length <= 0:
        raise ValueError("Invalid suffix byte range")
    return max(0, file_size - suffix_length), file_size - 1


def build_handler(project_root: Path, port: int, live_preview: LivePreview | None = None):
    live_preview = live_preview or LivePreview(project_root)
    filter_export_lock = Lock()
    iphone_exports = ExportStore(captures_root(project_root))

    class TinyFilmHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _send_bytes(
            self,
            body: bytes,
            content_type: str,
            status: HTTPStatus = HTTPStatus.OK,
            extra_headers: dict[str, str] | None = None,
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            for key, value in (extra_headers or {}).items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)

        def _send_json(
            self,
            payload: dict[str, object],
            status: HTTPStatus = HTTPStatus.OK,
        ) -> None:
            self._send_bytes(
                json.dumps(payload).encode("utf-8"),
                "application/json; charset=utf-8",
                status=status,
            )

        def _serve_capture(
            self,
            image_path: Path,
            as_attachment: bool = True,
            include_body: bool = True,
        ) -> None:
            stat = image_path.stat()
            content_type = (
                mimetypes.guess_type(image_path.name)[0] or "application/octet-stream"
            )
            try:
                byte_range = parse_byte_range_header(
                    self.headers.get("Range"), stat.st_size
                )
            except (TypeError, ValueError):
                self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Range", f"bytes */{stat.st_size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return

            start, end = byte_range or (0, stat.st_size - 1)
            content_length = end - start + 1
            status = HTTPStatus.PARTIAL_CONTENT if byte_range else HTTPStatus.OK
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(content_length))
            self.send_header("Last-Modified", formatdate(stat.st_mtime, usegmt=True))
            if byte_range:
                self.send_header(
                    "Content-Range", f"bytes {start}-{end}/{stat.st_size}"
                )
            if as_attachment:
                self.send_header(
                    "Content-Disposition", attachment_header(image_path.name)
                )
            self.end_headers()
            if not include_body:
                return

            remaining = content_length
            try:
                with image_path.open("rb") as capture_file:
                    capture_file.seek(start)
                    while remaining > 0:
                        chunk = capture_file.read(min(64 * 1024, remaining))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        remaining -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                return

        def _serve_latest_image(self, include_body: bool = True) -> None:
            image_path = get_latest_capture_path(project_root)
            if image_path is None:
                self.send_error(HTTPStatus.NOT_FOUND, "No captures available yet")
                return

            stat = image_path.stat()
            content_type = (
                mimetypes.guess_type(image_path.name)[0] or "application/octet-stream"
            )
            etag = f'"{image_path.name}-{stat.st_mtime_ns}-{stat.st_size}"'
            if self.headers.get("If-None-Match") == etag:
                self.send_response(HTTPStatus.NOT_MODIFIED)
                self.send_header("ETag", etag)
                self.end_headers()
                return

            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", content_type)
            self.send_header(
                "Cache-Control", "no-store, no-cache, must-revalidate, max-age=0"
            )
            self.send_header("Content-Length", str(stat.st_size))
            self.send_header("ETag", etag)
            self.send_header("Last-Modified", formatdate(stat.st_mtime, usegmt=True))
            self.end_headers()
            if include_body:
                try:
                    self.wfile.write(image_path.read_bytes())
                except (BrokenPipeError, ConnectionResetError):
                    return

        def _iphone_origin(self) -> str:
            address, bound_port = self.connection.getsockname()[:2]
            return local_export_origin(address, bound_port)

        def _create_iphone_export(self) -> None:
            if self.headers.get("X-Tiny-Film-Export") != "1":
                self.close_connection = True
                self._send_json({"error": "Prepare the transfer from the camera gallery."}, HTTPStatus.FORBIDDEN)
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = 0
            if not 0 < length <= MAX_EXPORT_REQUEST_BYTES or self.headers.get("Transfer-Encoding"):
                self.close_connection = True
                self._send_json({"error": "Invalid photo selection."},
                                HTTPStatus.REQUEST_ENTITY_TOO_LARGE if length > MAX_EXPORT_REQUEST_BYTES else HTTPStatus.BAD_REQUEST)
                return
            try:
                payload = json.loads(self.rfile.read(length))
                if not isinstance(payload, dict):
                    raise InvalidExport("Select photos from the camera gallery.")
                origin = self._iphone_origin()
                token = iphone_exports.create(payload.get("photos"))
            except (json.JSONDecodeError, UnicodeDecodeError):
                self._send_json({"error": "Invalid photo selection."}, HTTPStatus.BAD_REQUEST)
            except InvalidExport as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            except ExportLimitReached as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.TOO_MANY_REQUESTS)
            else:
                self._send_json({
                    "manifest_url": f"{origin}{EXPORT_PREFIX}/{token}/manifest.json",
                    "count": len(payload["photos"]),
                    "expires_in": EXPORT_TTL_SECONDS,
                }, HTTPStatus.CREATED)

        def _serve_iphone_export(self, request_path: str, include_body: bool = True) -> None:
            match = EXPORT_ROUTE.fullmatch(request_path)
            if match is None:
                self.send_error(HTTPStatus.NOT_FOUND, "Transfer not found")
                return
            token, item = match.groups()
            manifest = iphone_exports.get(token)
            if manifest is None:
                self.send_error(HTTPStatus.NOT_FOUND, "Transfer expired. Prepare a new transfer.")
                return
            try:
                if item == "manifest.json":
                    origin = self._iphone_origin()
                    # Fail rather than silently omit a deleted or replaced selected photo.
                    for photo in manifest.photos:
                        iphone_exports.photo_path(photo)
                    body = json.dumps({
                        "photos": [f"{origin}{EXPORT_PREFIX}/{token}/{index}.jpg"
                                   for index in range(len(manifest.photos))]
                    }).encode("utf-8")
                    if include_body:
                        self._send_bytes(body, "application/json; charset=utf-8")
                    else:
                        self.send_response(HTTPStatus.OK)
                        self.send_header("Content-Type", "application/json; charset=utf-8")
                        self.send_header("Cache-Control", "no-store")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                    return
                index = int(item.removesuffix(".jpg"))
                if index >= len(manifest.photos):
                    self.send_error(HTTPStatus.NOT_FOUND, "Photo not found in transfer")
                    return
                path = iphone_exports.photo_path(manifest.photos[index])
                self._serve_capture(path, as_attachment=False, include_body=include_body)
            except (InvalidExport, OSError):
                self.send_error(HTTPStatus.CONFLICT, "A selected photo is unavailable. Prepare a new transfer.")

        def do_GET(self) -> None:
            parsed_request = urlsplit(self.path)
            request_path = parsed_request.path
            if request_path == "/":
                self._send_bytes(render_page(), "text/html; charset=utf-8")
                return

            if request_path in ("/gallery", "/favorites"):
                self._send_bytes(
                    render_page("gallery"), "text/html; charset=utf-8"
                )
                return

            if request_path.startswith(EXPORT_PREFIX + "/"):
                self._serve_iphone_export(request_path)
                return

            if request_path == "/api/images":
                image_paths = iter_capture_images(project_root)
                favorites_only = parse_qs(parsed_request.query).get("favorites") == ["1"]
                if favorites_only:
                    image_paths = [
                        path for path in image_paths
                        if media_type_for(path) == "image" and is_favorite(path)
                    ]
                limit = parse_capture_list_limit(parsed_request.query)
                visible_paths = image_paths if limit is None else image_paths[:limit]
                images = [build_capture_image(project_root, path) for path in visible_paths]
                self._send_json(
                    {
                        "images": images,
                        "related_looks": related_looks(project_root, images) if limit is not None and not favorites_only else [],
                        "total": len(image_paths),
                    }
                )
                return

            if request_path == "/api/device-details":
                self._send_json(build_device_details(project_root, port))
                return

            if request_path == "/api/battery":
                self._send_json(battery_status_from_cache(project_root))
                return

            if request_path == "/api/filter":
                self._send_json(photo_filter_status_from_cache(project_root))
                return

            if request_path == "/latest-image":
                self._serve_latest_image(include_body=True)
                return

            if request_path.startswith("/thumbnail/"):
                path = get_capture_image_by_relative_path(project_root, request_path[len("/thumbnail/"):])
                if path is None or media_type_for(path) != "image":
                    self.send_error(HTTPStatus.NOT_FOUND, "Photo not found")
                    return
                try:
                    body = thumbnail(path)
                except (OSError, ValueError):
                    self.send_error(HTTPStatus.NOT_FOUND, "Thumbnail unavailable")
                else:
                    self._send_bytes(body, "image/jpeg")
                return

            if request_path.startswith("/image/captures/"):
                relative_path = request_path[len("/image/captures/") :]
                image_path = get_capture_media_by_relative_path(
                    project_root, relative_path
                )
                if image_path is None:
                    self.send_error(HTTPStatus.NOT_FOUND, "Capture not found")
                    return
                self._serve_capture(image_path, as_attachment=False)
                return

            if request_path.startswith("/download/captures/"):
                relative_path = request_path[len("/download/captures/") :]
                image_path = get_capture_image_by_relative_path(
                    project_root, relative_path
                )
                if image_path is None:
                    self.send_error(HTTPStatus.NOT_FOUND, "Capture not found")
                    return
                self._serve_capture(image_path)
                return

            self.send_error(HTTPStatus.NOT_FOUND, "Not Found")

        def do_HEAD(self) -> None:
            request_path = self.path.split("?", 1)[0]
            if request_path.startswith(EXPORT_PREFIX + "/"):
                self._serve_iphone_export(request_path, include_body=False)
                return
            if request_path == "/latest-image":
                self._serve_latest_image(include_body=False)
                return
            if request_path.startswith("/image/captures/"):
                relative_path = request_path[len("/image/captures/") :]
                image_path = get_capture_media_by_relative_path(
                    project_root, relative_path
                )
                if image_path is None:
                    self.send_error(HTTPStatus.NOT_FOUND, "Capture not found")
                    return
                self._serve_capture(
                    image_path, as_attachment=False, include_body=False
                )
                return
            if request_path.startswith("/download/captures/"):
                relative_path = request_path[len("/download/captures/") :]
                image_path = get_capture_image_by_relative_path(
                    project_root, relative_path
                )
                if image_path is None:
                    self.send_error(HTTPStatus.NOT_FOUND, "Capture not found")
                    return
                self._serve_capture(image_path, include_body=False)
                return
            self.send_error(HTTPStatus.NOT_FOUND, "Not Found")

        def _stream_preview(self, first: bytes) -> None:
            self.close_connection = True
            try:
                # A slow phone must not collect seconds of stale frames.
                self.connection.settimeout(2)
                self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 64 * 1024)
                self.send_response(HTTPStatus.OK)
                self.send_header("Connection", "close")
                self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Cross-Origin-Resource-Policy", "same-origin")
                self.end_headers()
                frame = first
                while True:
                    header = (
                        "--frame\r\nContent-Type: image/jpeg\r\n"
                        f"Content-Length: {len(frame)}\r\n\r\n"
                    ).encode("ascii")
                    self.wfile.write(header + frame + b"\r\n")
                    try:
                        frame = live_preview.frame()
                    except CameraCaptureError:
                        self.wfile.write(b"--frame--\r\n")
                        return
            except OSError:
                return

        def do_POST(self) -> None:
            request_path = self.path.split("?", 1)[0]
            if request_path == EXPORT_PREFIX:
                self._create_iphone_export()
                return
            if request_path in ("/api/preview-frame", "/api/preview-stream"):
                # A same-origin script can set this header; an embedded image
                # or cross-site form cannot. This service has no CORS support.
                if self.headers.get("X-Tiny-Film-Preview") != "1":
                    self._send_json(
                        {"error": "Open Live Preview from the camera page."},
                        HTTPStatus.FORBIDDEN,
                    )
                    return
                try:
                    frame = live_preview.frame()
                except CameraBusyError as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.CONFLICT)
                except CameraCaptureError as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.SERVICE_UNAVAILABLE)
                else:
                    if request_path == "/api/preview-stream":
                        self._stream_preview(frame)
                        return
                    self._send_bytes(
                        frame, "image/jpeg",
                        extra_headers={"Cross-Origin-Resource-Policy": "same-origin"},
                    )
                return
            if request_path.startswith("/api/favorites/"):
                if self.headers.get("X-Tiny-Film-Favorite") != "1":
                    self._send_json({"error": "Update Favorites from the camera page."}, HTTPStatus.FORBIDDEN)
                    return
                requested = parse_qs(urlsplit(self.path).query).get("favorite")
                if requested not in (["0"], ["1"]):
                    self._send_json({"error": "Choose whether to favorite this photo."}, HTTPStatus.BAD_REQUEST)
                    return
                relative_path = request_path[len("/api/favorites/"):]
                decoded = unquote(relative_path)
                if "\0" in decoded or any(part in ("", ".", "..") for part in decoded.split("/")):
                    self._send_json({"error": "Photo not found."}, HTTPStatus.NOT_FOUND)
                    return
                try:
                    with filter_export_lock:
                        photo = get_capture_image_by_relative_path(project_root, relative_path)
                        if photo is None or media_type_for(photo) != "image":
                            self._send_json({"error": "Photo not found."}, HTTPStatus.NOT_FOUND)
                            return
                        favorite = set_favorite(photo, requested == ["1"])
                except OSError:
                    self._send_json({"error": "Could not update Favorites. Check available storage."},
                                    HTTPStatus.INTERNAL_SERVER_ERROR)
                else:
                    self._send_json({"favorite": favorite})
                return
            if request_path.startswith("/api/filter-variants/"):
                if self.headers.get("X-Tiny-Film-Filter-Variants") != "1":
                    self._send_json(
                        {"error": "Save looks from the camera page."},
                        status=HTTPStatus.FORBIDDEN,
                    )
                    return
                relative_path = request_path[len("/api/filter-variants/") :]
                if not filter_export_lock.acquire(blocking=False):
                    self._send_json(
                        {"error": "Another photo is being updated. Try again shortly."},
                        status=HTTPStatus.CONFLICT,
                    )
                    return
                try:
                    image_path = get_capture_image_by_relative_path(project_root, relative_path)
                    if image_path is None or media_type_for(image_path) != "image":
                        self._send_json({"error": "Photo not found."}, status=HTTPStatus.NOT_FOUND)
                        return
                    paths = save_filter_variants(image_path, capture_settings_from_env(project_root).quality)
                    images = [build_capture_image(project_root, path) for path in paths]
                except (FilterVariantsUnavailable, FileExistsError) as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.CONFLICT)
                except (OSError, ValueError):
                    self._send_json(
                        {"error": "Could not save the looks. Check the photo and available storage."},
                        status=HTTPStatus.INTERNAL_SERVER_ERROR,
                    )
                else:
                    self._send_json({"images": images})
                finally:
                    filter_export_lock.release()
                return
            if request_path == "/api/capture":
                try:
                    image = capture_from_web(project_root, live_preview)
                except CameraUnavailableError as exc:
                    self._send_json(
                        {"ok": False, "error": f"Capture failed: {exc}"},
                        status=HTTPStatus.SERVICE_UNAVAILABLE,
                    )
                    return
                except CameraCaptureError as exc:
                    self._send_json(
                        {"ok": False, "error": f"Capture failed: {exc}"},
                        status=HTTPStatus.INTERNAL_SERVER_ERROR,
                    )
                    return
                except Exception as exc:
                    self._send_json(
                        {"ok": False, "error": f"Capture failed: {exc}"},
                        status=HTTPStatus.INTERNAL_SERVER_ERROR,
                    )
                    return
                self._send_json({"ok": True, "image": image})
                return
            if request_path == "/api/record":
                try:
                    media = record_from_web(project_root)
                except CameraUnavailableError as exc:
                    self._send_json(
                        {"ok": False, "error": f"Recording failed: {exc}"},
                        status=HTTPStatus.SERVICE_UNAVAILABLE,
                    )
                    return
                except CameraCaptureError as exc:
                    self._send_json(
                        {"ok": False, "error": f"Recording failed: {exc}"},
                        status=HTTPStatus.INTERNAL_SERVER_ERROR,
                    )
                    return
                except Exception as exc:
                    self._send_json(
                        {"ok": False, "error": f"Recording failed: {exc}"},
                        status=HTTPStatus.INTERNAL_SERVER_ERROR,
                    )
                    return
                self._send_json({"ok": True, "image": media})
                return
            self.send_error(HTTPStatus.NOT_FOUND, "Not Found")

        def do_DELETE(self) -> None:
            request_path = self.path.split("?", 1)[0]
            if request_path.startswith("/api/captures/"):
                relative_path = request_path[len("/api/captures/") :]
                try:
                    with filter_export_lock:
                        deleted = delete_capture_image(project_root, relative_path)
                except OSError as exc:
                    self._send_json(
                        {"ok": False, "error": f"Delete failed: {exc}"},
                        status=HTTPStatus.INTERNAL_SERVER_ERROR,
                    )
                    return
                if deleted is None:
                    self._send_json(
                        {"ok": False, "error": "Capture not found"},
                        status=HTTPStatus.NOT_FOUND,
                    )
                    return
                self._send_json(deleted)
                return
            self.send_error(HTTPStatus.NOT_FOUND, "Not Found")

        def log_message(self, format: str, *args) -> None:
            return

    return TinyFilmHandler


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the Tiny Film capture web app.")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--project-root", type=Path, default=default_project_root())
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    project_root = args.project_root.expanduser().resolve()
    captures_root(project_root).mkdir(parents=True, exist_ok=True)
    owner = LivePreview(project_root)
    server = ThreadingHTTPServer(
        (args.host, args.port),
        build_handler(project_root, args.port, owner),
    )
    print(f"Tiny Film web app: http://{args.host}:{args.port}")
    try:
        with shutter_bridge.serve(project_root, owner.capture):
            server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        owner.close()


if __name__ == "__main__":
    main()

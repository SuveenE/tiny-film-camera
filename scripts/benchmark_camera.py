#!/usr/bin/env python3
"""Compare camera code on one Pi under an exclusive sensor lock or with services stopped.

Export the camera's usual settings first. Hold a detailed, well-lit scene still.
Only the JSON report persists. Times start at the Python capture call.
Preview measurements exclude networking and display. Saved time ends at
application success, before any OS writeback. Matching JPEG dimensions and
compression settings alone cannot establish focus or colour parity.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import resource
import shutil
import subprocess
import sys
from dataclasses import asdict, replace
from importlib.metadata import PackageNotFoundError, version
from io import BytesIO
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import monotonic, time

CANDIDATE = Path(__file__).resolve().parents[1]
SIDES = ("baseline", "candidate")


def provenance(checkout):
    source = checkout / "src/tiny-film-cam"
    return {
        "path": str(checkout),
        "sha256": {
            path.name: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(source.glob("*.py"))
        },
    }


def machine():
    temp = Path("/sys/class/thermal/thermal_zone0/temp")
    values = {"load": os.getloadavg(), "cpu_count": os.cpu_count()}
    if temp.exists():
        values["temperature_c"] = int(temp.read_text()) / 1000
    memory = Path("/proc/meminfo")
    if memory.exists():
        values["memory_kib"] = {
            k.rstrip(":"): int(v)
            for k, v, *_ in (line.split() for line in memory.read_text().splitlines())
            if k in {"MemAvailable:", "CmaFree:", "SwapFree:"}
        }
    if shutil.which("vcgencmd"):
        result = subprocess.run(
            ["vcgencmd", "get_throttled"], capture_output=True, text=True, timeout=5
        )
        values["throttle_flags"] = result.stdout.strip() or "unavailable"
    return values


def inspect_jpeg(path):
    from PIL import Image, ImageChops, ImageStat, JpegImagePlugin

    with Image.open(path) as image:
        if image.format != "JPEG":
            raise ValueError("Expected JPEG")
        image.load()
        w, h = image.size
        # Compare a detailed static central subject. Noise can also raise this score.
        x, y = w // 2, h // 2
        dx, dy = min(256, x), min(192, y)
        crop = image.crop((x - dx, y - dy, x + dx, y + dy))
        gray = crop.convert("L")
        delta = ImageChops.difference(
            gray.crop((1, 0, gray.width, gray.height)),
            gray.crop((0, 0, gray.width - 1, gray.height)),
        )
        return {
            "size": [w, h],
            "bytes": path.stat().st_size,
            "tables": hashlib.sha256(
                json.dumps(image.quantization, sort_keys=True).encode()
            ).hexdigest(),
            "subsampling": JpegImagePlugin.get_sampling(image),
            "center_rgb": ImageStat.Stat(crop).mean,
            "center_edge_rms": ImageStat.Stat(delta).rms[0],
        }


def preview_window(live, seconds):
    from PIL import Image

    start = monotonic()
    frame = live.frame()
    first = monotonic()
    if not frame.startswith(b"\xff\xd8") or b"\xff\xd9" not in frame:
        raise ValueError("Invalid first preview JPEG")
    count = 0
    last = first
    while last - first < seconds:
        frame = live.frame()
        last = monotonic()
        count += 1
        if not frame.startswith(b"\xff\xd8") or b"\xff\xd9" not in frame:
            raise ValueError("Invalid preview JPEG")
    with Image.open(BytesIO(frame)) as image:
        image.load()
        size = image.size
    return {
        "first_ms": (first - start) * 1000,
        "frames": count,
        "size": size,
        "fps": count / (last - first),
    }


def measure(root, side, repeat_cool):
    import camera
    from capture_metadata import read_capture_metadata
    from filter_switch import write_filter_cache
    from filter_variants import filter_source_path
    from live_preview import LivePreview

    defaults = camera.capture_settings_from_env(root)
    if defaults.exposure_brackets:
        raise ValueError(
            "Single exposure benchmark requires TINY_FILM_CAPTURE_BRACKETS to be empty"
        )
    settings = asdict(defaults)
    settings.pop("output_dir")
    samples = {"settings": settings, "shots": {}, "start": machine()}
    live = LivePreview(root)

    def shoot(label, look, physical=False):
        options = replace(
            defaults,
            photo_filter=look,
            keep_filter_source=defaults.keep_filter_source and not physical,
        )
        stamps = []
        capture = live.capture if side == "candidate" else camera.capture_photos
        start = monotonic()
        paths = capture(options, on_captured=lambda: stamps.append(monotonic()))
        end = monotonic()
        if len(stamps) != 1 or len(paths) != 1:
            raise ValueError(f"{label}: expected one acquired frame and one saved photo")
        path = paths[0]
        if read_capture_metadata(path).get("photo_filter", {}).get("id") != look:
            raise ValueError(f"{label}: missing or incorrect filter metadata")
        source = filter_source_path(path)
        if source.is_file() != (options.keep_filter_source and look != "normal"):
            raise ValueError(f"{label}: unexpected source retention")
        samples["shots"][label] = {
            "acquired_ms": (stamps[0] - start) * 1000,
            "saved_ms": (end - start) * 1000,
            "mode": live.last_capture_mode if side == "candidate" else "cold",
            "metadata": getattr(live, "last_metadata", None),
            "photo": inspect_jpeg(path),
            "source": inspect_jpeg(source) if source.is_file() else None,
        }

    cache = root / "data/filter-state.json"
    try:
        write_filter_cache(cache, {"ok": True, "selection": "normal", "timestamp_unix": time()})
        shoot("cold_normal", "normal", physical=True)
        if side == "candidate":
            live.close()
            live = LivePreview(root)
        for look in ("normal", "black_and_white", "cool"):
            write_filter_cache(cache, {"ok": True, "selection": look, "timestamp_unix": time()})
            options = camera.resolve_photo_capture_settings(replace(defaults, photo_filter=look))
            # Give both cameras identical time to frame the shot under this profile.
            window = preview_window(live, max(1.0, options.warmup_seconds + 0.25))
            if look == "normal":
                samples["preview"] = window
            shoot(look, look)
        if repeat_cool:
            write_filter_cache(cache, {"ok": True, "selection": "cool", "timestamp_unix": time()})
            live.frame()
            shoot("repeat_cool", "cool")
    finally:
        if side == "candidate":
            live.close()
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    samples["peak_rss_kib"] = rss // 1024 if sys.platform == "darwin" else rss
    samples["end"] = machine()
    return samples


def worker(checkout, root, side, repeat_cool):
    sys.path.insert(0, str(checkout / "src/tiny-film-cam"))
    os.environ.update(
        TINY_FILM_OUTPUT_DIR="data/captures",
        TINY_FILM_FILTER_CACHE_PATH="data/filter-state.json",
        TINY_FILM_FILTER_STALE_SECONDS="120",
    )
    result = measure(root, side, repeat_cool)
    (root / "sample.json").write_text(json.dumps(result))


def run_sample(checkout, scratch, side, repeat_cool):
    # Fresh processes isolate module versions, camera handles and cached filter LUTs.
    with TemporaryDirectory(prefix=".camera-bench-", dir=scratch) as folder:
        command = [sys.executable, "-B", __file__, "--worker", str(checkout), folder, side]
        if repeat_cool:
            command.append("--repeat-cool")
        subprocess.run(command, check=True, timeout=150)
        return json.loads((Path(folder) / "sample.json").read_text())


def quality_signature(sample):
    signature = {"settings": sample["settings"], "preview": sample["preview"]["size"]}
    for look, shot in sample["shots"].items():
        for key in ("photo", "source"):
            image = shot[key]
            signature[f"{look}.{key}"] = (
                [image[k] for k in ("size", "tables", "subsampling")] if image else None
            )
    return signature


def summarize(rows):
    successful = [r for r in rows if "error" not in r]
    failures = len(rows) - len(successful)
    output = {"failures": failures, "completed": len(successful), "metrics": {}}
    if not successful:
        return output
    reference = quality_signature(successful[0])
    matched = all(quality_signature(r) == reference for r in successful)
    output["matched_settings_and_jpegs"] = matched
    output["fallbacks"] = sum(
        s["mode"] == "fallback" for r in successful for s in r["shots"].values()
    )

    def metric(name, extract):
        stats = {}
        for side in SIDES:
            values = [extract(row) for row in successful if row["side"] == side]
            if values:
                stats[side] = {
                    "n": len(values),
                    "median": median(values),
                    "min": min(values),
                    "max": max(values),
                }
        if (
            not failures
            and matched
            and not output["fallbacks"]
            and len(stats) == 2
            and min(s["n"] for s in stats.values()) >= 5
            and name.endswith("_ms")
            and stats["candidate"]["median"] > 0
        ):
            stats["speedup"] = stats["baseline"]["median"] / stats["candidate"]["median"]
        output["metrics"][name] = stats

    metric("preview.first_ms", lambda r: r["preview"]["first_ms"])
    metric("preview.fps", lambda r: r["preview"]["fps"])
    metric("peak_rss_kib", lambda r: r["peak_rss_kib"])
    if matched:
        for label in successful[0]["shots"]:
            for key in ("acquired_ms", "saved_ms"):
                metric(f"{label}.{key}", lambda r: r["shots"][label][key])
            metric(
                f"{label}.center_edge_rms", lambda r: r["shots"][label]["photo"]["center_edge_rms"]
            )
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--baseline", type=Path, help="Separate, writable checkout on the Pi's SD card"
    )
    parser.add_argument(
        "--output", type=Path, help="New JSON file for raw observations and summary"
    )
    parser.add_argument(
        "--runs", type=int, default=5, help="Number of baseline/candidate pairs (default 5)"
    )
    parser.add_argument(
        "--repeat-cool", action="store_true", help="Also time a second consecutive Cool photo"
    )
    parser.add_argument("--worker", nargs=3, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        checkout, folder, side = args.worker
        worker(Path(checkout), Path(folder), side, args.repeat_cool)
        return 0
    if args.runs < 1 or not args.baseline or not args.output:
        parser.error("Provide --baseline CHECKOUT --output NEW_FILE --runs N with N >= 1")
    baseline = args.baseline.resolve()
    if baseline == CANDIDATE or not (baseline / "src/tiny-film-cam/camera.py").is_file():
        parser.error("--baseline must point to a separate Tiny Film Camera checkout")
    if shutil.disk_usage(baseline).free < 256 * 1024**2:
        parser.error("At least 256 MiB free space is required on the baseline volume")
    report = {
        "baseline": provenance(baseline),
        "candidate": provenance(CANDIDATE),
        "pairs": args.runs,
        "notes": __doc__,
        "samples": [],
        "python": sys.version,
        "kernel": os.uname().release,
        "started_at": time(),
    }
    for package in ("picamera2", "Pillow", "numpy"):
        try:
            report[package] = version(package)
        except PackageNotFoundError:
            report[package] = "unknown"
    with args.output.open("x") as out:
        for pair in range(1, args.runs + 1):
            for side in SIDES:
                print(f"Pair {pair}/{args.runs} {side}", file=sys.stderr, flush=True)
                checkout = baseline if side == "baseline" else CANDIDATE
                try:
                    row = run_sample(checkout, baseline, side, args.repeat_cool)
                except (OSError, subprocess.SubprocessError, ValueError) as exc:
                    row = {"error": str(exc)}
                report["samples"].append(dict(row, pair=pair, side=side))
                report["summary"] = summarize(report["samples"])
                out.seek(0)
                json.dump(report, out, indent=2)
                out.truncate()
                out.flush()
                if "error" in row:
                    print(row["error"], file=sys.stderr)
                    return 1
    print(json.dumps(report["summary"], indent=2))
    return int(
        not report["summary"]["matched_settings_and_jpegs"] or report["summary"]["fallbacks"] > 0
    )


if __name__ == "__main__":
    sys.exit(main())

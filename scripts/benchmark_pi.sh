#!/bin/bash
# Run in a disposable copy. Keep the installed web and shutter services running.
set -euo pipefail
candidate="$(cd "$(dirname "$0")/.." && pwd)"
baseline="${1:?Pass the installed camera directory}"
report="${2:?Pass a new file for the JSON report}"
cd "$baseline"
case "$(git remote get-url origin)" in
  https://github.com/SuveenE/tiny-film.git) ;;  # Original name of GitHub repository 1259523890
  https://github.com/SuveenE/tiny-film-camera|https://github.com/SuveenE/tiny-film-camera.git|git@github.com:SuveenE/tiny-film-camera.git) ;;
  *) echo "Unexpected baseline repository owner or name." >&2; exit 1 ;;
esac
if [ "$candidate" = "$PWD" ]; then echo "Use a separate candidate directory." >&2; exit 1; fi
if ! grep -aq 'Raspberry Pi Zero 2 W' /proc/device-tree/model; then
    echo "Expected a Raspberry Pi Zero 2 W." >&2
    exit 1
fi
echo "Installed commit $(git rev-parse HEAD)" >&2
if [ -f .env ]; then
    set -a
    source .env
    set +a
fi
python_bin=python3
if [ -x .venv/bin/python3 ]; then python_bin="$PWD/.venv/bin/python3"; fi
export TINY_FILM_FAST_CAMERA=1
export PYTHONDONTWRITEBYTECODE=1
"$python_bin" -c 'import picamera2, numpy, PIL; print("Sensor", [c["Model"] for c in picamera2.Picamera2.global_camera_info()])' >&2
captures="${TINY_FILM_OUTPUT_DIR:-data/captures}"
test -d "$captures" || { echo "Camera output directory is missing." >&2; exit 1; }
# Take the same intent and sensor locks as capture_photos. If a video or photo
# is still using the camera, fail rather than restarting the installed services.
exec 8>>"$captures/.tiny-film-capture-intent.lock"
flock -s -w 5 8
exec 9>>"$captures/.tiny-film-camera.lock"
flock -x -w 15 9 || { echo "Camera is still busy. Finish recording and retry." >&2; exit 1; }
"$python_bin" -B "$candidate/scripts/benchmark_camera.py" --baseline "$PWD" \
  --runs 5 --repeat-cool --output "$report" >&2

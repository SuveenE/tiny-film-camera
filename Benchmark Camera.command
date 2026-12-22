#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
umask 077
echo 'Camera benchmark • Raspberry Pi Zero 2 W'
echo 'Keep the camera still and powered. Close the preview and leave the buttons alone during the test.'
echo 'Five paired runs will take several minutes. Test photos stay in temporary folders on the Pi.'
host=${1:-172.20.10.2}
if [ "$#" -eq 0 ]; then
    read -r -p 'Pi address [172.20.10.2]: ' answer
    host=${answer:-$host}
    trap 'echo; read -r -p "Press Return to close. " _ || true' EXIT
fi
[[ "$host" =~ ^[[:alnum:]][[:alnum:].-]*$ ]] || { echo "Invalid Pi address."; exit 1; }
report="Camera-benchmark-$(date +%Y%m%d-%H%M%S)-$$.json"
echo "Writing $PWD/$report"
export COPYFILE_DISABLE=1
# The host key is pinned to the previously trusted hotspot address even if
# DHCP has assigned the camera a new IP. Passwords stay in the SSH prompt.
if tar -czf - --exclude='__pycache__' src/tiny-film-cam scripts/benchmark_camera.py scripts/benchmark_pi.sh |
  /usr/bin/ssh -T -o ConnectTimeout=8 -o StrictHostKeyChecking=yes -o HostKeyAlias=172.20.10.2 \
  -o UpdateHostKeys=no -o ClearAllForwardings=yes -o ForwardAgent=no -o NumberOfPasswordPrompts=1 \
  "suveen@$host" 'set -eu
    dir=$(mktemp -d /tmp/tiny-film-benchmark.XXXXXXXX)
    cleanup() { case "$dir" in /tmp/tiny-film-benchmark.????????) rm -rf -- "$dir" ;; esac; }
    trap cleanup EXIT
    tar -xzf - -C "$dir"
    status=0
    bash "$dir/scripts/benchmark_pi.sh" /home/suveen/tiny-film "$dir/report.json" || status=$?
    if [ -s "$dir/report.json" ]; then cat "$dir/report.json"; fi
    exit "$status"' > "$report.partial"; then
    test -s "$report.partial" || exit 1
    mv "$report.partial" "$report"
    echo "Completed. Report saved in $report"
else
    if [ -s "$report.partial" ]; then
        echo "Incomplete run. Diagnostics are in $report.partial."
    else
        rm -f "$report.partial"
        echo "No benchmark results. Check the hotspot and Pi address."
    fi
    exit 1
fi

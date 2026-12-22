# Benchmark the camera

Compare this version with the installed code on the same Pi. Use a stationary
subject with fine detail and steady lighting. Keep power and the camera
position fixed. Close the phone preview and leave the shutter and video
buttons alone for the duration of the run.

## Run from the paired Mac

Open `Benchmark Camera.command` from this checkout. The launcher uses the
previously trusted SSH key for the camera at `172.20.10.2`, login `suveen`,
and checkout `/home/suveen/tiny-film`. Enter the current IP address if it
changed. Only SSH asks for a password.

The launcher sends a temporary copy of the candidate and reserves the sensor
using the installed application's file locks. Existing services keep running.
Any queued shutter requests can fire when the lock releases. Test photos stay
in temporary directories on the Pi. No images are copied to the Mac.

The launcher writes a timestamped JSON file beside itself. A failed comparison
can leave a partial report. The installed code, settings and library stay in
place.

## Run directly on the Pi

From the candidate directory, supply the installed checkout and a new report
path. The script checks the repository owner, device model and free space.
It uses the installed camera's Python environment and settings.

```bash
bash scripts/benchmark_pi.sh /home/suveen/tiny-film "$PWD/report-$(date +%s).json"
```

## Read the report

Five baseline and candidate pairs run in separate processes. Each side captures
a cold Normal photo, starts the viewfinder, and captures Normal, black and
white, Cool and a repeated Cool shot. The cold photo uses physical shutter
settings. Filtered phone captures retain the extra source JPEG when enabled.

- `acquired_ms` measures from the Python request to an available pixel array.
- `saved_ms` includes processing, JPEG encoding and the metadata write.
  The OS may still have buffered writes.
- `preview.first_ms` and `preview.fps` measure JPEG delivery inside the Pi.
  To measure phone lag, frame a stopwatch and photograph the phone and the
  stopwatch together. Compare their displayed times.
- `mode` distinguishes a cold start, a settling profile, a warm frame and
  a fallback to direct capture.

Review medians and ranges for each filter separately. Check thermal and memory
readings. Reject runs with throttling or a changing scene. The script withholds
speedup ratios if a capture fails, the candidate falls back, the JPEG settings
differ or either side has fewer than five samples.

Dimensions, JPEG tables and subsampling must match. Compare the centre colour
and edge measurements for large changes. These checks cannot prove equal
focus or exposure. Before deploying, inspect a real matched pair at full
resolution under both bright and dim light.

The viewfinder uses software JPEG by default. The Zero 2 W in the test
timed out waiting for hardware MJPEG with both camera streams active.
To try the encoder on other hardware, set `TINY_FILM_MJPEG_HARDWARE=1`
in `.env` and restart the web service. Rotated previews always use software.
This setting has no effect on saved photos. The camera stays warm for eight
seconds after saving a still, even when applying a filter takes longer.

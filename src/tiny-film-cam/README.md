# tiny-film-cam

Raspberry Pi camera application and hardware integration code for Tiny Film.

This folder contains the photo and video capture paths, phone web UI, and the
shutter, battery, buzzer, and filter-switch integrations used by the systemd
services in `deploy/`. It does not include OpenAI image generation or queues.

Run one capture from the project root on the Raspberry Pi:

```bash
python3 src/tiny-film-cam/capture.py
```

Choose one of the three JPEG looks directly with:

```bash
python3 src/tiny-film-cam/capture.py --photo-filter black_and_white
python3 src/tiny-film-cam/capture.py --photo-filter normal
python3 src/tiny-film-cam/capture.py --photo-filter cool
```

If `--output` is omitted, the script writes a timestamped JPEG into
`data/captures/YYYY-MM-DD/`.

To save to a specific filename instead, pass `--output`:

```bash
python3 src/tiny-film-cam/capture.py --output photo1.jpg
```

For a Camera Module 3 full-size still, pass an explicit size:

```bash
python3 src/tiny-film-cam/capture.py --width 4608 --height 2592
```

The default image tuning is set for a film-friendly source capture:

```text
quality=95, sharpness=0.3, contrast=0.85, saturation=0.9,
ev=-0.7, awb_mode=daylight, rotation=180
```

For a more film-friendly source capture, protect highlights and reduce digital
edge bite:

```bash
python3 src/tiny-film-cam/capture.py \
  --width 4608 \
  --height 2592 \
  --sharpness 0.3 \
  --contrast 0.85 \
  --saturation 0.9 \
  --ev -0.7 \
  --awb-mode daylight \
  --rotation 180
```

To capture multiple exposure candidates from one warmed-up camera session:

```bash
python3 src/tiny-film-cam/capture.py \
  --output photo1.jpg \
  --exposure-brackets 0,-0.7,-1.0 \
  --awb-lock
```

Bracketed filenames include the EV value, such as
`photo1_ev+0p0.jpg`, `photo1_ev-0p7.jpg`, and `photo1_ev-1p0.jpg`.

Record a short video (H.264/MP4, 10s by default) into the same
`data/captures/YYYY-MM-DD/` tree:

```bash
python3 src/tiny-film-cam/record.py --duration 10
```

Video recording requires PyAV, ffmpeg, and its `libx264` encoder on the Pi
(`sudo apt install python3-av ffmpeg`) and only supports rotation 0 or 180.
PyAV preserves camera timestamps when frames arrive late. ffmpeg then converts
the recording to constant-frame-rate H.264 that plays reliably in Safari and
places the MP4 index at the front. This final conversion takes additional time
after the requested footage has been recorded, so a 10-second clip takes longer
than 10 seconds to finish. Each new video also gets a small
`<video-name>.poster.jpg` preview for Safari; poster files stay out of the
gallery and are removed with their video.

Run the capture browser:

```bash
python3 src/tiny-film-cam/web.py
```

The web app serves captures from `data/captures/` and exposes:

- `GET /`
- `GET /gallery`
- `GET /favorites` (only starred photos)
- `POST /api/iphone-export` (prepare explicitly selected JPEGs for a local, short-lived iPhone transfer; see [setup](../../docs/iphone-photo-transfer.md))
- `POST /api/favorites/<capture-path>?favorite=1` (or `favorite=0` to remove;
  requires `X-Tiny-Film-Favorite: 1`)
- `GET /api/images` (accepts an optional `limit` query parameter up to 50,
  and `favorites=1` to return only starred photos)
- `POST /api/preview-frame` (same-origin viewfinder requests send
  `X-Tiny-Film-Preview: 1`; returns a JPEG, or 409 while the camera is busy)
- `POST /api/capture`
- `POST /api/record`
- `DELETE /api/captures/<capture-path>`
- `GET /image/captures/<capture-path>`
- `GET /download/captures/<capture-path>`
- `GET /api/device-details`
- `GET /api/battery`
- `GET /api/filter`
- `GET /latest-image`

After taking a photo, swipe left on the review image for older captures and
right for newer ones. The Newer and Older controls (or the left and right arrow
keys on a focused photo) also browse the recent captures, without needing to
open the full gallery. Review uses the home gallery's 50 most recent captures
plus any related saved looks, and loads only the selected full-resolution media.
Live Preview remains the default and video controls continue to work normally.

To send photos directly to the regular iPhone Photos album **Tiny Film Cam
Photos**, use **Select photos → Send to iPhone → Open Shortcut** in Gallery or
Favorites. Set up the one-time shortcut using [the iPhone photo transfer
guide](../../docs/iphone-photo-transfer.md).

Tap the heart on a photo's review controls or gallery tile to add it to
Favorites. The Favorites collection is stored on the camera and shared across
connected browsers; un-favoriting never deletes the photo. Each saved filter
variant can be favorited separately.

For the Wes-inspired cream/cyan filter, real-photo comparisons, and capture or
post-processing commands, see [Wes filter](../../docs/wes-anderson-filter.md).

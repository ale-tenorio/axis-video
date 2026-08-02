# axis-video

Records simultaneous video from multiple cameras in a flume experiment and logs
the experimental conditions alongside each clip.

## Setup

```bash
git clone https://github.com/ale-tenorio/axis-video.git
cd axis-video
python -m venv venv
source venv/bin/activate      # Windows: venv\Scripts\activate
pip install -e .
```

`ffmpeg` must be on PATH, or set `FFMPEG_PATH` in `.env`.

### Credentials

Passwords are never stored in the repo. Copy `.env.example` to `.env` and fill
it in — `.env` is git-ignored.

```
AXIS_1375E_PASSWORD=...
VIVOTEK_9380_PASSWORD=...
```

### Cameras

`cameras.json` is the registry. Adding a camera is a config edit, not a code
edit. Two types:

- `network` — recorded by the app over RTSP.
- `game` — records independently to its own SD card. The app never touches it;
  it only writes a `clips.csv` row with the run id and wall-clock window so the
  footage can be matched to a run later.

Two settings worth knowing about:

- `force_fps: 60` reproduces the pre-2026 behaviour. Set it to `null` to keep
  the camera's native rate — if the source is 25 or 30 fps, forcing 60
  duplicates frames and makes inter-frame timing unreliable for velocimetry.
- `crf: 18` is near-visually-lossless. The old script used x264's default of 23.

## Recording a run

```bash
record-run
```

One window holds every field, pre-filled from the last values you entered.

1. **Preview all** grabs a still from each network camera so you can check
   framing and glare before spending a full run.
2. Fill in the conditions. **Repeat last run** and **Repeat + toggle seeding**
   restore the previous run in one click — the second is for the off/on seeding
   pairs that make up most of a session.
3. **RECORD** starts every selected camera simultaneously, and a live view
   window shows each camera while it rolls, with a countdown.
4. A review dialog shows what was actually captured, with measured brightness,
   and lets you correct the glare rating, amend the description, or delete the
   run outright.

The run id and clock time are printed as a banner at the start of each run.
Point a game camera at the screen and the marker is baked into its footage.

## Live view

While a run records, a window shows each camera at a few frames a second so you
can watch the flume — enough to see a seeder die or the flow go wrong while it
is still happening.

It is deliberately cheap. The preview is a **second output of the recording
ffmpeg process**, not a second connection to the camera: one small PNG that gets
overwritten a couple of times a second, which the window re-reads on a timer.
So it adds no camera connection, no network traffic, and no extra decoding. The
`fps` filter drops frames *before* the scaler, so only two frames a second are
ever resized or encoded — a small single-digit percentage on top of the H.264
encoding already running.

It also cannot damage a run:

- The preview is a **file, not a pipe**. A pipe the window drained too slowly
  would apply backpressure and stall the recording; a file it simply polls
  cannot.
- If ffmpeg fails while a preview is attached, the run is **retried once
  without it**, and the console says so.
- Closing the window does not stop the recording, and a half-written image is
  skipped rather than shown.

Turn it off per camera with `"live_preview": false` in `cameras.json`; tune
`preview_fps` and `preview_width` there too.

## Data model

Conditions belong to the run; glare and camera position belong to the camera.
Splitting them means the conditions are entered once no matter how many cameras
are rolling.

- **`videos/runs.csv`** — one row per run: discharge (cfs), water depth (ft),
  bed type, seeding, obstacles and their dimensions (ft), lighting, weather,
  run quality, description.
- **`videos/clips.csv`** — one row per camera per run: file name, status
  (`ok` / `failed` / `manual`), ortho preset, pitch/yaw, glare, and measured
  brightness. Failed recordings are logged here rather than disappearing.
- **`<clip>.json`** — a sidecar next to each video holding both rows, so a clip
  stays self-describing if it is moved or handed on alone.
- **`videos/defaults.json`** — the sticky-defaults store.

Join the two tables on `run_id`.

### Sticky defaults

Each field remembers the **last non-empty value you entered**, not the value of
the previous run. A pier diameter entered in July is still the default in
August even if no run in between had a pier, and unchecking an obstacle never
clears its dimensions.

Inherited text fields render greyed with the date they were set, so a value
carried over from weeks ago cannot pass for something typed today. Touching the
field restores normal styling.

`description` deliberately does not stick — a stale description is how a run
gets labelled as something it wasn't. Recent descriptions are available in a
dropdown so reusing one stays a deliberate act.

### Camera position presets

`ortho_preset` letters A–N carry a fixed pitch/yaw, recovered from the historical
`Ortho_file` column. Picking a letter auto-fills both fields.

### Water depth presets

Water depth is a dropdown offering the depths actually run — 1 ft and 1.5 ft —
but the field stays editable, so an off-nominal depth is just typed in. Change
the list in `DEPTH_PRESETS_FT` in [axisvideo/schema.py](axisvideo/schema.py).

## Brightness and glare

Brightness is measured directly from the video, replacing the 18% gray card.
Per clip, in `clips.csv`:

| column | meaning |
| --- | --- |
| `luma_mean` | overall brightness, 0–255 |
| `luma_p05`, `luma_p95` | usable dynamic range |
| `clipped_highlight_pct` | % of pixels ≥ 250 — the objective glare measure |
| `clipped_shadow_pct` | % of pixels ≤ 5 |
| `luma_std` | contrast within the frame |
| `luma_drift` | variation of brightness across the run |
| `chroma_u_mean`, `chroma_v_mean` | colour cast |

`clipped_highlight_pct` auto-suggests the glare rating (≥2% heavy, ≥0.5%
medium, ≥0.1% light); you can always override it.

**Interpret with care:** under auto-exposure, `luma_mean` is close to constant
by construction, because the camera compensates for exactly what is being
measured. Lock exposure where possible. For Axis cameras the app records the
exposure settings into `camera_exposure` so the numbers can be read in context.

Set a per-camera `roi` (`[x, y, w, h]`) in `cameras.json` to measure only the
water surface instead of the whole frame including sky and banks.

## Migrating the old metadata

The pre-2026 `video_metadata.csv` converts to the two-table layout:

```bash
python migrate_metadata.py videos/video_metadata.csv --dry-run   # report only
python migrate_metadata.py videos/video_metadata.csv
```

The keyword pass pulls glare, rain, wind, IR, piers, varying depth and retakes
out of the free-text `description`. Every inference is listed in
`migration_notes` and the original `description` is preserved untouched, so it
can be audited.

Two columns are intentionally left blank for migrated rows:

- `discharge_cfs` — the old `Discharge` column held pump frequency in Hz, not
  cfs. The value is preserved in `pump_hz`.
- `water_depth_ft` — the old values were 24/31/32, which cannot be feet: the
  flume runs at 1–1.5 ft. The units are unconfirmed, so the value is preserved
  verbatim in `water_depth_raw` rather than converted.

Backfill both once the conversions are settled.

## Other scripts

- `create_timelapse.py` — periodic recording for timelapses.
- `make_video.py`, `make_timelapse.py` — build a video from a folder of frames.
- `white_balance_value.py` — live gray-card RGB readout (superseded by the
  brightness columns for new runs).

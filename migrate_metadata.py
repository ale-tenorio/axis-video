"""Migrate the pre-2026 single-table video_metadata.csv into runs.csv + clips.csv.

Every row of the old file is one clip from one camera (AXIS-1375E), recorded
before the multi-camera rewrite, so the migration is 1 run -> 1 clip.

Two principles:

  * Nothing is invented. Values whose units are ambiguous (`Water depth`) or
    whose meaning changed (`Discharge`, which held pump frequency in Hz, not
    cfs) are preserved verbatim in legacy columns rather than converted.
  * Nothing is lost. Conditions inferred from the free-text `description` are
    written to their new structured columns, but `description` is carried over
    untouched and `migration_notes` records what was inferred, so every
    inference is auditable.

Usage:
    python migrate_metadata.py videos/video_metadata.csv
    python migrate_metadata.py videos/video_metadata.csv --dry-run
"""

import argparse
import csv
import re
import sys
from datetime import datetime
from pathlib import Path

from axisvideo.config import CLIPS_CSV, RUNS_CSV, VIDEO_DIR
from axisvideo.schema import CLIP_COLUMNS, RUN_COLUMNS, append_row

LEGACY_CAMERA = "AXIS-1375E"

# Phrases in the old free-text description mapped to structured fields.
# Ordered most specific first within each group.
GLARE_PATTERNS = [
    # "less strong" must be tested before "strong" or it matches the wrong bucket.
    (r"less strong (sun)?glare", "medium"),
    (r"heavy (sun)?glare", "heavy"),
    (r"strong (sun)?glare", "heavy"),
    (r"medium (sun)?glare", "medium"),
    (r"sunglare|glare", "light"),
]
LENS_GLARE_PATTERN = r"reach\w* (the )?(camera )?lens|direct light|receiving direct"

# Runs the notes mark as failed or repeated. Deliberate exploratory runs
# ("test night mode", "just testing") are NOT retakes -- they succeeded and
# their footage is still valid, so they stay 'good'.
RETAKE_PATTERN = r"retake|delete last video|seeder died|second try|missing"


def parse_timestamp(file_name, fallback):
    """Prefer the filename stamp (has seconds) over the minute-resolution column."""
    match = re.match(r"(\d{8})_(\d{6})", file_name or "")
    if match:
        try:
            stamp = datetime.strptime(match.group(1) + match.group(2), "%Y%m%d%H%M%S")
            return stamp.isoformat(sep=" ")
        except ValueError:
            pass

    for fmt in ("%m/%d/%Y %H:%M", "%Y-%m-%d %H:%M:%S", "%m/%d/%Y %H:%M:%S"):
        try:
            return datetime.strptime((fallback or "").strip(), fmt).isoformat(sep=" ")
        except ValueError:
            continue
    return (fallback or "").strip()


def parse_pump_hz(discharge):
    """'20 hz' / '30 Hz' -> 20 / 30. The old Discharge column was never in cfs."""
    match = re.search(r"(\d+(?:\.\d+)?)", discharge or "")
    return match.group(1) if match else ""


def parse_rgb(text):
    """'[ 95  94 115]' -> ('95', '94', '115'). Irregular numpy spacing is fine."""
    values = re.findall(r"\d+", text or "")
    return tuple(values[:3]) if len(values) >= 3 else ("", "", "")


def parse_bool(text):
    return str(text).strip().upper() in {"TRUE", "1", "YES"}


def infer_from_description(description):
    """Pull structured conditions out of the free-text notes.

    Returns (fields, notes) where notes lists what was inferred so a human can
    check it against the original text.
    """
    text = (description or "").lower()
    fields, notes = {}, []
    if not text:
        return fields, notes

    for pattern, level in GLARE_PATTERNS:
        if re.search(pattern, text):
            fields["glare"] = level
            notes.append(f"glare={level}")
            break

    if re.search(LENS_GLARE_PATTERN, text):
        fields["glare_on_lens"] = True
        notes.append("glare_on_lens")
        # Direct light on the lens is glare by definition, even when the note
        # never used the word ("lens is receiving direct light").
        if "glare" not in fields:
            fields["glare"] = "light"
            notes.append("glare=light (floor, from lens note)")

    if "water droplet" in text:
        fields["lens_droplets"] = True
        notes.append("lens_droplets")

    if "rain" in text:
        fields["rain"] = True
        notes.append("rain")
    if "wind" in text:
        fields["wind"] = True
        notes.append("wind")
    if "cloudy" in text:
        fields["cloudy"] = True
        notes.append("cloudy")

    if re.search(r"\bir\b|night mode|ir-light|ir light|ir filter", text):
        fields["ir_light"] = True
        notes.append("ir_light")

    if "pier" in text:
        fields["obstacle_pier"] = True
        notes.append("obstacle_pier")
    if "abutment" in text:
        fields["obstacle_abutment"] = True
        notes.append("obstacle_abutment")

    if re.search(r"varying (water )?depth", text):
        fields["depth_varying"] = True
        notes.append("depth_varying")

    if re.search(RETAKE_PATTERN, text):
        fields["run_quality"] = "retake"
        notes.append("run_quality=retake")

    return fields, notes


def convert(rows):
    """Turn old rows into (run_rows, clip_rows)."""
    runs, clips = [], []

    for index, old in enumerate(rows, start=1):
        run_id = f"R{index:04d}"
        file_name = (old.get("file_name") or "").strip()
        description = (old.get("description") or "").strip()
        inferred, notes = infer_from_description(description)

        added_light = parse_bool(old.get("Light"))
        light_angle = (old.get("Light angle") or "").strip()
        # One row reads Light=TRUE with Light angle='no light' -- the note wins.
        if light_angle.lower() == "no light":
            added_light = False
            light_angle = ""
            notes.append("added_light=FALSE from 'no light'")

        red, green, blue = parse_rgb(old.get("RGB_18gray"))
        depth_raw = (old.get("Water depth") or "").strip()
        if depth_raw:
            notes.append(f"water_depth_raw={depth_raw} (units unconfirmed)")

        run = {
            "run_id": run_id,
            "timestamp_start": parse_timestamp(file_name, old.get("timestamp")),
            "duration_s": _ms_to_seconds(old.get("duration_ms")),
            # Left blank on purpose: the old units are not known to be ft/cfs.
            "discharge_cfs": "",
            "water_depth_ft": "",
            "depth_varying": inferred.get("depth_varying", False),
            "water_temp_c": (old.get("Temperature") or "").strip(),
            "bed_type": "",  # not recorded before the rewrite
            "seeding": parse_bool(old.get("Seeding")),
            "seeding_material": "",
            "obstacle_abutment": inferred.get("obstacle_abutment", False),
            "abutment_width_ft": "",
            "abutment_station_ft": "",
            "obstacle_pier": inferred.get("obstacle_pier", False),
            "pier_diameter_ft": "",
            "pier_station_ft": "",
            "added_light": added_light,
            "light_angle": light_angle,
            "ir_light": inferred.get("ir_light", False),
            "lighting_notes": "",
            "rain": inferred.get("rain", False),
            "wind": inferred.get("wind", False),
            "cloudy": inferred.get("cloudy", False),
            "run_quality": inferred.get("run_quality", "good"),
            "description": description,
            "pump_hz": parse_pump_hz(old.get("Discharge")),
            "water_depth_raw": depth_raw,
            "gray18_r": red,
            "gray18_g": green,
            "gray18_b": blue,
            "migration_notes": "; ".join(notes),
        }

        preset = (old.get("Ortho_file") or "").strip()
        clip = {
            "run_id": run_id,
            "camera": LEGACY_CAMERA,
            "camera_type": "network",
            "file_name": file_name,
            "status": "ok",
            "ortho_preset": preset,
            "pitch": (old.get("Pitch") or "").strip(),
            "yaw": (old.get("Yaw") or "").strip(),
            "glare": inferred.get("glare", ""),
            "glare_on_lens": inferred.get("glare_on_lens", False),
            "lens_droplets": inferred.get("lens_droplets", False),
            "width": (old.get("width") or "").strip(),
            "height": (old.get("height") or "").strip(),
            "fps": (old.get("fps") or "").strip(),
            "duration_ms": (old.get("duration_ms") or "").strip(),
            "file_size_KB": (old.get("file_size_KB") or "").strip(),
            "overall_bit_rate_bps": (old.get("overall_bit_rate_bps") or "").strip(),
            "video_codec": (old.get("video_codec") or "").strip(),
        }

        runs.append(run)
        clips.append(clip)

    return runs, clips


def _ms_to_seconds(duration_ms):
    try:
        return round(float(duration_ms) / 1000)
    except (TypeError, ValueError):
        return ""


def summarise(runs, clips):
    """Print what the keyword pass found, so it can be eyeballed before writing."""
    def count(rows, field, value=True):
        return sum(1 for row in rows if row.get(field) == value)

    print(f"  runs: {len(runs)}   clips: {len(clips)}")
    print(f"  seeding on            {count(runs, 'seeding')}")
    print(f"  added light           {count(runs, 'added_light')}")
    print(f"  inferred rain         {count(runs, 'rain')}")
    print(f"  inferred wind         {count(runs, 'wind')}")
    print(f"  inferred cloudy       {count(runs, 'cloudy')}")
    print(f"  inferred IR light     {count(runs, 'ir_light')}")
    print(f"  inferred pier         {count(runs, 'obstacle_pier')}")
    print(f"  inferred varying depth{count(runs, 'depth_varying'):>3}")
    print(f"  flagged as retake     {count(runs, 'run_quality', 'retake')}")
    print(f"  glare detected        {sum(1 for c in clips if c.get('glare'))}")
    print(f"  glare on lens         {count(clips, 'glare_on_lens')}")
    print(f"  droplets on lens      {count(clips, 'lens_droplets')}")

    presets = sorted({c["ortho_preset"] for c in clips if c["ortho_preset"]})
    print(f"  ortho presets seen    {', '.join(presets)}")
    pumps = sorted({r["pump_hz"] for r in runs if r["pump_hz"]}, key=float)
    print(f"  pump_hz values        {', '.join(pumps)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="path to the old video_metadata.csv")
    parser.add_argument("--runs-csv", type=Path, default=RUNS_CSV)
    parser.add_argument("--clips-csv", type=Path, default=CLIPS_CSV)
    parser.add_argument("--dry-run", action="store_true", help="report without writing")
    args = parser.parse_args()

    if not args.source.exists():
        sys.exit(f"Source not found: {args.source}")

    for target in (args.runs_csv, args.clips_csv):
        if target.exists() and not args.dry_run:
            sys.exit(
                f"{target} already exists. Move or delete it first -- this script "
                f"will not merge into an existing table."
            )

    with args.source.open(newline="", encoding="utf-8-sig") as handle:
        rows = list(csv.DictReader(handle))

    runs, clips = convert(rows)

    print(f"Read {len(rows)} rows from {args.source}")
    summarise(runs, clips)

    if args.dry_run:
        print("\nDry run -- nothing written.")
        return

    VIDEO_DIR.mkdir(parents=True, exist_ok=True)
    for run in runs:
        append_row(args.runs_csv, run, RUN_COLUMNS)
    for clip in clips:
        append_row(args.clips_csv, clip, CLIP_COLUMNS)

    print(f"\nWrote {args.runs_csv}")
    print(f"Wrote {args.clips_csv}")
    print(
        "\nReview migration_notes before relying on the inferred columns. "
        "water_depth_ft and discharge_cfs are intentionally blank for migrated "
        "rows -- the old units were not ft/cfs."
    )


if __name__ == "__main__":
    main()

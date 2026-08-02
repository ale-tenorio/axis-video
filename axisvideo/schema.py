"""Column definitions, controlled vocabularies and the sticky-defaults store."""

import csv
import json
from datetime import date
from pathlib import Path

from .config import DEFAULTS_JSON, RUNS_CSV

# ---------------------------------------------------------------------------
# Controlled vocabularies
# ---------------------------------------------------------------------------

BED_TYPES = ["rough", "smooth"]

# The depths actually run in the flume. Offered as presets but the field stays
# editable, so an off-nominal depth is still just typed in.
DEPTH_PRESETS_FT = ["1", "1.5"]
GLARE_LEVELS = ["none", "light", "medium", "heavy"]
RUN_QUALITY = ["good", "retake", "discard"]
LIGHT_ANGLES = ["0", "90", "180", "270", "Above"]

# Camera-position presets recovered from the historical Ortho_file column.
# Each letter is an orthorectification session with a fixed pitch/yaw.
# C and N share a geometry (60/0) but are separate calibrations.
ORTHO_PRESETS = {
    "A": (90, 0),
    "B": (75, 0),
    "C": (60, 0),
    "D": (45, 0),
    "E": (30, 0),
    "F": (60, 30),
    "G": (45, 30),
    "H": (30, 30),
    "I": (60, 60),
    "J": (45, 60),
    "K": (30, 60),
    "L": (45, 90),
    "M": (30, 90),
    "N": (60, 0),
}

# Blown-highlight percentage -> suggested glare level. Tuned so that the runs
# the old CSV described as "heavy sunglare" land in the top bucket.
GLARE_THRESHOLDS = [(2.0, "heavy"), (0.5, "medium"), (0.1, "light")]


def suggest_glare(clipped_highlight_pct):
    """Map blown-highlight percentage to a glare level, or None if unknown."""
    if clipped_highlight_pct is None:
        return None
    for threshold, level in GLARE_THRESHOLDS:
        if clipped_highlight_pct >= threshold:
            return level
    return "none"


# ---------------------------------------------------------------------------
# CSV schemas
# ---------------------------------------------------------------------------

# One row per recording session. Everything here is a property of the run,
# not of an individual camera.
RUN_COLUMNS = [
    "run_id",
    "timestamp_start",
    "duration_s",
    # flow and bed
    "discharge_cfs",
    "water_depth_ft",
    "depth_varying",
    "water_temp_c",
    "bed_type",
    "seeding",
    "seeding_material",
    # obstacles
    "obstacle_abutment",
    "abutment_width_ft",
    "abutment_station_ft",
    "obstacle_pier",
    "pier_diameter_ft",
    "pier_station_ft",
    # lighting and weather
    "added_light",
    "light_angle",
    "ir_light",
    "lighting_notes",
    "rain",
    "wind",
    "cloudy",
    # bookkeeping
    "run_quality",
    "description",
    # legacy columns, populated only by the migration of the pre-2026 CSV
    "pump_hz",
    "water_depth_raw",
    "gray18_r",
    "gray18_g",
    "gray18_b",
    "migration_notes",
]

# One row per camera per run.
CLIP_COLUMNS = [
    "run_id",
    "camera",
    "camera_type",
    "file_name",
    "status",  # ok | failed | manual
    "error",  # ffmpeg tail for failed clips -- these used to vanish entirely
    # geometry
    "ortho_preset",
    "pitch",
    "yaw",
    # optics, judged per camera
    "glare",
    "glare_on_lens",
    "lens_droplets",
    # measured brightness over the recorded clip
    "luma_mean",
    "luma_std",
    "luma_p05",
    "luma_p95",
    "clipped_highlight_pct",
    "clipped_shadow_pct",
    "chroma_u_mean",
    "chroma_v_mean",
    "luma_drift",
    # measured on the pre-record preview still
    "preview_luma_mean",
    "preview_clipped_highlight_pct",
    # technical metadata from the file itself
    "width",
    "height",
    "fps",
    "duration_ms",
    "file_size_KB",
    "overall_bit_rate_bps",
    "video_codec",
    # camera state and sync
    "camera_exposure",
    "clock_offset_s",
]

# Fields whose last non-empty value is remembered and pre-filled on the next
# run, regardless of whether they were used in the runs in between.
# Deliberately excluded: description, run_quality, glare, all measured values.
STICKY_RUN_FIELDS = [
    "duration_s",
    "discharge_cfs",
    "water_depth_ft",
    "depth_varying",
    "water_temp_c",
    "bed_type",
    "seeding",
    "seeding_material",
    "obstacle_abutment",
    "abutment_width_ft",
    "abutment_station_ft",
    "obstacle_pier",
    "pier_diameter_ft",
    "pier_station_ft",
    "added_light",
    "light_angle",
    "ir_light",
    "lighting_notes",
    "rain",
    "wind",
    "cloudy",
]

# Per-camera fields that stick, keyed by camera name in the defaults store.
# `enabled` is deliberately not sticky: every camera starts selected, so a
# camera can never be silently left out of a run because of an earlier session.
STICKY_CAMERA_FIELDS = ["ortho_preset", "pitch", "yaw", "clock_offset_s"]


# ---------------------------------------------------------------------------
# Sticky defaults
# ---------------------------------------------------------------------------


class Defaults:
    """Last non-empty value for each sticky field, with the date it was set.

    Distinct from "the values of the previous run": a pier diameter entered in
    July is still the default in August even if every run in between had no
    pier. Clearing a checkbox never discards the associated dimensions.
    """

    def __init__(self, path=DEFAULTS_JSON):
        self.path = Path(path)
        self.data = {"run": {}, "cameras": {}}
        self.load()

    def load(self):
        if self.path.exists():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                self.data["run"] = loaded.get("run", {})
                self.data["cameras"] = loaded.get("cameras", {})
            except (json.JSONDecodeError, OSError):
                # A corrupt defaults file must never block a recording session.
                pass
        return self

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, indent=2), encoding="utf-8")

    def get(self, field, camera=None):
        """Return (value, last_set_date) or (None, None) if never set."""
        bucket = self.data["cameras"].get(camera, {}) if camera else self.data["run"]
        entry = bucket.get(field)
        if not isinstance(entry, dict):
            return None, None
        return entry.get("value"), entry.get("last_set")

    def set(self, field, value, camera=None, when=None):
        """Record a value. Empty values are ignored so blanks never erase a default."""
        if value is None or value == "":
            return
        if camera:
            bucket = self.data["cameras"].setdefault(camera, {})
        else:
            bucket = self.data["run"]
        bucket[field] = {"value": value, "last_set": when or date.today().isoformat()}

    def update_from_run(self, run_row, camera_rows):
        """Absorb a completed run's values, then persist."""
        for field in STICKY_RUN_FIELDS:
            self.set(field, run_row.get(field))
        for row in camera_rows:
            name = row.get("camera")
            for field in STICKY_CAMERA_FIELDS:
                self.set(field, row.get(field), camera=name)
        self.save()


# ---------------------------------------------------------------------------
# CSV helpers
# ---------------------------------------------------------------------------


def append_row(csv_path, row, columns):
    """Append one row, writing the header if the file is new.

    Appending rather than read-concat-rewrite means a crash mid-session cannot
    take the whole history with it.
    """
    path = Path(csv_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    new_file = not path.exists() or path.stat().st_size == 0

    with path.open("a", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore")
        if new_file:
            writer.writeheader()
        writer.writerow({col: _fmt(row.get(col, "")) for col in columns})


def _fmt(value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float):
        # Fixed notation, not %g: a 97000 KB file size must not land in the CSV
        # as 9.707e+04. Trailing zeros are trimmed so 60.0 stays "60".
        return f"{value:.4f}".rstrip("0").rstrip(".") or "0"
    return value


def next_run_id(runs_csv=RUNS_CSV):
    """Next sequential run id, e.g. R0181."""
    path = Path(runs_csv)
    highest = 0
    if path.exists():
        with path.open(newline="", encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                raw = (row.get("run_id") or "").strip().lstrip("Rr")
                if raw.isdigit():
                    highest = max(highest, int(raw))
    return f"R{highest + 1:04d}"


def read_last_run(runs_csv=RUNS_CSV):
    """The most recently written run row, or None. Used by 'Repeat last run'."""
    path = Path(runs_csv)
    if not path.exists():
        return None
    with path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    return rows[-1] if rows else None


def recent_descriptions(runs_csv=RUNS_CSV, limit=15):
    """Distinct recent descriptions, newest first, for the re-use dropdown."""
    path = Path(runs_csv)
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))

    seen, out = set(), []
    for row in reversed(rows):
        text = (row.get("description") or "").strip()
        if text and text not in seen:
            seen.add(text)
            out.append(text)
        if len(out) >= limit:
            break
    return out

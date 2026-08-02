"""Entry point: collect conditions, record every camera at once, store metadata."""

import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from .brightness import BrightnessUnavailable, clip_metrics
from .config import (
    CLIPS_CSV,
    RUNS_CSV,
    VIDEO_DIR,
    ConfigError,
    ensure_dirs,
    load_cameras,
    load_dotenv,
)
from .gui import LiveMonitor, PostRunDialog, RunForm
from .metadata import extract_video_metadata, write_sidecar
from .recorder import read_camera_exposure, start_recordings
from .schema import (
    CLIP_COLUMNS,
    RUN_COLUMNS,
    Defaults,
    append_row,
    next_run_id,
    read_last_run,
    recent_descriptions,
)


def print_sync_marker(run_id, started_at):
    """Announce the run so independently-recording game cameras can be matched.

    Point a game camera at the screen at the start of a session and the run id
    and wall-clock time are baked into its footage.
    """
    banner = f"  {run_id}   {started_at.strftime('%Y-%m-%d %H:%M:%S')}  "
    print("\n" + "=" * len(banner))
    print(banner)
    print("=" * len(banner) + "\n")


def run_recordings(network, duration, run_id, timestamp_str, title):
    """Record every network camera, showing a live view while they roll.

    The preview images live in a temp directory that is removed afterwards --
    they are a viewfinder, not data.
    """
    cameras = [camera for camera, _ in network]
    preview_dir = Path(tempfile.mkdtemp(prefix="axisvideo-preview-"))

    try:
        threads, results, preview_paths = start_recordings(
            cameras, duration, VIDEO_DIR, run_id, timestamp_str, title, preview_dir
        )

        if preview_paths:
            LiveMonitor(
                cameras=[c for c in cameras if c.name in preview_paths],
                preview_paths=preview_paths,
                duration=duration,
                is_running=lambda: any(thread.is_alive() for thread in threads),
            ).show()

        for thread in threads:
            thread.join()
    finally:
        shutil.rmtree(preview_dir, ignore_errors=True)

    return {camera.name: result for camera, result in zip(cameras, results)}


def build_clip_row(run_id, camera, form_row, result):
    """Assemble one clips.csv row from the form, the recording and the file."""
    row = {
        "run_id": run_id,
        "camera": camera.name,
        "camera_type": camera.type,
        "ortho_preset": form_row.get("ortho_preset", ""),
        "pitch": form_row.get("pitch", ""),
        "yaw": form_row.get("yaw", ""),
        "glare": form_row.get("glare", ""),
        "glare_on_lens": form_row.get("glare_on_lens", False),
        "lens_droplets": False,
        "clock_offset_s": form_row.get("clock_offset_s", ""),
    }

    preview = form_row.get("preview_metrics") or {}
    if preview:
        row["preview_luma_mean"] = preview.get("luma_mean")
        row["preview_clipped_highlight_pct"] = preview.get("clipped_highlight_pct")

    if camera.type == "game":
        row["status"] = "manual"
        row["file_name"] = ""
        return row

    if result is None or not result.success:
        row["status"] = "failed"
        row["file_name"] = result.output_file.name if result and result.output_file else ""
        row["error"] = result.error if result else "not attempted"
        return row

    row["status"] = "ok"
    row["file_name"] = result.output_file.name
    row.update(extract_video_metadata(result.output_file))

    try:
        measured = clip_metrics(result.output_file, camera.roi_box())
        measured.pop("_frames_sampled", None)
        row.update(measured)
    except (BrightnessUnavailable, OSError) as exc:
        row["error"] = f"brightness: {exc}"

    row["camera_exposure"] = read_camera_exposure(camera)
    return row


def main():
    load_dotenv()
    ensure_dirs()

    try:
        cameras = load_cameras()
    except ConfigError as exc:
        sys.exit(f"Camera configuration error: {exc}")

    defaults = Defaults()
    run_id = next_run_id(RUNS_CSV)

    form = RunForm(
        cameras=cameras,
        defaults=defaults,
        run_id=run_id,
        recent_descriptions=recent_descriptions(RUNS_CSV),
        last_run=read_last_run(RUNS_CSV),
    )
    choice = form.show()
    if choice is None:
        print("Cancelled. Nothing recorded.")
        return

    run = choice["run"]
    selected = choice["cameras"]
    duration = run["duration_s"]

    started_at = datetime.now()
    timestamp_str = started_at.strftime("%Y%m%d_%H%M%S")
    title = f"{run_id} {started_at.strftime('%Y-%m-%d %H:%M:%S')}"

    network = [(cam, row) for cam, row in selected if cam.is_network]
    manual = [(cam, row) for cam, row in selected if not cam.is_network]

    print_sync_marker(run_id, started_at)
    if manual:
        print("Manual cameras logged for this run: " + ", ".join(c.name for c, _ in manual))

    results_by_camera = {}
    if network:
        print(f"Recording {len(network)} camera(s) concurrently for {duration}s…")
        results_by_camera = run_recordings(
            network, duration, run_id, timestamp_str, title
        )
        for camera, _ in network:
            result = results_by_camera[camera.name]
            if result.success:
                print(f"  ok      {camera.name} -> {result.output_file.name}")
            else:
                print(f"  FAILED  {camera.name}: {result.error}")
    else:
        print("No network cameras selected — logging manual cameras only.")

    print("Measuring brightness…")
    clip_rows = [
        build_clip_row(run_id, camera, row, results_by_camera.get(camera.name))
        for camera, row in selected
    ]

    review = PostRunDialog(
        run_id=run_id,
        clip_rows=clip_rows,
        description=run.get("description", ""),
        run_quality=run.get("run_quality", "good"),
    ).show()

    if review is None or review.get("action") == "discard":
        removed = 0
        for row in clip_rows:
            if row.get("status") == "ok" and row.get("file_name"):
                path = Path(VIDEO_DIR) / row["file_name"]
                path.unlink(missing_ok=True)
                removed += 1
        print(f"Run deleted. {removed} file(s) removed, no metadata written.")
        return

    run["run_quality"] = review["run_quality"]
    run["description"] = review["description"]
    for row in clip_rows:
        if row["camera"] in review["glare"]:
            row["glare"] = review["glare"][row["camera"]]

    run_row = {
        "run_id": run_id,
        "timestamp_start": started_at.isoformat(sep=" ", timespec="seconds"),
        **{key: value for key, value in run.items()},
    }

    append_row(RUNS_CSV, run_row, RUN_COLUMNS)
    for row in clip_rows:
        append_row(CLIPS_CSV, row, CLIP_COLUMNS)
        if row.get("status") == "ok" and row.get("file_name"):
            write_sidecar(Path(VIDEO_DIR) / row["file_name"], run_row, row)

    defaults.update_from_run(run_row, [
        {**row, "enabled": True} for row in clip_rows
    ])

    stored = sum(1 for row in clip_rows if row.get("status") == "ok")
    print(f"\nSaved {run_id}: {stored} clip(s) recorded, {len(clip_rows)} row(s) logged.")
    print(f"  {RUNS_CSV}")
    print(f"  {CLIPS_CSV}")


if __name__ == "__main__":
    main()

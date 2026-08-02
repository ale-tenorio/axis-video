"""RTSP preview grabbing, concurrent recording, and camera state readout."""

import base64
import json
import os
import subprocess
import tempfile
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from .config import ConfigError


def ffmpeg_path():
    return os.environ.get("FFMPEG_PATH") or os.environ.get("FFMPEG-IVyTools") or "ffmpeg"


# Windows: keep the console window from flashing for each subprocess.
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


@dataclass
class RecordResult:
    camera: object
    output_file: Path = None
    success: bool = False
    error: str = ""
    metrics: dict = field(default_factory=dict)


def grab_preview(camera, timeout=20):
    """Capture a single still from a network camera.

    Returns a BGR frame, or raises RuntimeError with the ffmpeg tail on failure.
    Used before recording so framing and glare can be judged without spending a
    full run on a misaimed or dead camera.
    """
    import cv2  # local import: preview is optional if opencv is absent

    url = camera.resolved_url()
    handle, temp_path = tempfile.mkstemp(suffix=".png")
    os.close(handle)

    try:
        result = subprocess.run(
            [
                ffmpeg_path(),
                "-rtsp_transport", "tcp",
                "-i", url,
                "-frames:v", "1",
                "-y", temp_path,
            ],
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=_NO_WINDOW,
        )
        if result.returncode != 0:
            raise RuntimeError(_tail(result.stderr))

        frame = cv2.imread(temp_path)
        if frame is None:
            raise RuntimeError("ffmpeg produced no readable frame")
        return frame
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"timed out after {timeout}s ({camera.safe_url()})")
    except FileNotFoundError:
        raise RuntimeError(
            "ffmpeg not found. Add it to PATH or set FFMPEG_PATH in .env."
        )
    finally:
        Path(temp_path).unlink(missing_ok=True)


def build_command(camera, output_file, duration, title, preview_path=None):
    """ffmpeg invocation for one camera.

    With `preview_path`, a second output writes a single small PNG that is
    overwritten a few times a second. Deliberately a file rather than a pipe:
    a pipe the GUI drained too slowly would apply backpressure and stall the
    recording, whereas a file the GUI simply polls cannot.
    """
    command = [
        ffmpeg_path(),
        "-y",
        "-rtsp_transport", "tcp",
        "-i", camera.resolved_url(),
        # --- output 1: the recording ---
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-crf", str(camera.crf if camera.crf is not None else 18),
        "-t", str(duration),
        "-metadata", f"title={title}",
        "-flags", "+global_header",
    ]
    # force_fps reproduces the pre-2026 behaviour. Leaving it null keeps the
    # camera's native rate, which is what you want if the source is not 60 fps.
    if camera.force_fps:
        command += ["-r", str(camera.force_fps), "-fps_mode", "cfr"]
    command += [str(output_file)]

    if preview_path:
        # --- output 2: the live view ---
        # fps= drops frames before scale=, so only a couple of frames a second
        # are ever resized or encoded.
        command += [
            "-map", "0:v:0",
            "-t", str(duration),
            "-filter:v", f"fps={camera.preview_fps},scale={camera.preview_width}:-2",
            "-f", "image2",
            "-update", "1",
            str(preview_path),
        ]

    return command


def record_stream(camera, output_file, duration, title, preview_path=None):
    """Record `duration` seconds from one camera. Returns RecordResult.

    If the run fails while a live preview was attached, it is retried once
    without the preview. Showing the operator a picture must never be the
    reason a run is lost.
    """
    result = RecordResult(camera=camera, output_file=Path(output_file))

    try:
        camera.resolved_url()
    except ConfigError as exc:
        result.error = str(exc)
        return result

    for attempt_preview in ([preview_path, None] if preview_path else [None]):
        command = build_command(camera, output_file, duration, title, attempt_preview)
        try:
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=duration + 60,
                creationflags=_NO_WINDOW,
            )
            if completed.returncode != 0:
                result.error = _tail(completed.stderr)
            elif not Path(output_file).exists() or Path(output_file).stat().st_size == 0:
                result.error = "ffmpeg exited cleanly but produced no data"
            else:
                result.success = True
                result.error = ""
                return result
        except subprocess.TimeoutExpired:
            result.error = f"recording exceeded {duration + 60}s and was killed"
        except FileNotFoundError:
            result.error = "ffmpeg not found. Add it to PATH or set FFMPEG_PATH in .env."
            return result

        if attempt_preview is not None:
            print(
                f"  note    {camera.name}: live preview failed, retrying without it "
                f"({result.error[:80]})"
            )

    return result


def start_recordings(
    cameras, duration, output_folder, run_id, timestamp_str, title, preview_dir=None
):
    """Launch every camera simultaneously and return without waiting.

    Returns (threads, results, preview_paths). `results` is filled in as each
    thread finishes; join the threads before reading it. Not waiting here is
    what lets the live-view window run on the main thread while recording.
    """
    output_folder = Path(output_folder)
    output_folder.mkdir(parents=True, exist_ok=True)

    results = [None] * len(cameras)
    preview_paths = {}
    threads = []

    def worker(position, camera, preview_path):
        name = f"{run_id}_{timestamp_str}_{camera.name}.mp4"
        results[position] = record_stream(
            camera, output_folder / name, duration, title, preview_path
        )

    for position, camera in enumerate(cameras):
        preview_path = None
        if preview_dir and camera.live_preview:
            preview_path = Path(preview_dir) / f"{position}_{camera.name}.png"
            preview_paths[camera.name] = preview_path
        thread = threading.Thread(
            target=worker, args=(position, camera, preview_path), daemon=True
        )
        threads.append(thread)

    for thread in threads:
        thread.start()

    return threads, results, preview_paths


def read_camera_exposure(camera, timeout=4):
    """Best-effort read of an Axis camera's exposure settings over VAPIX.

    Brightness numbers are only comparable between runs if you know whether the
    camera was auto-adjusting, so this is logged alongside them. Any failure is
    swallowed -- exposure telemetry must never block a recording.
    """
    host = getattr(camera, "vapix_host", None)
    if not host:
        return ""

    password = os.environ.get(camera.password_env, "") if camera.password_env else ""
    if not password:
        return ""

    url = f"http://{host}/axis-cgi/param.cgi?action=list&group=ImageSource"
    request = urllib.request.Request(url)
    token = base64.b64encode(f"{camera.user}:{password}".encode()).decode()
    request.add_header("Authorization", f"Basic {token}")

    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, OSError, TimeoutError):
        return ""

    interesting = ("exposure", "gain", "shutter", "iris", "whitebalance")
    settings = {}
    for line in body.splitlines():
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        short = key.rsplit(".", 1)[-1]
        if any(word in short.lower() for word in interesting):
            settings[short] = value.strip()

    return json.dumps(settings, separators=(",", ":")) if settings else ""


def _tail(text, limit=300):
    """Last few hundred characters of ffmpeg stderr -- where the real error is."""
    return (text or "").strip()[-limit:]

"""Technical metadata extraction and per-clip sidecar files."""

import json
from pathlib import Path


def extract_video_metadata(video_path):
    """Read container and video-track metadata from a recorded file.

    Returns a dict of the clips.csv technical columns. Missing values come back
    blank rather than raising, so a slightly odd file never loses its whole row.
    """
    try:
        from pymediainfo import MediaInfo
    except ImportError:
        return {}

    try:
        media_info = MediaInfo.parse(str(video_path))
    except Exception:
        return {}

    metadata = {}
    for track in media_info.tracks:
        if track.track_type == "General":
            if track.file_size is not None:
                metadata["file_size_KB"] = round(track.file_size / 1024, 2)
            metadata["overall_bit_rate_bps"] = track.overall_bit_rate
        elif track.track_type == "Video":
            metadata["video_codec"] = track.internet_media_type
            metadata["width"] = track.width
            metadata["height"] = track.height
            metadata["fps"] = track.frame_rate
            metadata["duration_ms"] = track.duration

    return {k: v for k, v in metadata.items() if v is not None}


def write_sidecar(video_path, run_row, clip_row):
    """Write <clip>.json next to the video.

    A clip stays self-describing even if the CSVs are lost, moved, or a file is
    handed to someone else on its own.
    """
    sidecar = Path(video_path).with_suffix(".json")
    payload = {"run": run_row, "clip": clip_row}
    try:
        sidecar.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    except OSError:
        pass  # never let a sidecar failure lose the CSV row
    return sidecar

"""Image brightness and glare measurement.

Replaces the physical 18% gray card workflow. Two entry points share one
implementation so preview and recorded-clip numbers are directly comparable:

    frame_metrics(frame)   -- a single still, used on the pre-record preview
    clip_metrics(path)     -- sampled frames across a recorded clip

`clipped_highlight_pct` is the metric that matters most: specular sun glare is
precisely a cluster of blown-out pixels, so it turns the old free-text
"heavy sunglare" notes into a sortable number.

Caveat worth remembering when interpreting the output: with camera
auto-exposure enabled, luma_mean is close to constant by construction, because
the camera compensates for exactly the thing being measured. Lock exposure, or
read clips.csv's camera_exposure column alongside these values.
"""

try:
    import cv2
    import numpy as np
except ImportError:  # pragma: no cover - environment without opencv
    cv2 = None
    np = None

# A pixel at or above this 8-bit luma is treated as blown out.
HIGHLIGHT_LEVEL = 250
SHADOW_LEVEL = 5

METRIC_FIELDS = [
    "luma_mean",
    "luma_std",
    "luma_p05",
    "luma_p95",
    "clipped_highlight_pct",
    "clipped_shadow_pct",
    "chroma_u_mean",
    "chroma_v_mean",
]


class BrightnessUnavailable(Exception):
    """Raised when OpenCV is not installed."""


def _require_cv2():
    if cv2 is None:
        raise BrightnessUnavailable(
            "opencv-python and numpy are required for brightness measurement. "
            "Install with: pip install -r requirements.txt"
        )


def _crop(frame, roi):
    """Apply an (x, y, w, h) ROI, clamped to the frame. None means full frame."""
    if not roi:
        return frame
    x, y, w, h = roi
    height, width = frame.shape[:2]
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(width, x + w), min(height, y + h)
    if x1 <= x0 or y1 <= y0:
        return frame
    return frame[y0:y1, x0:x1]


def frame_metrics(frame, roi=None):
    """Brightness and chroma statistics for one BGR frame."""
    _require_cv2()
    region = _crop(frame, roi)

    ycrcb = cv2.cvtColor(region, cv2.COLOR_BGR2YCrCb)
    luma = ycrcb[:, :, 0]
    chroma_v = ycrcb[:, :, 1]  # Cr
    chroma_u = ycrcb[:, :, 2]  # Cb

    p05, p95 = np.percentile(luma, [5, 95])
    total = luma.size

    return {
        "luma_mean": float(luma.mean()),
        "luma_std": float(luma.std()),
        "luma_p05": float(p05),
        "luma_p95": float(p95),
        "clipped_highlight_pct": float((luma >= HIGHLIGHT_LEVEL).sum()) * 100.0 / total,
        "clipped_shadow_pct": float((luma <= SHADOW_LEVEL).sum()) * 100.0 / total,
        "chroma_u_mean": float(chroma_u.mean()),
        "chroma_v_mean": float(chroma_v.mean()),
    }


def clip_metrics(video_path, roi=None, samples=120):
    """Aggregate brightness across a recorded clip.

    Samples up to `samples` frames spread over the file. Frames between samples
    are skipped with grab(), which decodes far less than a full read, so a 60 s
    1080p clip measures in a couple of seconds.

    Adds `luma_drift`: the standard deviation of per-frame mean luma, which
    catches light that changed part-way through a run.
    """
    _require_cv2()

    capture = cv2.VideoCapture(str(video_path))
    if not capture.isOpened():
        raise BrightnessUnavailable(f"Could not open {video_path} for measurement.")

    try:
        total = int(capture.get(cv2.CAP_PROP_FRAME_COUNT)) or 0
        step = max(1, total // samples) if total > 0 else 1

        per_frame, index = [], 0
        while True:
            if not capture.grab():
                break
            if index % step == 0:
                ok, frame = capture.retrieve()
                if ok and frame is not None:
                    per_frame.append(frame_metrics(frame, roi))
            index += 1
    finally:
        capture.release()

    if not per_frame:
        return {}

    aggregated = {
        field: sum(m[field] for m in per_frame) / len(per_frame)
        for field in METRIC_FIELDS
    }
    means = [m["luma_mean"] for m in per_frame]
    aggregated["luma_drift"] = float(np.std(means)) if len(means) > 1 else 0.0
    aggregated["_frames_sampled"] = len(per_frame)
    return aggregated


def format_summary(metrics):
    """One-line readout for the form, e.g. 'luma 187  clip 3.1%'."""
    if not metrics:
        return "no reading"
    return (
        f"luma {metrics['luma_mean']:5.1f}   "
        f"clip {metrics['clipped_highlight_pct']:4.1f}%"
    )

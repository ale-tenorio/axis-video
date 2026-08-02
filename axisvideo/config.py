"""Project paths, camera registry and credential loading."""

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

VIDEO_DIR = PROJECT_ROOT / "videos"
RUNS_CSV = VIDEO_DIR / "runs.csv"
CLIPS_CSV = VIDEO_DIR / "clips.csv"
DEFAULTS_JSON = VIDEO_DIR / "defaults.json"

CAMERAS_JSON = PROJECT_ROOT / "cameras.json"
DOTENV = PROJECT_ROOT / ".env"


class ConfigError(Exception):
    """Raised when the camera registry or credentials are unusable."""


def load_dotenv(path=DOTENV):
    """Load KEY=VALUE pairs from a .env file into os.environ.

    Existing environment variables win, so you can override a .env entry from
    the shell. Missing file is not an error.
    """
    if not Path(path).exists():
        return

    for raw in Path(path).read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


@dataclass
class Camera:
    name: str
    type: str = "network"
    rtsp_url: str = ""
    user: str = "root"
    password_env: str = ""
    vapix_host: str = None
    force_fps: int = None
    crf: int = 18
    roi: list = None
    notes: str = ""
    # Live view during recording. The preview is a second output of the same
    # ffmpeg process, so it costs no extra camera connection or network stream.
    live_preview: bool = True
    preview_fps: int = 2
    preview_width: int = 480
    extra: dict = field(default_factory=dict)

    @property
    def is_network(self):
        return self.type == "network"

    def resolved_url(self):
        """Fill credentials into the RTSP template.

        Raises ConfigError rather than letting ffmpeg fail with an opaque 401.
        """
        if not self.is_network:
            raise ConfigError(f"{self.name} is a {self.type} camera and has no RTSP URL.")

        password = os.environ.get(self.password_env, "") if self.password_env else ""
        if "{password}" in self.rtsp_url and not password:
            raise ConfigError(
                f"No password for {self.name}. Set {self.password_env} in .env "
                f"(see .env.example) or in your environment."
            )
        return self.rtsp_url.format(user=self.user, password=password)

    def safe_url(self):
        """RTSP URL with the password masked, for logs and error messages."""
        if not self.is_network:
            return ""
        return self.rtsp_url.format(user=self.user, password="***")

    def roi_box(self):
        """ROI as (x, y, w, h) or None for full frame."""
        if not self.roi or len(self.roi) != 4:
            return None
        return tuple(int(v) for v in self.roi)


def load_cameras(path=CAMERAS_JSON):
    """Read the camera registry. Returns a list of Camera."""
    if not Path(path).exists():
        raise ConfigError(f"Camera registry not found: {path}")

    data = json.loads(Path(path).read_text(encoding="utf-8"))
    entries = data.get("cameras", [])
    if not entries:
        raise ConfigError(f"No cameras defined in {path}")

    known = {f.name for f in Camera.__dataclass_fields__.values()}
    cameras = []
    for entry in entries:
        kwargs = {k: v for k, v in entry.items() if k in known and k != "extra"}
        kwargs["extra"] = {k: v for k, v in entry.items() if k not in known}
        cameras.append(Camera(**kwargs))
    return cameras


def ensure_dirs():
    VIDEO_DIR.mkdir(parents=True, exist_ok=True)

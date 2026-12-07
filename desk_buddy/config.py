from __future__ import annotations

import json
import os
import secrets
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Any

HOME = Path(os.environ.get("DESK_BUDDY_HOME", Path.home() / ".desk_buddy"))
SETTINGS_FILE = "settings.json"
CALIBRATION_FILE = "calibration.json"
ENROLLMENT_FILE = "study.json"
SECRET_FILE = "secret_key"

# server-wide, so not in Settings (any visitor can change those)
OLLAMA_HOST = os.environ.get("OLLAMA_HOST", "http://localhost:11434")
MODEL = os.environ.get("DESK_BUDDY_MODEL", "laya")

SENSITIVITIES = ("low", "medium", "high")


@dataclass
class Settings:
    slouch_delay_s: float = 20.0
    phone_delay_s: float = 30.0
    alert_cooldown_s: float = 120.0
    # good readings shorter than this don't end an episode
    grace_s: float = 3.0
    sensitivity: str = "medium"
    detect_phone: bool = True
    notify_desktop: bool = True
    notify_sound: bool = True
    sound_name: str = "Chime"

    def update(self, changes: dict[str, Any]) -> None:
        """Partial update; each value is coerced to its field's type."""
        types = {f.name: type(getattr(self, f.name)) for f in fields(self)}
        for key, value in changes.items():
            if key not in types:
                raise ValueError(f"unknown setting {key!r}")
            kind = types[key]
            if kind is bool:
                value = value if isinstance(value, bool) else str(value).lower() in ("1", "true", "on", "yes")
            else:
                value = kind(value)
            if key == "sensitivity" and value not in SENSITIVITIES:
                raise ValueError(f"sensitivity must be one of {', '.join(SENSITIVITIES)}")
            if kind in (int, float) and value < 0:
                raise ValueError(f"{key} can't be negative")
            setattr(self, key, value)


def user_dir(session_id: str) -> Path:
    return HOME / "users" / session_id


def study_dir() -> Path:
    return HOME / "study"


MIN_RESEARCH_KEY_LEN = 16


def research_key() -> str | None:
    """None when the research tools are off. Env only, so no visitor can set it."""
    key = os.environ.get("DESK_BUDDY_RESEARCH_KEY") or None
    if key is not None and len(key) < MIN_RESEARCH_KEY_LEN:
        raise ValueError(f"DESK_BUDDY_RESEARCH_KEY must be at least {MIN_RESEARCH_KEY_LEN} characters")
    return key


def load_secret_key() -> str:
    """Kept on disk so session cookies survive a restart."""
    path = HOME / SECRET_FILE
    if path.exists():
        return path.read_text()
    HOME.mkdir(parents=True, exist_ok=True)
    tmp = HOME / (SECRET_FILE + ".tmp")
    tmp.touch(mode=0o600)
    key = secrets.token_hex(32)
    tmp.write_text(key)
    tmp.replace(path)
    return key


def read_json(folder: Path, name: str) -> dict | None:
    """None if missing or unreadable."""
    try:
        return json.loads((folder / name).read_text())
    except (FileNotFoundError, ValueError):
        return None


def write_json(folder: Path, name: str, data: dict) -> None:
    """Atomic: a crash never leaves half a file."""
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / (name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2))
    tmp.replace(folder / name)


def load_settings(home: Path) -> Settings:
    s = Settings()
    saved = read_json(home, SETTINGS_FILE) or {}
    known = {f.name for f in fields(s)}
    try:
        s.update({k: v for k, v in saved.items() if k in known})
    except (TypeError, ValueError):
        s = Settings()
    return s


def save_settings(s: Settings, home: Path) -> None:
    write_json(home, SETTINGS_FILE, asdict(s))


def load_calibration(home: Path) -> dict | None:
    return read_json(home, CALIBRATION_FILE)


def save_calibration(data: dict, home: Path) -> None:
    write_json(home, CALIBRATION_FILE, data)


def load_enrollment(home: Path) -> dict:
    """{participant, visit, block}, or {} if this browser isn't in the study."""
    return read_json(home, ENROLLMENT_FILE) or {}


def save_enrollment(data: dict, home: Path) -> None:
    write_json(home, ENROLLMENT_FILE, data)

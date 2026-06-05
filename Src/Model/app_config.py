from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path

from Src.Model.license_guard import APP_STORAGE_DIR


SETTINGS_FILE_NAME = "settings.json"


@dataclass
class AppSettings:
    theme_mode: str = "light"
    font_scale: float = 1.0
    skip_welcome: bool = False
    last_update_check: str | None = None


def get_settings_path() -> Path:
    appdata = os.environ.get("APPDATA")
    if appdata:
        base = Path(appdata) / APP_STORAGE_DIR
    else:
        base = Path.home() / f".{APP_STORAGE_DIR.casefold()}"
    return base / SETTINGS_FILE_NAME


def load_settings() -> AppSettings:
    path = get_settings_path()
    if not path.is_file():
        return AppSettings()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return AppSettings(
            theme_mode=str(raw.get("theme_mode") or "light"),
            font_scale=float(raw.get("font_scale") or 1.0),
            skip_welcome=bool(raw.get("skip_welcome")),
            last_update_check=raw.get("last_update_check"),
        )
    except Exception:
        return AppSettings()


def save_settings(settings: AppSettings) -> None:
    path = get_settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(asdict(settings), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

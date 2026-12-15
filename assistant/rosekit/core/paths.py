"""Where Rose keeps her settings, secrets and data on each system.

Rose 1.x keeps the feature kit apart from her own files: ~/.config/rose/kit and
~/.local/share/rose/kit on Linux, %APPDATA%\\Rose\\kit on Windows.
Windows uses %APPDATA%\\Rose for settings and %LOCALAPPDATA%\\Rose for data.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

IS_WINDOWS = sys.platform.startswith("win")
IS_LINUX = sys.platform.startswith("linux")
IS_MAC = sys.platform == "darwin"


def _env_path(name: str) -> Path | None:
    value = os.environ.get(name)
    return Path(value) if value else None


def config_dir() -> Path:
    override = _env_path("ROSE_KIT_CONFIG_DIR")
    if override:
        return override
    if IS_WINDOWS:
        base = _env_path("APPDATA") or Path.home() / "AppData" / "Roaming"
        return base / "Rose" / "kit"
    base = _env_path("XDG_CONFIG_HOME") or Path.home() / ".config"
    return base / "rose" / "kit"


def data_dir() -> Path:
    override = _env_path("ROSE_KIT_DATA_DIR")
    if override:
        return override
    if IS_WINDOWS:
        base = _env_path("LOCALAPPDATA") or Path.home() / "AppData" / "Local"
        return base / "Rose" / "kit"
    base = _env_path("XDG_DATA_HOME") or Path.home() / ".local" / "share"
    return base / "rose" / "kit"


def cache_dir() -> Path:
    if IS_WINDOWS:
        return data_dir() / "cache"
    base = _env_path("XDG_CACHE_HOME") or Path.home() / ".cache"
    return base / "rose" / "kit"


def settings_file() -> Path:
    return config_dir() / "settings.toml"


def secrets_file() -> Path:
    return config_dir() / "secrets.env"


def skills_dir() -> Path:
    return config_dir() / "skills"


def ensure_dirs() -> None:
    for d in (config_dir(), data_dir(), cache_dir(), skills_dir()):
        d.mkdir(parents=True, exist_ok=True)
    if not IS_WINDOWS:
        # Settings and secrets are readable only by the owner.
        try:
            os.chmod(config_dir(), 0o700)
        except OSError:
            pass

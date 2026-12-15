"""Where Rose keeps things, and her settings.

Settings live in ``rose.toml`` in Rose's config folder (all optional). The
Gemini key never lives here: see ``secrets.py``.
"""

from __future__ import annotations

import os
import sys
import tomllib
from pathlib import Path
from typing import Any


def config_dir() -> Path:
    if os.environ.get("ROSE_CONFIG_DIR"):
        return Path(os.environ["ROSE_CONFIG_DIR"])
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA", Path.home())) / "rose"
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "rose"


def data_dir() -> Path:
    if os.environ.get("ROSE_DATA_DIR"):
        return Path(os.environ["ROSE_DATA_DIR"])
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "rose"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "rose"


DEFAULTS: dict[str, Any] = {
    "owner_name": "",            # what Rose calls you
    "wake_word": "rose",
    "follow_up_seconds": 8.0,    # after Rose answers, talk again without saying her name
    "stt_model": "base.en",      # English-only Whisper model: tiny.en, base.en, small.en
    "stt_device": "cpu",         # cpu works everywhere; cuda only with NVIDIA's CUDA libraries installed
    "mic_device": "",            # empty = system default; or a name/number from `rose devices`
    "mic_sensitivity": 1.0,      # raise to 1.5 if Rose misses quiet speech, lower if she hears noise
    "gemini_model": "gemini-3.5-flash-lite",  # if Google refuses it, Rose picks a working one
    "think": False,              # True lets Gemini think longer before answering (slower)
    "speak": True,
    "voice": "en_US-lessac-medium",  # Rose's Piper voice; `rose voice --list` shows the others
    "piper_voice": "",           # or the path to any Piper .onnx voice file (overrides voice)
    "speech_rate": 1.0,          # 1.0 normal; 1.1 a little faster, 0.9 a little slower
    "ui": True,
    "ui_port": 8770,
}


def settings_file() -> Path:
    return config_dir() / "rose.toml"


def load_settings(path: Path | None = None) -> dict[str, Any]:
    """Defaults, overlaid with rose.toml. Unknown keys and wrong types are ignored with a note."""
    out = dict(DEFAULTS)
    path = path or settings_file()
    if not path.exists():
        if os.environ.get("ROSE_MODEL"):
            out["gemini_model"] = os.environ["ROSE_MODEL"]
        return out
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        print(f"Rose: couldn't read {path} ({exc}); using defaults.", file=sys.stderr)
        return out
    for key, value in raw.items():
        if key not in DEFAULTS:
            print(f"Rose: ignoring unknown setting {key!r} in {path.name}.", file=sys.stderr)
            continue
        want = type(DEFAULTS[key])
        if want is float and isinstance(value, int) and not isinstance(value, bool):
            value = float(value)
        if not isinstance(value, want) or (want is int and isinstance(value, bool)):
            print(f"Rose: setting {key!r} should be {want.__name__}; keeping the default.", file=sys.stderr)
            continue
        out[key] = value
    if os.environ.get("ROSE_MODEL"):
        out["gemini_model"] = os.environ["ROSE_MODEL"]
    return out

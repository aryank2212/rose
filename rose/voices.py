"""Rose's natural voices: Piper neural voices that run on this laptop.

Nothing Rose says is sent anywhere to be spoken. The voice file (about 60 MB) is
downloaded once from the Piper project's voice library and then works offline.
"""

from __future__ import annotations

import importlib
import logging
import re
from pathlib import Path
from types import ModuleType

from .config import data_dir

log = logging.getLogger("rose.voices")

DEFAULT_VOICE = "en_US-lessac-medium"

# English voices only, as Rose speaks only English. Name: what it sounds like.
VOICES: dict[str, str] = {
    "en_US-lessac-medium": "warm American woman (default)",
    "en_US-lessac-high": "the same voice, a little clearer, slower to start",
    "en_US-amy-medium": "bright American woman",
    "en_US-hfc_female-medium": "calm American woman",
    "en_GB-jenny_dioco-medium": "soft British woman",
    "en_GB-alba-medium": "Scottish woman",
    "en_US-ryan-medium": "American man",
    "en_GB-alan-medium": "British man",
}

_NAME = re.compile(r"^en_(US|GB)-[a-z0-9_]+-(x_low|low|medium|high)$")


def piper() -> ModuleType | None:
    """The Piper package, under its new name or its old one, or None if it isn't installed."""
    for name in ("piper_tts", "piper"):
        try:
            mod = importlib.import_module(name)
        except Exception:  # noqa: BLE001 - a broken install counts as missing
            continue
        if hasattr(mod, "PiperVoice"):
            return mod
    return None


def voices_dir() -> Path:
    return data_dir() / "voices"


def voice_file(name: str) -> Path:
    return voices_dir() / f"{name}.onnx"


def resolve(settings: dict) -> Path | None:
    """The .onnx file to speak with: piper_voice if set, else the named voice if it's downloaded."""
    if settings.get("piper_voice"):
        p = Path(settings["piper_voice"]).expanduser()
        return p if p.exists() else None
    p = voice_file(settings.get("voice") or DEFAULT_VOICE)
    return p if p.exists() and Path(str(p) + ".json").exists() else None


def valid_name(name: str) -> bool:
    return bool(_NAME.match(name))


def download(name: str) -> tuple[str, Path]:
    """Fetch a voice into Rose's voices folder and check that it loads. Returns (name, file)."""
    if not valid_name(name):
        raise ValueError(f"{name!r} isn't an English Piper voice name like {DEFAULT_VOICE}.")
    mod = piper()
    if mod is None:
        raise RuntimeError("Piper isn't installed. Reinstall Rose with install/install.sh.")
    dl = importlib.import_module(mod.__name__ + ".download_voices")
    folder = voices_dir()
    folder.mkdir(parents=True, exist_ok=True)
    name = dl.download_voice(name, folder) or name  # Piper may hand back a voice's new name
    path = voice_file(name)
    try:
        mod.PiperVoice.load(path)
    except Exception as exc:  # noqa: BLE001
        for f in (path, Path(str(path) + ".json")):
            f.unlink(missing_ok=True)
        raise RuntimeError(f"The {name} voice downloaded but won't load ({exc}). Try again.") from None
    return name, path


def set_voice_setting(name: str, settings_path: Path) -> None:
    """Write voice = "<name>" into rose.toml, keeping every other line."""
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    lines = settings_path.read_text(encoding="utf-8").splitlines() if settings_path.exists() else []
    lines = [ln for ln in lines if not re.match(r"\s*voice\s*=", ln)]
    lines.insert(0, f'voice = "{name}"')
    settings_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

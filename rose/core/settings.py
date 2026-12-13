"""One typed settings file for all of Rose.

Settings live in ``settings.toml`` (see ``config.example.toml``). Every value
is checked when it is loaded, so a typo gives a clear message instead of odd
behaviour later.

Owner-only switches (the auto-texter, the webcam and the reply style) sit in
the ``[owner_only]`` section. They can be changed in exactly two ways: by
editing the file yourself, or in Rose's settings window. Code paths that act
on voice commands, incoming messages or AI tool calls cannot change them:
``Settings.set`` refuses those keys unless it is handed the ``OwnerPass`` that
only the settings window creates.
"""

from __future__ import annotations

import copy
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import paths


class SettingsError(ValueError):
    """A setting is missing, misspelt or has the wrong kind of value."""


class OwnerOnlyError(PermissionError):
    """Something other than the owner tried to change an owner-only switch."""


# ---------------------------------------------------------------------------
# Schema: section -> key -> (type, default, help)
# ---------------------------------------------------------------------------

SCHEMA: dict[str, dict[str, tuple[type | tuple[type, ...], Any, str]]] = {
    "owner": {
        "name": (str, "Aryan", "What Rose calls you."),
    },
    "voice": {
        "wake_word": (str, "rose", "The word that wakes Rose."),
        "stt_model": (str, "base.en", "English-only Whisper model (tiny.en, base.en, small.en)."),
        "tts_voice": (str, "en_US-amy-medium", "English Piper voice."),
        "follow_up_seconds": ((int, float), 8.0, "How long Rose keeps listening after answering."),
        "barge_in": (bool, True, "Stop speaking when you start talking."),
        "silence_fallback_seconds": ((int, float), 2.0, "Seconds before the backup voice reads a reply aloud."),
        "speaker_check": (bool, True, "Only obey your enrolled voice."),
        "speaker_threshold": ((int, float), 0.72, "How close a voice must be to yours (0 to 1)."),
        "mic_device": ((str, int), "", "Microphone name or index. Empty means the system default."),
        "speaker_device": ((str, int), "", "Speaker name or index. Empty means the system default."),
        "mute_phrase": (str, "mute yourself", "Phrase that mutes Rose."),
        "unmute_phrase": (str, "wake up", "Phrase that unmutes Rose."),
    },
    "brain": {
        "provider": (str, "gemini", "gemini or ollama."),
        "gemini_model": (str, "gemini-2.5-flash", "Gemini model for conversation."),
        "ollama_model": (str, "qwen2.5:7b", "Local model when provider is ollama."),
        "ollama_url": (str, "http://127.0.0.1:11434", "Ollama address."),
        "temperature": ((int, float), 0.6, "Creativity of replies."),
    },
    "messaging": {
        "gowa_url": (str, "http://127.0.0.1:3000", "Your GOWA WhatsApp bridge."),
        "whatsapp_web_backup": (bool, True, "Use WhatsApp Web in Chrome if GOWA fails."),
        "bridge_port": (int, 8766, "Port the Rose browser extension connects to."),
        "instagram_enabled": (bool, True, "Use the Instagram messaging API."),
        "instagram_api_version": (str, "v21.0", "Instagram Graph API version."),
        "important_contacts": (list, [], "People whose messages come first."),
        "country_code": (str, "91", "Added to WhatsApp numbers written without one."),
    },
    "owner_only": {
        "auto_texter": (bool, False, "Let Rose reply to messages on her own. Owner-only."),
        "auto_texter_contacts": (list, [], "Who the auto-texter may answer. Empty means nobody."),
        "webcam": (bool, False, "Allow Rose to use the webcam. Owner-only."),
        "reply_style": (str, "like_me", "like_me (write as you) or plain. Owner-only."),
    },
    "desktop": {
        "backend": (str, "auto", "auto, hyprland, gnome, kde, x11, windows."),
    },
    "homelab": {
        "host": (str, "anton", "SSH host of your homelab."),
        "ssh_user": (str, "", "SSH user. Empty uses your SSH config."),
        "containers": (list, [], "Containers Rose watches. Empty means all running ones."),
        "tunnels": (list, [], "systemd services or containers that run your tunnels."),
        "immich_backup_cmd": (str, "", "Command on the host that prints the last Immich backup time."),
        "watch_minutes": (int, 5, "How often Rose checks the homelab."),
    },
    "space": {
        "place": (str, "Delhi", "Where you watch the sky from."),
        "latitude": ((int, float), 28.6139, "Latitude."),
        "longitude": ((int, float), 77.2090, "Longitude."),
    },
    "focus": {
        "blocked": (list, ["youtube", "instagram", "reddit", "x.com", "netflix"], "Window titles closed during focus."),
    },
    "phone": {
        "telegram_enabled": (bool, False, "Send approvals and summaries to Telegram."),
        "telegram_owner_chat_id": (str, "", "Your own Telegram chat id. Only this chat is obeyed."),
    },
    "agent": {
        "command": (str, "claude", "Coding agent to hand work to."),
        "args": (list, ["-p"], "Arguments before the task text."),
    },
    "rewind": {
        "enabled": (bool, True, "Keep a private log of what you worked on."),
        "sample_seconds": (int, 30, "How often the log notes the active window."),
        "keep_days": (int, 30, "Days of history kept."),
    },
    "brief": {
        "morning": (str, "08:30", "Time of the morning brief (HH:MM), empty to turn off."),
        "night": (str, "23:00", "Time of the night wrap-up (HH:MM), empty to turn off."),
    },
}

OWNER_ONLY_SECTION = "owner_only"
SECRET_NAMES = (
    "GEMINI_API_KEY",
    "INSTAGRAM_ACCESS_TOKEN",
    "TELEGRAM_BOT_TOKEN",
    "NASA_API_KEY",
    "GOWA_USER",
    "GOWA_PASSWORD",
    "GOWA_WEBHOOK_SECRET",
    "INSTAGRAM_APP_SECRET",
    "INSTAGRAM_VERIFY_TOKEN",
)


class OwnerPass:
    """Proof that a change comes from the owner's settings window.

    Only ``rose.ui.settings_window`` creates one. It is never handed to the
    brain, to skills or to messaging code.
    """

    __slots__ = ("_origin",)

    def __init__(self, origin: str) -> None:
        if origin != "settings-window":
            raise OwnerOnlyError("Owner switches can only be changed in the settings window.")
        self._origin = origin


def _check(section: str, key: str, value: Any) -> Any:
    try:
        kind, _default, _help = SCHEMA[section][key]
    except KeyError:
        raise SettingsError(f"Unknown setting [{section}] {key}.") from None
    # bool is a subclass of int, so refuse booleans where numbers are expected.
    if isinstance(value, bool) and kind is not bool and (kind is int or (isinstance(kind, tuple) and bool not in kind)):
        raise SettingsError(f"[{section}] {key} should be a number, not true/false.")
    if not isinstance(value, kind):
        expected = kind.__name__ if isinstance(kind, type) else " or ".join(k.__name__ for k in kind)
        raise SettingsError(f"[{section}] {key} should be {expected}, got {type(value).__name__}.")
    if kind is list and not all(isinstance(v, (str, int, float)) for v in value):
        raise SettingsError(f"[{section}] {key} should be a list of plain values.")
    if section == "brain" and key == "provider" and value not in ("gemini", "ollama"):
        raise SettingsError("[brain] provider should be gemini or ollama.")
    if section == "owner_only" and key == "reply_style" and value not in ("like_me", "plain"):
        raise SettingsError("[owner_only] reply_style should be like_me or plain.")
    if section == "desktop" and key == "backend" and value not in ("auto", "hyprland", "gnome", "kde", "x11", "windows"):
        raise SettingsError("[desktop] backend should be auto, hyprland, gnome, kde, x11 or windows.")
    if section == "brief" and value:
        _parse_hhmm(value, f"[brief] {key}")
    return value


def _parse_hhmm(text: str, label: str) -> tuple[int, int]:
    try:
        hh, mm = text.split(":")
        h, m = int(hh), int(mm)
        if not (0 <= h < 24 and 0 <= m < 60):
            raise ValueError
        return h, m
    except ValueError:
        raise SettingsError(f"{label} should look like 08:30.") from None


def defaults() -> dict[str, dict[str, Any]]:
    return {s: {k: copy.deepcopy(v[1]) for k, v in keys.items()} for s, keys in SCHEMA.items()}


@dataclass
class Settings:
    values: dict[str, dict[str, Any]] = field(default_factory=defaults)
    path: Path | None = None
    secrets: dict[str, str] = field(default_factory=dict)

    # -- loading -----------------------------------------------------------
    @classmethod
    def load(cls, path: Path | None = None, secrets_path: Path | None = None) -> "Settings":
        path = path or paths.settings_file()
        values = defaults()
        if path.exists():
            try:
                raw = tomllib.loads(path.read_text(encoding="utf-8"))
            except tomllib.TOMLDecodeError as exc:
                raise SettingsError(f"{path.name} is not valid TOML: {exc}") from None
            for section, keys in raw.items():
                if section not in SCHEMA:
                    raise SettingsError(f"Unknown section [{section}] in {path.name}.")
                if not isinstance(keys, dict):
                    raise SettingsError(f"[{section}] should be a section, not a single value.")
                for key, value in keys.items():
                    values[section][key] = _check(section, key, value)
        secrets = load_secrets(secrets_path or paths.secrets_file())
        return cls(values=values, path=path, secrets=secrets)

    def reload(self) -> bool:
        """Re-read the file if it changed (the settings window saved it).
        Values are updated in place, so every part of Rose sees them at once.
        Returns True when something was reloaded."""
        path = self.path or paths.settings_file()
        try:
            mtime = path.stat().st_mtime
        except OSError:
            return False
        if mtime == getattr(self, "_mtime", None):
            return False
        fresh = Settings.load(path)
        for section, keys in fresh.values.items():
            self.values[section].update(keys)
        self.secrets.clear()
        self.secrets.update(fresh.secrets)
        self._mtime = mtime
        return True

    # -- reading -----------------------------------------------------------
    def get(self, section: str, key: str) -> Any:
        if section not in SCHEMA or key not in SCHEMA[section]:
            raise SettingsError(f"Unknown setting [{section}] {key}.")
        return self.values[section][key]

    def secret(self, name: str) -> str:
        # The environment wins over the file, so a newer token you export is used.
        return os.environ.get(name) or self.secrets.get(name, "")

    def __getitem__(self, section: str) -> dict[str, Any]:
        return dict(self.values[section])

    # -- writing -----------------------------------------------------------
    def set(self, section: str, key: str, value: Any, *, owner: OwnerPass | None = None) -> None:
        if section == OWNER_ONLY_SECTION and not isinstance(owner, OwnerPass):
            raise OwnerOnlyError(
                f"[{section}] {key} can only be changed by you, in Rose's settings window."
            )
        self.values[section][key] = _check(section, key, value)

    def save(self, path: Path | None = None) -> Path:
        path = path or self.path or paths.settings_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(dump_toml(self.values), encoding="utf-8")
        if not paths.IS_WINDOWS:
            os.chmod(tmp, 0o600)
        os.replace(tmp, path)
        self.path = path
        return path


# ---------------------------------------------------------------------------
# Secrets: KEY=value lines, never committed, readable only by you.
# ---------------------------------------------------------------------------

def load_secrets(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip().strip('"').strip("'")
        if value:
            out[key.strip()] = value
    return out


# ---------------------------------------------------------------------------
# Minimal TOML writer for our flat schema
# ---------------------------------------------------------------------------

def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        escaped = (value.replace("\\", "\\\\").replace('"', '\\"')
                   .replace("\n", "\\n").replace("\t", "\\t").replace("\r", "\\r"))
        return f'"{escaped}"'
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(v) for v in value) + "]"
    raise SettingsError(f"Cannot write {type(value).__name__} to settings.")


def dump_toml(values: dict[str, dict[str, Any]]) -> str:
    lines = ["# Rose settings. Edit freely; Rose checks every value when she starts.", ""]
    for section, keys in SCHEMA.items():
        lines.append(f"[{section}]")
        for key, (_kind, _default, help_text) in keys.items():
            lines.append(f"# {help_text}")
            lines.append(f"{key} = {_toml_value(values[section][key])}")
        lines.append("")
    return "\n".join(lines)


def hhmm(text: str) -> tuple[int, int]:
    return _parse_hhmm(text, "time")

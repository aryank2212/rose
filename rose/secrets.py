"""The Gemini key: read from a .env file on your laptop, never stored anywhere else.

Rose looks, in order, at the GEMINI_API_KEY environment variable, then
``<config dir>/.env``, then a ``.env`` next to Rose's code (that file is in
.gitignore). ``rose key`` writes the config one for you with hidden input and
owner-only permissions. Rose never prints, logs or sends the key anywhere but
in the request header to Google.
"""

from __future__ import annotations

import logging
import os
import re
import stat
import sys
from pathlib import Path

from .config import config_dir

KEY_NAME = "GEMINI_API_KEY"
REDACTED = "[key hidden]"


def env_files() -> list[Path]:
    return [config_dir() / ".env", Path(__file__).resolve().parent.parent / ".env"]


def parse_env(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, _, value = line.partition("=")
        name = name.strip().removeprefix("export ").strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        out[name] = value
    return out


def find_key() -> tuple[str, str]:
    """(key, where it came from). Empty key if none."""
    if os.environ.get(KEY_NAME, "").strip():
        return os.environ[KEY_NAME].strip(), "environment"
    for path in env_files():
        try:
            value = parse_env(path.read_text(encoding="utf-8")).get(KEY_NAME, "").strip()
        except OSError:
            continue
        if value:
            return value, str(path)
    return "", ""


def loose_permissions(path: Path) -> bool:
    if sys.platform == "win32":
        return False
    try:
        return bool(path.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO))
    except OSError:
        return False


def save_key(value: str, path: Path | None = None) -> Path:
    """Write the key into <config dir>/.env (owner-only), keeping any other lines."""
    value = value.strip()
    if not value or re.search(r"\s", value):
        raise ValueError("That doesn't look like a key (it's empty or has spaces).")
    path = path or env_files()[0]
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    if path.exists():
        lines = [ln for ln in path.read_text(encoding="utf-8").splitlines()
                 if not ln.strip().removeprefix("export ").strip().startswith(KEY_NAME + "=")]
    lines.append(f"{KEY_NAME}={value}")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    if sys.platform != "win32":
        os.chmod(path, 0o600)
    return path


class RedactingFormatter(logging.Formatter):
    """Belt and braces: if the key ever ends up in a log line or a traceback, it is replaced."""

    def __init__(self, fmt: str, secret: str) -> None:
        super().__init__(fmt)
        self.secret = secret

    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record), self.secret)


def redact(text: str, secret: str) -> str:
    return text.replace(secret, REDACTED) if secret and len(secret) >= 8 else text

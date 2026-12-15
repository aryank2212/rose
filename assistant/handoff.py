"""Laptop to phone: "send this to my phone" pushes a link, a note or a file. KDE Connect first (a paired phone on the
same Wi-Fi: links open, files land in Downloads), else his Telegram bot (the same one he talks to ROSE through).
Phone to laptop already works: a link or a note he sends the bot reaches ROSE, which opens or saves it.
Nothing goes anywhere in offline mode.
"""
import json
import logging
import mimetypes
import re
import subprocess
import urllib.request
import uuid
from pathlib import Path

import config

log = logging.getLogger("rose.handoff")
MAX_FILE = 45 * 1024 * 1024                       # Telegram bots can send up to 50 MB


def _kde_device() -> str:
    try:
        r = subprocess.run(["kdeconnect-cli", "-a", "--id-only"], capture_output=True, text=True, timeout=8)
        ids = [x.strip() for x in r.stdout.splitlines() if x.strip()]
        return ids[0] if ids else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _kde(dev: str, *args) -> bool:
    try:
        return subprocess.run(["kdeconnect-cli", "-d", dev, *args], capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _telegram_file(path: Path, caption: str = "") -> bool:
    boundary = uuid.uuid4().hex
    mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    parts = []
    for k, v in (("chat_id", str(config.TELEGRAM_CHAT_ID)), ("caption", caption[:900])):
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode())
    safe = re.sub(r'["\r\n]', "_", path.name)
    parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"document\"; filename=\"{safe}\"\r\n"
                 f"Content-Type: {mime}\r\n\r\n".encode() + path.read_bytes() + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    url = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendDocument"
    req = urllib.request.Request(url, data=b"".join(parts), headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return bool(json.loads(r.read().decode()).get("ok"))


def send(what: str) -> str:
    """A file path, a link or a note -> his phone. Returns what happened."""
    import privacy
    what = (what or "").strip()
    if not what:
        return "error: what should I send?"
    if privacy.offline():
        return "error: offline mode is on, so nothing leaves this PC"
    p = Path(what).expanduser()
    is_file = p.is_file()
    if is_file and p.stat().st_size > MAX_FILE:
        return f"error: {p.name} is too big to send ({p.stat().st_size // 1048576} MB; the limit is 45 MB)"
    dev = _kde_device()
    if dev:
        ok = _kde(dev, "--share", str(p)) if is_file else _kde(dev, "--share", what) if re.match(r"https?://", what) else \
            _kde(dev, "--ping-msg", what[:500])
        if ok:
            privacy.record("kdeconnect", "share")
            return f"Sent {'the file ' + p.name if is_file else 'it'} to your phone (KDE Connect)."
    if not (config.TELEGRAM_BOT_TOKEN and config.TELEGRAM_CHAT_ID):
        return "error: no phone is connected (pair one in KDE Connect, or set up the Telegram bot)"
    try:
        privacy.record("telegram", "handoff")
        if is_file:
            return f"Sent {p.name} to your phone (Telegram)." if _telegram_file(p, "From ROSE") else "error: Telegram didn't take the file"
        import phone
        phone.send(what)
        return "Sent it to your phone (Telegram)."
    except Exception as e:                                           # noqa: BLE001
        return f"error: couldn't reach your phone: {str(e)[:100]}"

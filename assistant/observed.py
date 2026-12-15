"""What ROSE picked up while he had her muted (observation mode, base.py): his words and what she would have said.

Kept on this PC (~/.local/state/rose/observed.json, readable only by him), the last day, at most 150 turns. It is read
by the "muted_recap" tool ("what did you pick up while I was muted?") and by the Today page. Nothing here is spoken or
shown unless he asks."""
import json
import logging
import os
import threading
import time

import config

log = logging.getLogger("rose.observed")
PATH = config.STATE_DIR / "observed.json"
MAX_ITEMS, MAX_AGE_S = 150, 24 * 3600
_lock = threading.Lock()


def _read() -> list[dict]:
    try:
        data = json.loads(PATH.read_text())
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def add(heard: str, thought: str = "", at: float | None = None):
    heard = " ".join((heard or "").split())[:300]
    if not heard:
        return
    at = at or time.time()
    with _lock:
        items = [i for i in _read() if at - i.get("at", 0) < MAX_AGE_S]
        items.append({"at": round(at, 1), "heard": heard, "thought": " ".join((thought or "").split())[:200]})
        items = items[-MAX_ITEMS:]
        try:
            PATH.parent.mkdir(parents=True, exist_ok=True)
            tmp = PATH.with_suffix(".tmp")
            tmp.write_text(json.dumps(items))
            os.chmod(tmp, 0o600)
            tmp.replace(PATH)
        except OSError:
            log.warning("could not save what was heard while muted", exc_info=True)


def recent(since: float = 0.0, limit: int = 40) -> list[dict]:
    now = time.time()
    return [i for i in _read() if i.get("at", 0) >= max(since, now - MAX_AGE_S)][-limit:]


def clear():
    with _lock:
        try:
            PATH.unlink()
        except OSError:
            pass


def text(since: float = 0.0, limit: int = 30) -> str:
    """For the model: what he said while muted, oldest first."""
    items = recent(since, limit)
    if not items:
        return "Nothing: he hasn't said anything to you while you were muted."
    lines = [f"{time.strftime('%H:%M', time.localtime(i['at']))} he said: {i['heard']}" for i in items]
    return ("While he had you muted he said (oldest first). Tell him briefly what you picked up, by topic, not line by line; "
            "this is what you learned, not an agenda:\n" + "\n".join(lines))

""""Undo that": the last thing ROSE did, reversed when it can be.

Each action that has a clean opposite is remembered for ten minutes with that opposite: a closed tab is reopened, the
volume goes back to what it was, a mute is lifted, a reminder, to-do, shortcut or watch just made is removed, a
focus session just started is stopped, an app just opened is closed, a setting goes back to its old value. Anything
else (a message sent, a file written, a command run) can't be undone here, and ROSE says so.
"""
import logging
import re
import time
from collections import deque
from types import SimpleNamespace

log = logging.getLogger("rose.undo")
KEEP_S = 600
_stack: deque = deque(maxlen=20)
_before: dict = {}
_undoing = {"on": False}


def before(name: str, a: dict):
    """Called just before a tool runs: remember what an undo would need (the volume, a setting's old value)."""
    if _undoing["on"]:
        return
    if name == "volume" and a.get("action") in ("up", "down", "set"):
        try:
            import desktop
            m = re.search(r"(\d+)%", desktop.volume("get"))
            _before["volume"] = int(m.group(1)) if m else None
        except Exception:                                        # noqa: BLE001
            _before["volume"] = None
    if name == "customize" and a.get("action") == "set":
        import interaction
        key = str(a.get("key", "")).lower().replace(" ", "_")
        if key == "quiet_hours":
            d = interaction.get()
            _before["setting"] = (key, f"{d['quiet_start']} to {d['quiet_end']}" if d["quiet_start"] else "off")
        else:
            _before["setting"] = (key, interaction.get().get(key))


def opposite(name: str, a: dict, out: str) -> tuple[str, str, dict] | None:
    """(what it did, tool, args) that reverses it, or None."""
    act = a.get("action")
    if name == "browser" and act == "close":
        return "closed a tab", "browser", {"action": "reopen"}
    if name == "volume":
        if act == "mute":
            return "muted the sound", "volume", {"action": "unmute"}
        if act == "unmute":
            return "unmuted the sound", "volume", {"action": "mute"}
        prev = _before.pop("volume", None)
        if prev is not None:
            return f"changed the volume (was {prev}%)", "volume", {"action": "set", "percent": prev}
    if name == "media" and act in ("pause", "play"):
        return f"{act}d the media", "media", {"action": "play" if act == "pause" else "pause"}
    if name == "reminder" and act == "add" and a.get("text"):
        return f"set a reminder ({a['text'][:40]})", "reminder", {"action": "remove", "match": a["text"]}
    if name == "todo" and act == "add" and a.get("items"):
        items = list(a["items"])
        return f"added a to-do ({items[0][:40]})", "todo", {"action": "remove", "match": items[0]}
    if name == "shortcut" and act in ("add", "add_from_recent") and a.get("phrase") and out.startswith("Saved"):
        return f"made the shortcut \"{a['phrase']}\"", "shortcut", {"action": "remove", "phrase": a["phrase"]}
    if name == "research" and act == "watch" and a.get("query"):
        return f"started watching {a['query'][:40]}", "research", {"action": "unwatch", "query": a["query"]}
    if name == "focus" and act == "start":
        return "started a focus session", "focus", {"action": "stop"}
    if name == "open_app" and a.get("name"):
        return f"opened {a['name']}", "quit_app", {"name": a["name"]}
    if name == "customize" and act == "set" and "setting" in _before:
        key, old = _before.pop("setting")
        if old is not None:
            value = ("on" if old else "off") if isinstance(old, bool) else (old or "none")
            return f"changed the setting {key}", "customize", {"action": "set", "key": key, "value": value}
    if name == "customize" and act in ("add", "remove") and a.get("key"):
        return f"changed the {a['key']} list", "customize", {"action": "remove" if act == "add" else "add",
                                                            "key": a["key"], "value": a.get("value", "")}
    return None


def record(name: str, a: dict, out: str, ok: bool):
    if _undoing["on"] or not ok:
        _before.pop("volume", None) if name == "volume" else None
        return
    op = opposite(name, a, out or "")
    if op:
        _stack.append((time.time(), *op))


def last() -> tuple | None:
    while _stack and time.time() - _stack[-1][0] > KEEP_S:
        _stack.pop()
    return _stack[-1] if _stack else None


async def undo_last(j) -> str:
    item = last()
    if not item:
        return "There's nothing I can undo from the last ten minutes."
    _, what, tool, args = item
    _stack.pop()
    _undoing["on"] = True
    try:
        out = str(await j.run_tool(tool, dict(args), SimpleNamespace(id=None, name=tool)))
    finally:
        _undoing["on"] = False
    from tools import is_failure
    if is_failure(out):
        return f"I couldn't undo that (I had {what}): {out.splitlines()[0][:100]}"
    return f"Undone: I had {what}."


def clear():
    _stack.clear()
    _before.clear()

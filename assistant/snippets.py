"""Snippets he makes by voice while talking: a piece of text with a name ("save a snippet called my bio: …"), or a clip
of the conversation ("clip that", "save what I just said as pitch line"). Later "type my bio" types it into the box he
is in (or copies it when typing can't), "read my pitch line" reads it back, and snippets can be found by their words.

Never kept: passwords, OTPs, card or Aadhaar numbers, API keys. In ~/.local/share/rose/snippets.json (mode 600).
"""
import json
import os
import re
import threading
import time
from pathlib import Path

import config

PATH = Path(os.environ.get("ROSE_SNIPPETS") or config.DATA_DIR / "snippets.json")
MAX = 200
_lock = threading.Lock()
SECRET = re.compile(r"\b(password|passwd|pass ?code|otp|cvv|pin)\b|\b\d{12}\b|\b(?:\d[ -]?){13,19}\b|"
                    r"\b(sk|pk|rk|ghp|gho|github_pat|xox[abp]|AIza|ya29)[-_A-Za-z0-9]{10,}|-----BEGIN", re.I)


def key_of(name: str) -> str:
    n = re.sub(r"^(my|the|a|mera|meri)\s+", "", (name or "").strip().lower())
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s-]", "", n)).strip()[:50]


def _load() -> dict:
    try:
        d = json.loads(PATH.read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(d: dict):
    PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1))
    os.chmod(tmp, 0o600)
    tmp.replace(PATH)


def save(name: str, text: str, kind: str = "text") -> str:
    k, text = key_of(name), (text or "").strip()
    if not k:
        return "error: what should the snippet be called?"
    if not text:
        return "error: what should it say?"
    if len(text) > 4000:
        return "error: that's too long for a snippet (4000 characters at most)"
    if SECRET.search(text):
        return "error: that looks like a password, code or card/ID number; I don't keep those in snippets"
    with _lock:
        d = _load()
        if k not in d and len(d) >= MAX:
            return f"error: {MAX} snippets already; remove one first"
        old = k in d
        d[k] = {"name": re.sub(r"\s+", " ", name).strip()[:50], "text": text, "kind": kind, "ts": time.time(),
                "used": d.get(k, {}).get("used", 0)}
        _save(d)
    return f"{'Updated' if old else 'Saved'} the snippet \"{d[k]['name']}\" ({len(text.split())} words)."


def _last_turn(role: str) -> str:
    import memory
    with memory._lock:
        rows = memory._conn().execute("SELECT text FROM turns WHERE role=? ORDER BY id DESC LIMIT 4", (role,)).fetchall()
    for r in rows:                                    # skip the "clip that" request itself
        t = (r["text"] or "").strip()
        if t and not re.search(r"\b(clip|save|snippet)\b.{0,30}\b(that|this|it|what (?:i|you) (?:just )?said)\b", t, re.I):
            return t
    return ""


def clip(who: str = "you", name: str = "") -> str:
    """The last thing ROSE said ('you') or he said ('me'), saved as a snippet."""
    role = "user" if who.strip().lower() in ("me", "i", "mine", "user", "him") else "assistant"
    text = _last_turn(role)
    if not text:
        return "error: there's nothing to clip yet"
    name = name.strip() or " ".join(re.findall(r"\w+", text)[:4]) or time.strftime("clip %H:%M")
    return save(name, text, "clip")


def find(name: str) -> dict | None:
    k = key_of(name)
    d = _load()
    if k in d:
        return d[k]
    hits = [v for kk, v in d.items() if k and (k in kk or kk in k)]
    return hits[0] if len(hits) == 1 else None


def get(name: str) -> str:
    s = find(name)
    return s["text"] if s else f"error: no snippet called {name}" + (f"; you have: {names()}" if _load() else "")


def _used(name: str):
    with _lock:
        d = _load()
        k = key_of(name)
        k = k if k in d else next((kk for kk in d if k in kk or kk in k), None)
        if k:
            d[k]["used"] = d[k].get("used", 0) + 1
            _save(d)


def insert(name: str) -> str:
    """Types the snippet into the focused box (or copies it to paste)."""
    s = find(name)
    if not s:
        return f"error: no snippet called {name}" + (f"; you have: {names()}" if _load() else "")
    import dictate
    out = dictate.type_text(s["text"])
    _used(name)
    return {"typed": f"Typed \"{s['name']}\".", "copied": f"Copied \"{s['name']}\": press Ctrl+V to paste."}.get(out, out)


def search(query: str) -> str:
    words = [w for w in re.findall(r"\w+", (query or "").lower()) if len(w) > 2]
    d = _load()
    hits = [v for v in d.values() if words and all(w in (v["name"] + " " + v["text"]).lower() for w in words)]
    if not hits:
        return "No snippet has those words."
    return "Snippets: " + "; ".join(f"{v['name']}: \"{v['text'][:100]}\"" for v in hits[:5])


def remove(name: str) -> str:
    s = find(name)
    if not s:
        return f"error: no snippet called {name}"
    with _lock:
        d = _load()
        d.pop(key_of(s["name"]), None)
        _save(d)
    return f"Removed the snippet \"{s['name']}\"."


def names() -> str:
    return ", ".join(v["name"] for v in sorted(_load().values(), key=lambda v: -v.get("used", 0))[:30])


def listing() -> str:
    d = _load()
    return f"{len(d)} snippets: {names()}." if d else "No snippets yet. Say \"save a snippet called … : …\" or \"clip that\"."


def prompt_block() -> str:
    n = names()
    return f"HIS SNIPPETS (snippet tool: type / read / save / clip): {n}." if n else ""

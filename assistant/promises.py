"""What he promised people in his chats ("kal bhejta hu", "I'll send it tomorrow"), and a reminder the next day.

His own lines come from the chats ROSE reads (autoreply.py, before replying) and the Instagram echoes. A line that
promises something for later is kept with who it was for; the next morning (his morning time, else 10:00), once he
is at the PC, ROSE tells him what he promised and to whom. Saying it's done (the promises tool) clears it.
Kept in ~/.local/state/rose/promises.json.
"""
import asyncio
import datetime
import json
import logging
import os
import re
import threading
import time
from pathlib import Path

import config

log = logging.getLogger("rose.promises")
PATH = Path(os.environ.get("ROSE_PROMISES") or config.STATE_DIR / "promises.json")
KEEP_DAYS = 7
_lock = threading.Lock()

LATER = (r"kal|parso|aaj raat|raat ko|raat me|shaam ko|shaam tak|subah|baad me|baadme|thodi der me|weekend|"
         r"monday|tuesday|wednesday|thursday|friday|saturday|sunday|tomorrow|tonight|later|next week")
# "kal bhejta hu", "baad me batata hu", "kal de dunga", "raat ko call karungi"
HI_VERB = (r"\w+(?:ta|ti) (?:hu|hoon|hun)\b|\w+(?:unga|ungi|oonga|oongi|dunga|dungi|duga|dugi)\b|"
           r"(?:kar|bhej|de|bata|dikha|call kar|bol) (?:dunga|dungi|duga|dugi|deta hu|deti hu)\b")
HI = re.compile(rf"\b(?:{LATER})\b.{{0,40}}?\b(?:{HI_VERB})|\b(?:{HI_VERB}).{{0,30}}?\b(?:{LATER})\b", re.I)
EN = re.compile(rf"\b(?:i'?ll|i will|will|gonna|i'm going to)\b.{{2,60}}?\b(?:{LATER})\b", re.I)
NOT = re.compile(r"\?\s*$|\b(nahi|nhi|mat|don'?t|won'?t|can'?t|not)\b", re.I)


def find(line: str) -> bool:
    """Does this line of his promise something for later?"""
    t = (line or "").strip()
    return 4 < len(t) <= 200 and not NOT.search(t) and bool(HI.search(t) or EN.search(t))


def _load() -> list[dict]:
    try:
        d = json.loads(PATH.read_text())
        return d if isinstance(d, list) else []
    except (OSError, ValueError):
        return []


def _save(rows: list[dict]):
    PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(rows, ensure_ascii=False, indent=1))
    tmp.replace(PATH)


def seen(who: str, lines: list[str], now: float | None = None) -> int:
    """His new lines in a chat with `who`: the ones that promise something are kept. Returns how many."""
    now = now or time.time()
    hits = [ln.strip() for ln in lines if find(ln)]
    if not who or not hits:
        return 0
    with _lock:
        rows = [r for r in _load() if now - r.get("ts", 0) < KEEP_DAYS * 86400]
        n = 0
        for h in hits:
            if not any(r["who"] == who and r["text"] == h for r in rows):
                rows.append({"who": who, "text": h, "ts": now, "told": False, "done": False})
                n += 1
        _save(rows)
    if n:
        log.info("noted %d promise(s) to %s", n, who)
    return n


def open_rows() -> list[dict]:
    return [r for r in _load() if not r.get("done")]


def listing() -> str:
    rows = open_rows()
    if not rows:
        return "Nothing you promised in your chats is open."
    return "You promised: " + "; ".join(f"{r['who']}: \"{r['text']}\" ({time.strftime('%a %d %b', time.localtime(r['ts']))})"
                                        for r in rows)


def done(match: str = "") -> str:
    m = (match or "").strip().lower()
    with _lock:
        rows = _load()
        hit = [r for r in rows if not r.get("done") and (not m or m in r["who"].lower() or m in r["text"].lower())]
        if not hit:
            return "error: no open promise matches that"
        for r in hit:
            r["done"] = True
        _save(rows)
    return f"Cleared {len(hit)}: " + "; ".join(f"{r['who']}: \"{r['text']}\"" for r in hit)


def due(now: datetime.datetime) -> list[dict]:
    """Promises from before today that he hasn't been reminded of, once it's his morning time."""
    try:
        import morning
        at = morning.when()
    except Exception:                                                # noqa: BLE001
        at = "10:00"
    h, m = (int(x) for x in (at or "10:00").split(":"))
    if (now.hour, now.minute) < (h, m):
        return []
    start = datetime.datetime.combine(now.date(), datetime.time()).timestamp()
    return [r for r in open_rows() if not r.get("told") and r["ts"] < start]


def mark_told(rows: list[dict]):
    with _lock:
        allr = _load()
        for r in allr:
            if any(r["who"] == x["who"] and r["text"] == x["text"] for x in rows):
                r["told"] = True
        _save(allr)


async def run(a):
    await asyncio.sleep(120)
    while True:
        try:
            rows = due(datetime.datetime.now())
            if rows:
                import predict
                if predict.present(a):
                    mark_told(rows)
                    lines = "\n".join(f"- to {r['who']}: \"{r['text']}\"" for r in rows)
                    await a.notify("[Promises from his chats, not a request] Yesterday or before, he told people he'd "
                                   "do these. Remind him in a sentence or two, who and what; offer to clear them when "
                                   "done:\n" + lines)
        except Exception as e:                                       # noqa: BLE001
            log.warning("promises: %s", str(e)[:120])
        await asyncio.sleep(300)

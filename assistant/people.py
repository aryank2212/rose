"""The people you talk to: what ROSE should remember about each, and when you last heard from them.

Notes you give it ("Priya's birthday is on 3 March", "Rahul is my manager"), plus the last thing each person wrote
(kept automatically from message notifications). When someone messages, their announcement carries a short line of
context (a birthday this week, what you last talked about). Kept in ROSE's memory database on this PC.
"""
import datetime
import json
import re
import time

import memory

MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]


def _db():
    db = memory._conn()
    db.execute("CREATE TABLE IF NOT EXISTS people(key TEXT PRIMARY KEY, name TEXT, notes TEXT, birthday TEXT, "
               "last_topic TEXT, last_ts REAL)")
    return db


def _key(name: str) -> str:
    n = re.sub(r"\s*\(.*\)$", "", name or "").strip().lower()       # "Priya (+91 98…)" -> "priya"
    return re.sub(r"\s+", " ", n)[:60]


def _row(name: str):
    with memory._lock:
        return _db().execute("SELECT * FROM people WHERE key=?", (_key(name),)).fetchone()


def _upsert(name: str, **fields):
    k = _key(name)
    if not k:
        return
    with memory._lock:
        db = _db()
        if db.execute("SELECT 1 FROM people WHERE key=?", (k,)).fetchone() is None:
            db.execute("INSERT INTO people(key,name,notes,birthday,last_topic,last_ts) VALUES (?,?,?,?,?,?)",
                       (k, re.sub(r"\s*\(.*\)$", "", name).strip()[:60], "[]", "", "", 0))
        for f, v in fields.items():
            db.execute(f"UPDATE people SET {f}=? WHERE key=?", (v, k))
        db.commit()


def parse_birthday(text: str) -> str:
    """'3 March', 'march 3rd', '03-03', '1995-03-03' -> 'MM-DD', or ''."""
    t = (text or "").lower().strip()
    if m := re.search(r"(\d{4})-(\d{2})-(\d{2})", t):
        return f"{m.group(2)}-{m.group(3)}"
    if m := re.search(r"(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?([a-z]{3})", t) or re.search(r"([a-z]{3})[a-z]*\s+(\d{1,2})", t):
        a, b = m.groups()
        day, mon = (a, b) if a.isdigit() else (b, a)
        if mon[:3] in MONTHS and 1 <= int(day) <= 31:
            return f"{MONTHS.index(mon[:3]) + 1:02d}-{int(day):02d}"
    if m := re.fullmatch(r"(\d{1,2})[-/](\d{1,2})", t):
        return f"{int(m.group(2)):02d}-{int(m.group(1)):02d}"       # day/month, as said in India
    return ""


def note(name: str, text: str) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()[:200]
    if not _key(name) or not text:
        return "error: whose, and what?"
    bday = parse_birthday(text) if re.search(r"birthday|born", text, re.I) else ""
    r = _row(name)
    notes = json.loads(r["notes"]) if r else []
    if text.lower() not in (n.lower() for n in notes):
        notes = (notes + [text])[-20:]
    _upsert(name, notes=json.dumps(notes), **({"birthday": bday} if bday else {}))
    return f"Noted about {name}" + (f" (birthday {bday[3:]}/{bday[:2]})" if bday else "") + "."


def seen_message(name: str, body: str, when: float | None = None):
    """A message from them arrived: remember it as the last thing they talked about (their words, data only)."""
    if _key(name) and body:
        _upsert(name, last_topic=body[:160], last_ts=when or time.time())


def _days_to(mmdd: str, today: datetime.date) -> int | None:
    try:
        m, d = int(mmdd[:2]), int(mmdd[3:])
        nxt = datetime.date(today.year, m, d)
        if nxt < today:
            nxt = datetime.date(today.year + 1, m, d)
        return (nxt - today).days
    except ValueError:
        return None


def about(name: str) -> str:
    r = _row(name)
    if not r:
        return f"I don't know anything about {name} yet."
    parts = [r["name"]]
    notes = json.loads(r["notes"] or "[]")
    if notes:
        parts.append("; ".join(notes[-6:]))
    if r["birthday"]:
        n = _days_to(r["birthday"], datetime.date.today())
        parts.append(f"birthday {r['birthday'][3:]}/{r['birthday'][:2]}" + (f" (in {n} days)" if n is not None and n < 30 else ""))
    if r["last_topic"]:
        parts.append(f"last wrote {memory._ago(r['last_ts'])}: \"{r['last_topic'][:100]}\"")
    return " - ".join(parts)


def context_line(name: str, today: datetime.date | None = None) -> str:
    """A few words for an announcement: a birthday soon, the last thing they wrote before this."""
    r = _row(name)
    if not r:
        return ""
    bits = []
    if r["birthday"]:
        n = _days_to(r["birthday"], today or datetime.date.today())
        if n is not None and n <= 7:
            bits.append("birthday today" if n == 0 else f"birthday in {n} day{'s' if n > 1 else ''}")
    notes = json.loads(r["notes"] or "[]")
    if notes:
        bits.append(notes[-1][:60])
    return "; ".join(bits)


def birthdays_soon(days: int = 7) -> list[str]:
    today = datetime.date.today()
    with memory._lock:
        rows = _db().execute("SELECT name, birthday FROM people WHERE birthday != ''").fetchall()
    out = []
    for r in rows:
        n = _days_to(r["birthday"], today)
        if n is not None and n <= days:
            out.append(f"{r['name']}" + (" (today)" if n == 0 else f" (in {n} days)"))
    return out


def listing() -> str:
    with memory._lock:
        rows = _db().execute("SELECT * FROM people ORDER BY last_ts DESC LIMIT 30").fetchall()
    if not rows:
        return "I don't have notes on anyone yet."
    return "People I know about: " + "; ".join(r["name"] + (f" (birthday {r['birthday'][3:]}/{r['birthday'][:2]})" if r["birthday"] else "")
                                               for r in rows) + "."


def forget(name: str) -> str:
    with memory._lock:
        db = _db()
        n = db.execute("DELETE FROM people WHERE key=?", (_key(name),)).rowcount
        db.commit()
    return f"Forgot what I knew about {name}." if n else f"I had nothing on {name}."

"""What ROSE does and how well it does it: measured, never guessed.

Every tool call, instant command, reply, interruption, routine start, notification decision and research lookup is one
row in a small SQLite file (analytics.db). The Analytics page, the adaptive profile (adapt.py), the routine
predictions (predict.py) and "how are you doing?" all read the same rows, so they cannot disagree.

Recording never raises and never waits on anything but the file: a broken disk costs the numbers, not the assistant.
"""
import logging
import os
import sqlite3
import threading
import time
from pathlib import Path

import config

log = logging.getLogger("rose.analytics")
PATH = Path(os.environ.get("ROSE_ANALYTICS_DB") or config.DATA_DIR / "analytics.db")
KEEP_DAYS = 120
PRUNE_EVERY = 400                     # writes between clean-ups

# kinds: tool (a tool call: name, ok, ms) · fast (an instant command: name) · learned (a learned command) ·
# shortcut (a voice shortcut: name, ok) · reply (ms from the end of his turn to the first sound: name = brain) ·
# interrupt (he cut a reply short) · start (a routine or habit he began: name) · notice (a notification decision:
# name = announced | held | muted | urgent | nudge) · research (a lookup: name = lookup | watch, ok) ·
# debug (a debugging run: name, ok) · error (something broke: name, detail)
_lock = threading.Lock()
_db: sqlite3.Connection | None = None
_writes = 0


def _conn() -> sqlite3.Connection:
    global _db
    if _db is None:
        PATH.parent.mkdir(parents=True, exist_ok=True)
        _db = sqlite3.connect(PATH, check_same_thread=False, timeout=10)
        _db.row_factory = sqlite3.Row
        _db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, ts REAL, kind TEXT, name TEXT,
                                              ok INTEGER, ms REAL, detail TEXT);
            CREATE INDEX IF NOT EXISTS events_kind_ts ON events(kind, ts);
            CREATE INDEX IF NOT EXISTS events_name_ts ON events(name, ts);
        """)
    return _db


def reset(path: Path | None = None):
    """Closes the file (and points at another one): for tests."""
    global _db, PATH, _writes
    with _lock:
        if _db is not None:
            _db.close()
        _db, _writes = None, 0
        if path is not None:
            PATH = Path(path)


def record(kind: str, name: str = "", ok: bool = True, ms: float = 0.0, detail: str = "", ts: float | None = None):
    global _writes
    try:
        with _lock:
            db = _conn()
            db.execute("INSERT INTO events(ts,kind,name,ok,ms,detail) VALUES (?,?,?,?,?,?)",
                       (ts if ts is not None else time.time(), kind, name[:80], 1 if ok else 0, float(ms or 0),
                        (detail or "")[:200]))
            db.commit()
            _writes += 1
            if _writes % PRUNE_EVERY == 0:
                db.execute("DELETE FROM events WHERE ts < ?", (time.time() - KEEP_DAYS * 86400,))
                db.commit()
    except Exception as e:                                   # noqa: BLE001  (the numbers are not worth a crash)
        log.debug("analytics: could not record %s/%s: %s", kind, name, e)


def rows(kind: str = "", name: str = "", since: float = 0.0, limit: int = 5000) -> list[sqlite3.Row]:
    q, args = "SELECT * FROM events WHERE ts >= ?", [since]
    if kind:
        q, args = q + " AND kind = ?", args + [kind]
    if name:
        q, args = q + " AND name = ?", args + [name]
    q += " ORDER BY ts DESC LIMIT ?"
    try:
        with _lock:
            return _conn().execute(q, args + [limit]).fetchall()
    except Exception as e:                                   # noqa: BLE001
        log.debug("analytics: could not read: %s", e)
        return []


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    v = sorted(values)
    k = (len(v) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (k - lo)


def _day(ts: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(ts))


def summary(days: int = 7, now: float | None = None) -> dict:
    """Everything the Analytics page shows, for the last `days` days."""
    now = now if now is not None else time.time()
    days = max(1, min(int(days), KEEP_DAYS))
    since = now - days * 86400
    ev = rows(since=since, limit=100_000)

    tools: dict[str, dict] = {}
    per_day = {_day(now - i * 86400): {"day": _day(now - i * 86400), "tools": 0, "fails": 0, "replies": 0}
               for i in range(days - 1, -1, -1)}
    hours = [0] * 24
    lat: list[float] = []
    notices: dict[str, int] = {}
    counts = {"instant": 0, "interrupts": 0, "starts": 0, "lookups": 0, "debug": 0, "shortcuts": 0}
    errors = []
    for e in ev:
        d = per_day.get(_day(e["ts"]))
        if e["kind"] == "tool":
            t = tools.setdefault(e["name"], {"name": e["name"], "calls": 0, "ok": 0, "ms": []})
            t["calls"] += 1
            t["ok"] += e["ok"]
            if e["ms"]:
                t["ms"].append(e["ms"])
            hours[time.localtime(e["ts"]).tm_hour] += 1
            if d:
                d["tools"] += 1
                d["fails"] += 0 if e["ok"] else 1
        elif e["kind"] in ("fast", "learned"):
            counts["instant"] += 1
        elif e["kind"] == "shortcut":
            counts["shortcuts"] += 1
        elif e["kind"] == "reply":
            lat.append(e["ms"])
            if d:
                d["replies"] += 1
        elif e["kind"] == "interrupt":
            counts["interrupts"] += 1
        elif e["kind"] == "start":
            counts["starts"] += 1
        elif e["kind"] == "notice":
            notices[e["name"]] = notices.get(e["name"], 0) + 1
        elif e["kind"] == "research":
            counts["lookups"] += 1
        elif e["kind"] == "debug":
            counts["debug"] += 1
        elif e["kind"] == "error" and len(errors) < 5:
            errors.append({"ts": e["ts"], "name": e["name"], "detail": e["detail"]})

    top = []
    for t in sorted(tools.values(), key=lambda t: -t["calls"])[:12]:
        top.append({"name": t["name"], "calls": t["calls"], "rate": round(100 * t["ok"] / t["calls"]),
                    "avg_ms": round(sum(t["ms"]) / len(t["ms"])) if t["ms"] else 0})
    calls = sum(t["calls"] for t in tools.values())
    worked = sum(t["ok"] for t in tools.values())
    replies = len(lat)
    return {
        "days": days, "since": since, "now": now,
        "tool_calls": calls, "tool_rate": round(100 * worked / calls) if calls else None,
        "top_tools": top,
        "latency": {"n": replies, "p50": round(percentile(lat, 0.5)), "p95": round(percentile(lat, 0.95)),
                    "avg": round(sum(lat) / replies) if replies else 0},
        "interrupt_rate": round(100 * counts["interrupts"] / replies) if replies else None,
        "instant": counts["instant"], "shortcuts": counts["shortcuts"], "starts": counts["starts"],
        "lookups": counts["lookups"], "debug_runs": counts["debug"],
        "notices": notices, "per_day": list(per_day.values()), "hours": hours, "errors": errors,
    }


def _secs(ms: float) -> str:
    return f"{ms / 1000:.1f} seconds"


def text(days: int = 7, now: float | None = None) -> str:
    """The summary in words, for "how are you doing?"."""
    s = summary(days, now)
    span = "today" if days == 1 else f"the last {days} days"
    if not s["tool_calls"] and not s["latency"]["n"]:
        return f"Nothing measured for {span} yet."
    out = []
    if s["tool_calls"]:
        top = ", ".join(f"{t['name']} ({t['calls']})" for t in s["top_tools"][:3])
        out.append(f"In {span} I ran {s['tool_calls']} actions and {s['tool_rate']}% worked. Most used: {top}.")
        weak = [t for t in s["top_tools"] if t["calls"] >= 4 and t["rate"] < 70]
        if weak:
            out.append("Shaky: " + ", ".join(f"{t['name']} ({t['rate']}% worked)" for t in weak[:3]) + ".")
    if s["latency"]["n"]:
        out.append(f"Replies usually start in {_secs(s['latency']['p50'])}, the slowest in {_secs(s['latency']['p95'])}.")
    if s["interrupt_rate"] is not None and s["latency"]["n"] >= 5:
        out.append(f"You cut me short on {s['interrupt_rate']}% of answers.")
    if s["instant"] or s["shortcuts"]:
        out.append(f"{s['instant']} commands ran instantly without a model and {s['shortcuts']} shortcuts.")
    n = s["notices"]
    if n:
        out.append("Notifications: " + ", ".join(f"{v} {k}" for k, v in sorted(n.items(), key=lambda kv: -kv[1])[:4]) + ".")
    return " ".join(out)


class Timer:
    """with analytics.Timer() as t: ... ; t.ms (also readable inside the block, e.g. in an except)."""

    def __enter__(self):
        self.t0 = time.monotonic()
        self._ms = None
        return self

    @property
    def ms(self) -> float:
        return self._ms if self._ms is not None else (time.monotonic() - self.t0) * 1000

    def __exit__(self, *exc):
        self._ms = (time.monotonic() - self.t0) * 1000
        return False

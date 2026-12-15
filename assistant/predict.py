"""Routines that start themselves at the time you usually start them.

Every time you begin a routine, a focus session or a voice shortcut it is written down with the time (a "start" in
analytics.db). When the same thing has begun at about the same time of day on at least three days of the same kind
(weekdays, or weekend days) in the last five weeks, ROSE knows your habit. A little before that time next day it
offers it: "You usually start your morning plan about now. Shall I?" With `autorun` on, it starts it for you instead.

Quiet by design: one offer per habit per day, never while you are away, in Do Not Disturb, in quiet hours, dictating,
focusing or on a call, and never again for a habit you muted.
"""
import asyncio
import json
import logging
import os
import statistics
import time
from dataclasses import dataclass

import analytics
from pathlib import Path

import config
import interaction

log = logging.getLogger("rose.predict")
STATE = Path(os.environ.get("ROSE_PREDICT_STATE") or config.STATE_DIR / "predict.json")
WINDOW_DAYS = 35
MIN_HITS = 3                  # days of the same kind
TOLERANCE_MIN = 45            # a start counts as "about the same time" within this of the usual one
MIN_CONSISTENT = 0.6          # share of those days that must fall inside the tolerance
STALE_DAYS = 14               # a habit not seen for this long is not predicted
OFFER_FROM, OFFER_UNTIL = -3, 25      # minutes around the usual time in which it is offered
ANSWER_WITHIN_S = 30 * 60             # an offer is taken up if he starts the thing within this
BACK_OFF_AFTER = 3                    # offers in a row that were ignored: stop offering until he starts it himself
DAY_STARTS_AT = 3 * 60        # a "day" runs 03:00 to 03:00, so a 00:30 night log belongs to the evening before
ROUTINES = {"morning_plan": "your morning plan", "night_log": "your night log", "weekly_review": "your weekly review"}
LOOP_EVERY_S = 45


@dataclass
class Prediction:
    name: str
    minute: int           # usual start, minutes since 00:00 (may exceed 1440 for after-midnight habits)
    hits: int
    confidence: float
    daytype: str          # "weekday" | "weekend"

    @property
    def clock(self) -> str:
        m = self.minute % 1440
        return f"{m // 60:02d}:{m % 60:02d}"


def _local(ts: float) -> time.struct_time:
    return time.localtime(ts - DAY_STARTS_AT * 60)       # shifted: 00:30 reads as the previous evening


def daytype(ts: float) -> str:
    return "weekend" if _local(ts).tm_wday >= 5 else "weekday"


def day_key(ts: float) -> str:
    return time.strftime("%Y-%m-%d", _local(ts))


def _shifted_minute(ts: float) -> int:
    t = time.localtime(ts)
    return (t.tm_hour * 60 + t.tm_min - DAY_STARTS_AT) % 1440          # minutes since 03:00


def predictions(events: list[tuple[float, str]], now: float | None = None) -> list[Prediction]:
    """The habits in `events` ((time, name) pairs) that apply on the kind of day `now` is."""
    now = now if now is not None else time.time()
    kind = daytype(now)
    by_name: dict[str, list[float]] = {}
    for ts, name in events:
        if now - WINDOW_DAYS * 86400 <= ts <= now:
            by_name.setdefault(name, []).append(ts)
    out = []
    for name, stamps in by_name.items():
        if now - max(stamps) > STALE_DAYS * 86400:
            continue
        per_day: dict[str, int] = {}                       # one start per day: its first
        for ts in sorted(stamps):
            if daytype(ts) == kind:
                per_day.setdefault(day_key(ts), _shifted_minute(ts))
        if len(per_day) < MIN_HITS:
            continue
        minutes = list(per_day.values())
        med = statistics.median(minutes)
        near = [m for m in minutes if abs(m - med) <= TOLERANCE_MIN]
        share = len(near) / len(minutes)
        if share < MIN_CONSISTENT or len(near) < MIN_HITS:
            continue
        usual = int(round(statistics.median(near)))
        out.append(Prediction(name, usual + DAY_STARTS_AT, len(near), round(share * min(1.0, len(near) / 6), 2), kind))
    return sorted(out, key=lambda p: p.minute)


def load_events(now: float | None = None) -> list[tuple[float, str]]:
    now = now if now is not None else time.time()
    return [(r["ts"], r["name"]) for r in analytics.rows("start", since=now - WINDOW_DAYS * 86400, limit=20_000)]


def note_start(name: str):
    """Call when he begins something predictable (a routine, a focus session, a shortcut)."""
    analytics.record("start", name)


# ---- what is offered, and how ------------------------------------------------------------------------------
def describe_action(name: str) -> str:
    if name in ROUTINES:
        return ROUTINES[name]
    if name == "focus":
        return "a focus session"
    if name.startswith("shortcut:"):
        return f"your \"{name[9:]}\" shortcut"
    return name


def _state() -> dict:
    try:
        d = json.loads(STATE.read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(d: dict):
    try:
        STATE.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATE.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, indent=1))
        tmp.replace(STATE)
    except OSError as e:
        log.warning("could not save predictions state: %s", e)


def muted() -> list[str]:
    return list(_state().get("muted", []))


def mute(name: str, on: bool = True) -> str:
    """By its name or the words he used ("morning plan")."""
    want = name.strip().lower().replace(" ", "_")
    known = {e[1] for e in load_events()} | set(ROUTINES) | {"focus"}
    hit = next((k for k in known if want in k.lower().replace(" ", "_") or k.lower().replace(" ", "_") in want), None)
    if not hit:
        return f"I don't know a habit called {name}."
    d = _state()
    cur = set(d.get("muted", []))
    cur.add(hit) if on else cur.discard(hit)
    d["muted"] = sorted(cur)
    _save(d)
    return (f"I won't offer {describe_action(hit)} any more." if on else f"I'll offer {describe_action(hit)} when you usually start it.")


def ignored_streak(name: str, now: float | None = None) -> int:
    """How many of the latest offers for this habit in a row went unanswered (he did not start it within half an hour).
    He starting it himself afterwards ends the streak: the habit is alive, offers may resume."""
    now = now if now is not None else time.time()
    since = now - WINDOW_DAYS * 86400
    offers = sorted(r["ts"] for r in analytics.rows("notice", "offer", since=since) if r["detail"] == name)
    if not offers:
        return 0
    starts = sorted(r["ts"] for r in analytics.rows("start", name, since=since))
    if any(s > offers[-1] + ANSWER_WITHIN_S for s in starts):
        return 0
    streak = 0
    for ts in reversed(offers):
        if any(ts <= s <= ts + ANSWER_WITHIN_S for s in starts):
            break
        if now - ts < ANSWER_WITHIN_S:                      # too soon to call it ignored
            continue
        streak += 1
    return streak


def due(preds: list[Prediction], events: list[tuple[float, str]], offered: dict, now: float | None = None,
        skip: set[str] | frozenset = frozenset()) -> list[Prediction]:
    """The predictions whose time is now, not yet started today, not yet offered today, not muted and not backed off."""
    now = now if now is not None else time.time()
    today = day_key(now)
    started = {n for ts, n in events if day_key(ts) == today}
    cur = (_shifted_minute(now) + DAY_STARTS_AT)
    skip = set(muted()) | set(skip)
    out = []
    for p in preds:
        delta = cur - p.minute
        if OFFER_FROM <= delta <= OFFER_UNTIL and p.name not in started and p.name not in skip \
                and offered.get(p.name) != today:
            out.append(p)
    return out


def snapshot(now: float | None = None) -> dict:
    now = now if now is not None else time.time()
    ev = load_events(now)
    preds = predictions(ev, now)
    seen: dict[str, int] = {}
    for _, n in ev:
        seen[n] = seen.get(n, 0) + 1
    known = {p.name for p in preds}
    skip = set(muted())
    return {
        "habits": [{"name": p.name, "what": describe_action(p.name), "at": p.clock, "hits": p.hits,
                    "confidence": p.confidence, "daytype": p.daytype, "muted": p.name in skip} for p in preds],
        "learning": [{"name": n, "what": describe_action(n), "seen": c} for n, c in sorted(seen.items(), key=lambda kv: -kv[1])
                     if n not in known][:6],
        "autorun": interaction.get()["autorun"], "proactive": interaction.get()["proactive"],
    }


def describe() -> str:
    s = snapshot()
    if not s["habits"]:
        seen = ", ".join(f"{x['what']} ({x['seen']}x)" for x in s["learning"][:3])
        return "I haven't found a routine yet: I need you to start the same thing at about the same time on three days." + \
               (f" So far: {seen}." if seen else "")
    rows = [f"{h['what']} around {h['at']} on {h['daytype']}s{' (muted)' if h['muted'] else ''}" for h in s["habits"]]
    return "Your habits today: " + "; ".join(rows) + "."


# ---- the loop ---------------------------------------------------------------------------------------------
def present(a) -> bool:
    """Is he here and free to be spoken to?"""
    away = getattr(a, "away", None)
    if away is not None and getattr(away, "away", False):
        return False
    if getattr(a, "mode", "off") in ("dnd", "sleep") or getattr(a, "silent", False):
        return False
    if interaction.in_quiet_hours():
        return False
    for attr in ("dictation", "focus"):
        o = getattr(a, attr, None)
        if o is not None and (getattr(o, "on", False) or getattr(o, "active", False)):
            return False
    calls = getattr(a, "calls", None)
    if calls is not None and calls.audible():
        return False
    return not (getattr(a, "awaiting", False) or getattr(a, "heard", False))


async def run(a):
    """Offers (or starts) a predicted routine when its time comes."""
    from types import SimpleNamespace
    await asyncio.sleep(60)
    while True:
        try:
            prefs = interaction.get()
            if prefs["proactive"] and present(a):
                now = time.time()
                ev = await asyncio.to_thread(load_events, now)
                offered = _state().get("offered", {})
                preds = predictions(ev, now)
                backed_off = {p.name for p in preds if ignored_streak(p.name, now) >= BACK_OFF_AFTER}
                for p in due(preds, ev, offered, now, backed_off):
                    d = _state()
                    d.setdefault("offered", {})[p.name] = day_key(now)
                    _save(d)
                    what = describe_action(p.name)
                    if prefs["autorun"] and p.name in ROUTINES:
                        log.info("starting %s by itself (usual time %s)", p.name, p.clock)
                        analytics.record("notice", "autorun", True, 0, p.name)
                        await a.notify(f"[Proactive] It is about the time he usually starts {what} ({p.clock}), so you are "
                                       f"starting it now. Say so in one short sentence and call run_routine {p.name}.")
                    else:
                        log.info("offering %s (usual time %s)", p.name, p.clock)
                        analytics.record("notice", "offer", True, 0, p.name)           # detail = the habit
                        how = {"focus": "call focus with action=start", }.get(p.name, "")
                        if p.name in ROUTINES:
                            how = f"call run_routine {p.name}"
                        elif p.name.startswith("shortcut:"):
                            how = f"call shortcut with action=run and phrase \"{p.name[9:]}\""
                        await a.notify(f"[Proactive offer, not a request] He usually starts {what} around {p.clock} on "
                                       f"{p.daytype}s and has not yet today. Offer it in ONE short sentence "
                                       f"(\"Shall I start {what}, sir?\"); only if he says yes, {how}. If he ignores it, drop it.")
        except Exception as e:                                   # noqa: BLE001
            log.warning("predictions: %s", str(e)[:120])
        await asyncio.sleep(LOOP_EVERY_S)

"""Looking out for him: his people, his days and how he's doing. Each runs by itself, at most once a day, and only
when he's at the PC and free (predict.present), except the wind-down, which is what starts his quiet time.

- Mood check-in (checkin_at): "how are you actually doing?"; what he says is logged (care tool, mood). A few low
  days in a row and ROSE says so, kindly, and suggests talking to someone (his profile notes say how).
- Night wind-down (winddown_at): a short wrap-up of the day, one kind nudge to sleep, then Do Not Disturb.
  "Skip tonight" skips it once.
- Birthday eve (20:00): whose birthday is tomorrow (people.py), with a wish drafted in his voice, sent on his yes.
- Family check-ins: people he wants to keep up with every N days ("remind me to call Mom every 3 days").
- Friends gone quiet (Sunday 18:00): close friends he hasn't talked to in two weeks.
- Weekly review (Sunday 20:00): what he shipped, who he talked to, how late his nights were, what ROSE learned about
  him this week (he can delete any of it with forget), and one thing to try next week.
Kept in ~/.local/state/rose/care.json, on this PC.
"""
import asyncio
import datetime
import json
import logging
import os
import re
import subprocess
import threading
import time
from pathlib import Path

import config
import interaction

log = logging.getLogger("rose.care")
PATH = Path(os.environ.get("ROSE_CARE") or config.STATE_DIR / "care.json")
QUIET_DAYS = 14
LOW = 2                                  # a mood of 1-2 out of 5 is a low day
_lock = threading.Lock()


def _load() -> dict:
    try:
        d = json.loads(PATH.read_text())
        if isinstance(d, dict):
            return d
    except (OSError, ValueError):
        pass
    return {}


def _save(d: dict):
    PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1))
    os.chmod(tmp, 0o600)
    tmp.replace(PATH)


def _update(fn):
    with _lock:
        d = _load()
        out = fn(d)
        _save(d)
        return out


def _ran(d: dict, what: str, day: str) -> bool:
    return d.get("ran", {}).get(what) == day


def _mark(what: str, day: str):
    _update(lambda d: d.setdefault("ran", {}).__setitem__(what, day))


def _due(at: str, now: datetime.datetime) -> bool:
    if not at:
        return False
    h, m = (int(x) for x in at.split(":"))
    return (now.hour, now.minute) >= (h, m) and now.hour - h < 3


# ---- mood -----------------------------------------------------------------------------------------------------
def log_mood(score, note: str = "", now: float | None = None) -> str:
    try:
        s = int(score)
    except (TypeError, ValueError):
        return "error: a mood is 1 (awful) to 5 (great)"
    if not 1 <= s <= 5:
        return "error: a mood is 1 (awful) to 5 (great)"
    t = now or time.time()
    _update(lambda d: d.setdefault("mood", []).append({"ts": t, "score": s, "note": (note or "")[:200]}))
    low = low_streak()
    msg = f"Logged: {s}/5."
    if low >= 3:
        msg += (f" [For you, not to read out: that's {low} low days in a row. Say so gently, ask what's going on, and "
                "suggest he talks to someone he trusts or a counsellor; Tele-MANAS 14416 is free, 24/7.]")
    return msg


def low_streak() -> int:
    """Low days in a row, counting back from the latest (one entry per day: the day's lowest)."""
    by_day: dict[str, int] = {}
    for m in _load().get("mood", []):
        day = time.strftime("%Y-%m-%d", time.localtime(m["ts"]))
        by_day[day] = min(by_day.get(day, 5), m["score"])
    n = 0
    for day in sorted(by_day, reverse=True):
        if by_day[day] > LOW:
            break
        n += 1
    return n


def mood_history(days: int = 14) -> str:
    since = time.time() - days * 86400
    rows = [m for m in _load().get("mood", []) if m["ts"] >= since]
    if not rows:
        return "No moods logged lately."
    avg = sum(m["score"] for m in rows) / len(rows)
    return (f"Last {days} days: {len(rows)} check-ins, average {avg:.1f}/5; "
            + "; ".join(f"{time.strftime('%a %d', time.localtime(m['ts']))}: {m['score']}" + (f" ({m['note']})" if m["note"] else "")
                        for m in rows[-10:]))


# ---- family and friends -----------------------------------------------------------------------------------------
def keep_up(name: str, every_days) -> str:
    try:
        n = int(every_days)
    except (TypeError, ValueError):
        return "error: how many days between check-ins?"
    name = re.sub(r"\s+", " ", name or "").strip()[:40]
    if not name:
        return "error: who?"
    if n <= 0:
        _update(lambda d: d.setdefault("family", {}).pop(name, None))
        return f"No more reminders to check in with {name}."
    _update(lambda d: d.setdefault("family", {}).__setitem__(name, n))
    return f"I'll remind you if you haven't talked to {name} in {n} days."


def last_contact(name: str) -> float:
    """When he last talked with them: his last line to them (mystyle) or their last message (people.py)."""
    best = 0.0
    try:
        import mystyle
        d = mystyle._load()
        k = mystyle._find(d, name)
        if k and d["people"].get(k):
            best = d["people"][k][-1][0]
    except Exception:                                                # noqa: BLE001
        pass
    try:
        import people
        r = people._row(name)
        if r and r["last_ts"]:
            best = max(best, float(r["last_ts"]))
    except Exception:                                                # noqa: BLE001
        pass
    return best


def family_due(now: float | None = None) -> list[str]:
    now = now or time.time()
    out = []
    for name, every in _load().get("family", {}).items():
        last = last_contact(name)
        if not last or now - last > every * 86400:
            out.append(f"{name} (every {every} days; last {'never seen' if not last else str(int((now - last) // 86400)) + ' days ago'})")
    return out


def close_friends(n: int = 10) -> list[str]:
    """The people he writes to most (mystyle), plus any he named as close."""
    names = list(_load().get("close", []))
    try:
        import mystyle
        d = mystyle._load()
        ranked = sorted(d["people"], key=lambda k: len(d["people"][k]), reverse=True)
        names += [d["names"].get(k) or k.title() for k in ranked[:n]]
    except Exception:                                                # noqa: BLE001
        pass
    return list(dict.fromkeys(names))


def quiet_friends(now: float | None = None) -> list[str]:
    now = now or time.time()
    fam = set(_load().get("family", {}))
    out = []
    for name in close_friends():
        last = last_contact(name)
        if name not in fam and last and now - last > QUIET_DAYS * 86400:
            out.append(f"{name} ({int((now - last) // 86400)} days)")
    return out


def mark_close(name: str, on: bool = True) -> str:
    name = re.sub(r"\s+", " ", name or "").strip()[:40]

    def f(d):
        lst = d.setdefault("close", [])
        if on and name not in lst:
            lst.append(name)
        elif not on and name in lst:
            lst.remove(name)
    _update(f)
    return f"{name} is on your close-friends list." if on else f"{name} is off your close-friends list."


# ---- the weekly review -------------------------------------------------------------------------------------------
def _commits(since: float) -> list[str]:
    out = []
    root = Path(config.PROJECTS_DIR or Path.home() / "Projects")
    for git in list(root.glob("*/.git"))[:40]:
        repo = git.parent
        try:
            r = subprocess.run(["git", "-C", str(repo), "log", f"--since=@{int(since)}", "--format=%s", "--no-merges"],
                               capture_output=True, text=True, timeout=10)
            subjects = [x for x in r.stdout.splitlines() if x.strip()]
        except (OSError, subprocess.TimeoutExpired):
            continue
        if subjects:
            out.append(f"{repo.name}: {len(subjects)} commits ({'; '.join(subjects[:3])})")
    return out


def _talked_to(since: float) -> list[str]:
    try:
        import mystyle
        d = mystyle._load()
        counts = {d["names"].get(k) or k.title(): sum(1 for ts, _ in rows if ts >= since) for k, rows in d["people"].items()}
        return [f"{k} ({v})" for k, v in sorted(counts.items(), key=lambda x: -x[1]) if v][:8]
    except Exception:                                                # noqa: BLE001
        return []


def _late_nights(since: float) -> str:
    """How late he was up: the latest time each night that he talked to ROSE (analytics), after midnight."""
    try:
        import analytics
        late = []
        for ev in analytics.rows(since=since):
            t = time.localtime(ev["ts"])
            if t.tm_hour < 5:
                late.append(t.tm_hour + t.tm_min / 60)
        if not late:
            return "no nights past midnight that ROSE saw"
        return f"up past midnight on about {len({round(x) for x in late})} nights, latest around {int(max(late))}:{int(max(late) % 1 * 60):02d}"
    except Exception:                                                # noqa: BLE001
        return "unknown"


def learned_this_week(since: float | None = None) -> str:
    """What ROSE learned about him lately, with ids, so nothing is hidden and any of it can be forgotten."""
    since = since or time.time() - 7 * 86400
    import memory
    with memory._lock:
        db = memory._conn()
        notes = db.execute("SELECT id, text FROM notes WHERE ts >= ? AND kind != 'profile' ORDER BY ts", (since,)).fetchall()
        prefs = db.execute("SELECT key, value FROM prefs WHERE ts >= ?", (since,)).fetchall()
    if not notes and not prefs:
        return "ROSE learned nothing new about you this week."
    out = [f"#{r['id']} {r['text'][:160]}" for r in notes[:20]]
    out += [f"preference {r['key']}: {r['value'][:100]}" for r in prefs[:10]]
    return "Learned this week (he can say 'forget #N'): " + "; ".join(out)


def weekly(now: float | None = None) -> str:
    now = now or time.time()
    since = now - 7 * 86400
    parts = [
        "Shipped: " + ("; ".join(_commits(since)) or "no commits ROSE could find"),
        "Talked to most: " + (", ".join(_talked_to(since)) or "nobody ROSE saw"),
        "Nights: " + _late_nights(since),
        "Mood: " + mood_history(7),
        learned_this_week(since),
    ]
    try:
        import work
        parts.append(work.moved(since))
    except Exception:                                                # noqa: BLE001
        pass
    q = quiet_friends(now)
    if q:
        parts.append("Gone quiet: " + ", ".join(q))
    return "\n".join(parts)


def status() -> str:
    d = _load()
    s = interaction.get()
    return (f"Check-in {s.get('checkin_at') or 'off'}; wind-down {s.get('winddown_at') or 'off'}; "
            f"family: {', '.join(f'{k} every {v} days' for k, v in d.get('family', {}).items()) or 'none'}; "
            f"close friends I watch: {', '.join(close_friends()[:8]) or 'none yet'}.")


# ---- the loop ----------------------------------------------------------------------------------------------------
async def _birthday_eve(a, today: str):
    import people
    names = [x.split(" (")[0] for x in people.birthdays_soon(1) if "(in 1 days)" in x]
    if not names:
        return
    drafts = []
    ar = getattr(a, "autoreply", None)
    for n in names:
        if ar is not None and getattr(a, "client", None):
            out = await ar.draft_for(n, "happy birthday for tomorrow, warm and short, the way I'd wish them")
            if not out.startswith("error"):
                drafts.append(out.split(". Read it")[0])
    await a.notify("[Birthday tomorrow, not a request] Tell him whose birthday is tomorrow: " + ", ".join(names) +
                   (". " + " ".join(drafts) + " Offer to send it at midnight or in the morning (pending_reply send)." if drafts else "."))


async def _winddown(a):
    import daymem
    try:
        day = daymem.DayMemory().status()
    except Exception:                                                # noqa: BLE001
        day = ""
    await a.notify("[Night wind-down, not a request] It's his wind-down time. In three short sentences: what he got done "
                   "today (from this), anything that can wait till tomorrow, and one warm nudge to sleep. Then he's in Do "
                   "Not Disturb. Day: " + (day or "no plan today"))
    await asyncio.sleep(60)
    if getattr(a, "mode", "off") == "off":
        a.set_mode("dnd")
        _update(lambda d: d.__setitem__("dnd_at", datetime.datetime.now().isoformat(timespec="minutes")))


def _dnd_over(d: dict, now) -> bool:
    """The wind-down's Do Not Disturb ends at the first 6 am after it began: the same morning for a wind-down after
    midnight (00:30), the next morning for one before (23:30)."""
    if d.get("dnd_at"):
        try:
            start = datetime.datetime.fromisoformat(d["dnd_at"])
        except ValueError:
            return True
        return now >= start and now.hour >= 6 and (now.date() > start.date() or start.hour < 6)
    since = d.get("dnd_since")                       # what older versions wrote: the date it began
    return bool(since) and since != now.date().isoformat() and now.hour >= 6


async def run(a):
    await asyncio.sleep(150)
    import predict
    while True:
        try:
            now = datetime.datetime.now()
            today = now.date().isoformat()
            s = interaction.get()
            d = _load()
            if (d.get("dnd_at") or d.get("dnd_since")) and _dnd_over(d, now):      # the wind-down's DND ends in the morning
                _update(lambda x: (x.pop("dnd_at", None), x.pop("dnd_since", None)))
                if getattr(a, "mode", "off") == "dnd":
                    a.set_mode("off")
                d = _load()
            here = predict.present(a)
            if _due(s.get("winddown_at", ""), now) and not _ran(d, "winddown", today) and getattr(a, "mode", "off") == "off":
                _mark("winddown", today)
                if d.get("skip") == today:
                    log.info("wind-down skipped tonight")
                else:
                    await _winddown(a)
            elif here and _due(s.get("checkin_at", ""), now) and not _ran(d, "checkin", today):
                _mark("checkin", today)
                await a.notify("[Daily check-in, not a request] Ask him, warmly and in one line, how he's actually doing "
                               "today. When he answers, log it (care action=mood, score 1-5 from what he said, note).")
            elif here and now.hour >= 20 and not _ran(d, "birthday", today):
                _mark("birthday", today)
                await _birthday_eve(a, today)
            elif here and now.hour >= 19 and not _ran(d, "family", today):
                _mark("family", today)
                due = family_due()
                if due:
                    await a.notify("[Family check-in, not a request] He asked to keep up with these; remind him in a line "
                                   "or two: " + "; ".join(due))
            elif here and now.weekday() == 6 and now.hour >= 18 and not _ran(d, "quiet", today):
                _mark("quiet", today)
                q = quiet_friends()
                if q:
                    await a.notify("[Friends gone quiet, not a request] Close friends he hasn't talked to in a while; "
                                   "mention them in one line, no guilt: " + ", ".join(q))
            elif here and now.weekday() == 6 and now.hour >= 20 and not _ran(d, "weekly", today):
                _mark("weekly", today)
                text = await asyncio.to_thread(weekly)
                await a.notify("[Weekly review, not a request] His week, from what ROSE saw. Give it in under a minute, "
                               "honest and warm, then one thing to try next week. Mention what ROSE learned and that he "
                               "can say 'forget' to remove any of it:\n" + text)
        except Exception as e:                                       # noqa: BLE001
            log.warning("care: %s", str(e)[:160])
        await asyncio.sleep(60)


def skip_tonight() -> str:
    """Skip the next wind-down: tonight's, which for a time after midnight ("00:30") falls on tomorrow's date."""
    now = datetime.datetime.now()
    night = now.date()
    try:
        hh, mm = (int(x) for x in (interaction.get().get("winddown_at") or "").split(":"))
        if (now.hour, now.minute) > (hh, mm):
            night = datetime.date.fromordinal(night.toordinal() + 1)
    except ValueError:
        pass
    _update(lambda d: d.__setitem__("skip", night.isoformat()))
    return "No wind-down tonight."

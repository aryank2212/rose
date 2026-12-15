"""College and learning: exams and a revision plan, his timetable and a nudge before each class, notes on what was
taught, things he wants to learn (one short resource a day), interview / viva and language practice, and reading a
page or PDF aloud a part at a time. In ~/.local/share/rose/study.json, on this PC.

The quizzes themselves are the practice coach's (coach.py, the practice tool); study blocks are focus sessions
(focus.py) that also start his focus playlist (interaction focus_playlist) when he has one.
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

log = logging.getLogger("rose.study")
PATH = Path(os.environ.get("ROSE_STUDY") or config.DATA_DIR / "study.json")
CLASS_NUDGE_MIN = 10
RESOURCE_AT = 18                         # the day's learning suggestion, from 18:00
READ_CHUNK = 900
DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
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
    tmp.replace(PATH)


def _update(fn):
    with _lock:
        d = _load()
        out = fn(d)
        _save(d)
        return out


def _clean(s, n=200) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()[:n]


# ---- exams and the revision plan --------------------------------------------------------------------------------
def exam(subject: str, date: str, topics: str = "") -> str:
    subject = _clean(subject, 40)
    try:
        day = datetime.date.fromisoformat(_clean(date, 10))
    except ValueError:
        return "error: the exam date as YYYY-MM-DD"
    if not subject:
        return "error: which subject?"
    tl = [t.strip() for t in re.split(r"[,;\n]", topics or "") if t.strip()]
    _update(lambda d: d.setdefault("exams", {}).__setitem__(subject.lower(), {"subject": subject, "date": day.isoformat(),
                                                                              "topics": tl}))
    return f"{subject} exam on {day.strftime('%a %d %b')}" + (f", {len(tl)} topics." if tl else ". Tell me the topics for a plan.")


def exams(today: datetime.date | None = None) -> str:
    today = today or datetime.date.today()
    rows = sorted((e for e in _load().get("exams", {}).values() if e["date"] >= today.isoformat()), key=lambda e: e["date"])
    if not rows:
        return "No exams coming up."
    return "Exams: " + "; ".join(f"{e['subject']} {datetime.date.fromisoformat(e['date']).strftime('%a %d %b')} "
                                 f"(in {(datetime.date.fromisoformat(e['date']) - today).days} days)" for e in rows)


def plan(today: datetime.date | None = None, per_day: int = 2) -> str:
    """Revision until each exam: its topics spread over the days left (classes counted), a mock day just before."""
    today = today or datetime.date.today()
    rows = sorted((e for e in _load().get("exams", {}).values() if e["date"] > today.isoformat()), key=lambda e: e["date"])
    if not rows:
        return "No exams to plan for."
    days: dict[datetime.date, list[str]] = {}
    for e in rows:
        end = datetime.date.fromisoformat(e["date"])
        avail = [today + datetime.timedelta(days=i) for i in range((end - today).days)]
        if not avail:
            continue
        topics = e["topics"] or ["the whole syllabus"]
        study_days = avail[:-1] or avail
        for i, t in enumerate(topics):
            day = study_days[min(i * len(study_days) // max(1, len(topics)), len(study_days) - 1)]
            days.setdefault(day, []).append(f"{e['subject']}: {t}")
        days.setdefault(avail[-1], []).append(f"{e['subject']}: revise everything, one past paper")
    tt = _load().get("timetable", [])
    out = []
    for day in sorted(days)[:14]:
        classes = [c for c in tt if c["day"] == DAYS[day.weekday()]]
        busy = f" (classes till {max(c['end'] for c in classes)})" if classes else ""
        out.append(f"{day.strftime('%a %d %b')}{busy}: " + "; ".join(days[day][:per_day + 2]))
    return "Revision plan. " + " | ".join(out) + " | Quiz yourself with the practice tool (generate on a topic)."


# ---- timetable and what was taught ------------------------------------------------------------------------------
def add_class(day: str, start: str, end: str, subject: str, room: str = "") -> str:
    import interaction
    day = _clean(day, 12).lower()
    day = next((d for d in DAYS if d.startswith(day[:3])), "")
    s, e = interaction.parse_clock(start), interaction.parse_clock(end)
    if not day or not s or not e or not _clean(subject):
        return "error: a class needs a day, start and end times and a subject"
    row = {"day": day, "start": s, "end": e, "subject": _clean(subject, 40), "room": _clean(room, 20)}

    def f(d):
        tt = [c for c in d.get("timetable", []) if not (c["day"] == day and c["start"] == s)]
        d["timetable"] = sorted(tt + [row], key=lambda c: (DAYS.index(c["day"]), c["start"]))
    _update(f)
    return f"{row['subject']} on {day.title()} {s}-{e}" + (f" in {row['room']}" if row["room"] else "") + "."


def clear_timetable() -> str:
    _update(lambda d: d.__setitem__("timetable", []))
    return "Timetable cleared."


def classes_on(day: datetime.date | None = None) -> str:
    day = day or datetime.date.today()
    cs = [c for c in _load().get("timetable", []) if c["day"] == DAYS[day.weekday()]]
    if not cs:
        return f"No classes on {DAYS[day.weekday()].title()}."
    return f"{DAYS[day.weekday()].title()}: " + "; ".join(f"{c['start']} {c['subject']}" + (f" ({c['room']})" if c["room"] else "")
                                                           for c in cs)


def next_class(now: datetime.datetime) -> dict | None:
    cs = [c for c in _load().get("timetable", []) if c["day"] == DAYS[now.weekday()]]
    for c in cs:
        h, m = (int(x) for x in c["start"].split(":"))
        mins = (h * 60 + m) - (now.hour * 60 + now.minute)
        if 0 <= mins <= CLASS_NUDGE_MIN:
            return c
    return None


def taught(subject: str, text: str) -> str:
    subject, text = _clean(subject, 40), _clean(text, 600)
    if not subject or not text:
        return "error: which class, and what was taught?"
    _update(lambda d: d.setdefault("taught", []).append({"ts": time.time(), "subject": subject, "text": text}))
    return f"Saved for {subject}."


def taught_notes(subject: str = "") -> str:
    k = _clean(subject).lower()
    rows = [r for r in _load().get("taught", []) if not k or k in r["subject"].lower()]
    if not rows:
        return "No class notes yet" + (f" for {subject}." if subject else ".")
    return "; ".join(f"{time.strftime('%d %b', time.localtime(r['ts']))} {r['subject']}: {r['text']}" for r in rows[-12:])


# ---- learning ---------------------------------------------------------------------------------------------------------
def learn(topic: str) -> str:
    topic = _clean(topic, 60)
    if not topic:
        return "error: what do you want to learn?"
    _update(lambda d: d.setdefault("learning", {}).setdefault(topic.lower(), {"topic": topic, "done": [], "added": time.time()}))
    return f"{topic} is on your learning list; I'll suggest something short for it now and then."


def learned(topic: str, what: str) -> str:
    k = _clean(topic, 60).lower()
    d = _load().get("learning", {})
    key = k if k in d else next((x for x in d if k and k in x), None)
    if not key:
        return f"error: {topic} isn't on your learning list"
    _update(lambda x: x["learning"][key]["done"].append({"ts": time.time(), "what": _clean(what, 200)}))
    return f"Nice. Logged for {d[key]['topic']}: {_clean(what, 200)}."


def learning() -> str:
    d = _load().get("learning", {})
    if not d:
        return "Your learning list is empty."
    return "Learning: " + "; ".join(f"{v['topic']} ({len(v['done'])} done" + (f", last: {v['done'][-1]['what']}" if v["done"] else "") + ")"
                                    for v in d.values())


def stop_learning(topic: str) -> str:
    k = _clean(topic, 60).lower()
    gone = _update(lambda d: d.setdefault("learning", {}).pop(k, None))
    return f"Took {topic} off your list." if gone else f"error: {topic} isn't on your list"


# ---- practice: interviews, vivas, languages ------------------------------------------------------------------------
def practice_brief(kind: str, topic: str, level: str = "") -> str:
    """Instructions for the model to run a spoken practice session; it logs the result with practice_done."""
    topic = _clean(topic, 60) or ("DSA" if kind == "interview" else "Japanese" if kind == "language" else "DBMS")
    past = [r for r in _load().get("practice", []) if r["topic"].lower() == topic.lower()][-3:]
    history = ("Last time: " + "; ".join(r["stuck"] for r in past if r["stuck"]) + ". Start there.") if past else ""
    if kind == "language":
        return (f"Run a short spoken {topic} drill at {level or 'beginner'} level: 6 to 8 prompts, one at a time (a word or "
                f"phrase to say, then a tiny sentence to make). Say each prompt slowly, wait for him, correct gently, keep it "
                f"fun. At the end, call study action=practice_done with topic={topic} and what he found hard. {history}")
    who = "a friendly placement interviewer" if kind == "interview" else "his professor taking a viva"
    return (f"Be {who} on {topic}. Ask 5 questions, one at a time, easy to hard; wait for each answer, then say briefly "
            f"what was right and what was missing. No hints unless he asks. At the end, tell him where he got stuck and "
            f"call study action=practice_done with topic={topic} and stuck=those points. {history}")


def practice_done(topic: str, stuck: str = "") -> str:
    _update(lambda d: d.setdefault("practice", []).append({"ts": time.time(), "topic": _clean(topic, 60), "stuck": _clean(stuck, 300)}))
    return "Saved. Next time we start from where you got stuck." if stuck else "Saved."


# ---- reading aloud ------------------------------------------------------------------------------------------------------
def start_reading(text: str, source: str = "") -> str:
    import summaries
    t = summaries.clean(text or "")
    if len(t) < 40:
        return "error: there's nothing to read there"
    _update(lambda d: d.__setitem__("reading", {"text": t[:200_000], "pos": 0, "source": _clean(source, 80)}))
    return next_part()


def next_part() -> str:
    r = _load().get("reading")
    if not r:
        return "error: nothing is being read; say what to read"
    t, pos = r["text"], r["pos"]
    if pos >= len(t):
        return "That's the end."
    end = min(len(t), pos + READ_CHUNK)
    cut = t.rfind(". ", pos, end)
    end = cut + 1 if cut > pos + 300 and end < len(t) else end
    part = t[pos:end].strip()
    _update(lambda d: d["reading"].__setitem__("pos", end))
    left = max(0, round(100 * (1 - end / len(t))))
    return (f"[Read this aloud exactly, then stop and wait; he can ask about it or say continue] {part} "
            f"[{left}% left{'' if left else ', the end'}]")


# ---- the loop: class nudges, the day's learning suggestion ----------------------------------------------------------
async def run(a):
    import predict
    await asyncio.sleep(100)
    nudged: set[str] = set()
    suggested = ""
    while True:
        try:
            now = datetime.datetime.now()
            c = next_class(now)
            key = f"{now.date()} {c['start']} {c['subject']}" if c else ""
            if c and key not in nudged and predict.present(a):
                nudged.add(key)
                await a.notify(f"[Class soon, not a request] Tell him in a few words: {c['subject']} at {c['start']}"
                               + (f" in {c['room']}" if c["room"] else "") + ".")
            d = _load().get("learning", {})
            if d and now.hour >= RESOURCE_AT and suggested != now.date().isoformat() and predict.present(a):
                suggested = now.date().isoformat()
                topic = sorted(d.values(), key=lambda v: (v["done"][-1]["ts"] if v["done"] else v["added"]))[0]["topic"]
                await a.notify(f"[Learning, not a request] He's learning {topic}. Find ONE short, good, free resource for "
                               f"it right now (web_search: a 10-20 minute read or video) and suggest it in one line.")
        except Exception as e:                                       # noqa: BLE001
            log.warning("study: %s", str(e)[:120])
        await asyncio.sleep(60)

"""Your calendar, acted on: deep-work blocks become focus sessions, meetings hold messages, and you are briefed
five minutes before each meeting.

  - A block named like deep work ("Focus", "Deep work", "Study", "Coding", "Writing") is offered as a focus session
    when it starts (started by itself with autorun on), for as long as it lasts.
  - During a meeting ("Meeting", "Call", "Sync", "Standup", "Interview", "1:1", "Review", or a Meet/Zoom link)
    messages aren't read out; one summary follows when it ends. An urgent message from a VIP still gets through.
  - Five minutes before a meeting: what it is, where, what you have in memory about it, and related to-dos.
"""
import asyncio
import datetime
import logging
import re
import time

import interaction

log = logging.getLogger("rose.calwatch")
FOCUS = re.compile(r"\b(focus|deep work|study|studying|coding|code|writing|write|revision|dsa|practice)\b", re.I)
MEETING = re.compile(r"\b(meeting|meet|call|sync|standup|stand-up|interview|1:1|one on one|review|demo|class|lecture)\b|"
                     r"meet\.google|zoom\.us|teams\.microsoft", re.I)
PREP_BEFORE_MIN = 5
LOOP_S = 45
_state = {"busy_until": 0.0, "busy_title": "", "done": set()}


def _minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def kind(ev: dict) -> str:
    text = f"{ev.get('title', '')} {ev.get('where', '')}"
    if MEETING.search(text):
        return "meeting"
    if FOCUS.search(ev.get("title", "")):
        return "focus"
    return ""


def in_meeting(now: float | None = None) -> bool:
    return (now if now is not None else time.time()) < _state["busy_until"]


def plan(events: list[dict], now: datetime.datetime, done: set) -> list[tuple[str, dict]]:
    """What to do about today's timed events at `now`: ("prep" | "focus" | "meeting", event), each once."""
    out = []
    cur = now.hour * 60 + now.minute
    for e in events:
        if not e.get("time") or not e.get("end") or e.get("day") != now.date().isoformat():
            continue
        start, end = _minutes(e["time"]), _minutes(e["end"])
        if end <= start:
            end += 24 * 60
        k, key = kind(e), f"{e['day']} {e['time']} {e['title']}"
        if k == "meeting" and start - PREP_BEFORE_MIN <= cur < start and ("prep", key) not in done:
            out.append(("prep", e))
        if start <= cur < end and k and (k, key) not in done:
            out.append((k, e))
    return out


def prep_text(e: dict) -> str:
    import memory
    words = " ".join(w for w in re.findall(r"[A-Za-z][\w'-]{3,}", e["title"]) if w.lower() not in ("meeting", "call", "with", "sync"))
    found = memory.recall(words, 4) if words else ""
    todos = [t["text"] for t in memory.todo_rows("open") if words and any(w.lower() in t["text"].lower() for w in words.split())][:3]
    lines = [f"\"{e['title']}\" at {e['time']}" + (f" ({e['where'][:80]})" if e.get("where") else "")]
    if found and not found.startswith("nothing in memory"):
        lines.append("From memory:\n" + found[:600])
    if todos:
        lines.append("Related to-dos: " + "; ".join(todos))
    return "\n".join(lines)


async def run(a):
    await asyncio.sleep(75)
    while True:
        try:
            import agenda
            if agenda.calendar_url():
                today = datetime.date.today()
                events = await asyncio.to_thread(agenda.events_between, today, today)
                now = datetime.datetime.now()
                for what, e in plan(events, now, _state["done"]):
                    key = f"{e['day']} {e['time']} {e['title']}"
                    _state["done"].add((what, key))
                    end = datetime.datetime.combine(now.date(), datetime.time(*map(int, e["end"].split(":"))))
                    left = max(5, int((end - now).total_seconds() // 60))
                    if what == "meeting":
                        _state["busy_until"], _state["busy_title"] = end.timestamp(), e["title"]
                        log.info("in a meeting until %s: messages held", e["end"])
                    elif what == "prep" and interaction.get()["proactive"]:
                        import predict
                        if predict.present(a):
                            await a.notify("[Meeting prep, not a request] In five minutes:\n" + await asyncio.to_thread(prep_text, e)
                                           + "\nBrief him in two or three short sentences.")
                    elif what == "focus" and interaction.get()["proactive"] and not a.focus.active:
                        if interaction.get()["autorun"]:
                            a.focus.start(left)
                            await a.notify(f"[Proactive] His calendar block \"{e['title']}\" started: you began a {left}-minute "
                                           "focus session. Tell him in one short sentence.")
                        else:
                            await a.notify(f"[Proactive offer, not a request] His calendar block \"{e['title']}\" starts now "
                                           f"({left} minutes). Offer a focus session for it in one short sentence; if he says "
                                           f"yes, call focus with action=start and minutes={left}.")
                if len(_state["done"]) > 200:
                    _state["done"] = {d for d in _state["done"] if d[1].startswith(datetime.date.today().isoformat())}
        except Exception as e:                                   # noqa: BLE001
            log.warning("calendar watch: %s", str(e)[:120])
        await asyncio.sleep(LOOP_S)

"""A morning briefing that runs itself: the first time you're at the PC after your morning time, ROSE tells you the day.

Calendar, reminders and to-dos due today, the weather, what came in overnight (messages, finished jobs, changed
watches) and birthdays, in under a minute. The time is yours ("morning briefing at 8"), or the time you usually start
your morning plan (predict.py), or 08:30. Once a day, and never while you are away, in Do Not Disturb or quiet hours.
"""
import asyncio
import datetime
import logging
import os
import time

import interaction

log = logging.getLogger("rose.morning")
DEFAULT_AT = "08:30"
OVERNIGHT_FROM = 20                      # "overnight" starts at 20:00 the evening before
_state = {"day": ""}


def when() -> str:
    """The morning time: his setting, else his usual morning plan time, else 08:30."""
    at = interaction.get().get("morning_at", "")
    if at:
        return at
    try:
        import predict
        for p in predict.predictions(predict.load_events()):
            if p.name == "morning_plan":
                return p.clock
    except Exception:                                                # noqa: BLE001
        pass
    return DEFAULT_AT


def weather(client) -> str:
    if client is None:
        return ""
    city = interaction.get().get("city", "") or "my current location (India)"
    try:
        import research
        return research.lookup(client, f"Weather today in {city}: conditions, high and low, chance of rain, in one sentence").text
    except Exception as e:                                           # noqa: BLE001
        log.info("morning: no weather (%s)", e)
        return ""


def gather(a, now: datetime.datetime | None = None) -> str:
    import agenda
    import briefing
    import memory
    now = now or datetime.datetime.now()
    today = now.date()
    parts = [f"It is {now:%A %-d %B}."]
    events = agenda.events_between(today, today) if agenda.calendar_url() else []
    if events:
        parts.append("Calendar: " + "; ".join(f"{e['time'] or 'all day'} {e['title']}" for e in events[:8]))
    elif agenda.calendar_url():
        parts.append("Calendar: nothing today.")
    start = time.mktime(today.timetuple())
    rem = [r for r in agenda.reminder_rows() if start <= r["at"] < start + 86400]
    if rem:
        parts.append("Reminders today: " + "; ".join(f"{time.strftime('%H:%M', time.localtime(r['at']))} {r['text']}" for r in rem[:6]))
    due = [t["text"] for t in memory.todo_rows("open") if (t["due"] or "") and t["due"] <= today.isoformat()]
    if due:
        parts.append(f"To-dos due: {len(due)}: " + "; ".join(due[:5]))
    try:
        import projects
        pdue = projects.due(today)
        if pdue:
            parts.append("Project tasks due: " + "; ".join(pdue[:6]))
    except Exception:                                                # noqa: BLE001
        pass
    w = weather(getattr(a, "client", None))
    if w:
        parts.append("Weather: " + w)
    try:
        import shutil
        import work
        if shutil.which("gh") and not os.environ.get("ROSE_NO_GITHUB"):
            gh = work.github_digest()
            if "all quiet" not in gh and "couldn't" not in gh:
                parts.append(gh)
    except Exception:                                                # noqa: BLE001
        pass
    since = time.mktime((today - datetime.timedelta(days=1)).timetuple()) + OVERNIGHT_FROM * 3600
    overnight = briefing.text(a, since, "overnight")
    if not overnight.startswith("Nothing new"):
        parts.append(overnight.split(":\n", 1)[-1])
    return "\n".join(parts)


def due_now(now: datetime.datetime, day_done: str) -> bool:
    at = when()
    return now.strftime("%H:%M") >= at and now.date().isoformat() != day_done and now.hour < 14


async def run(a):
    await asyncio.sleep(90)
    while True:
        try:
            now = datetime.datetime.now()
            if interaction.get().get("morning", True) and due_now(now, _state["day"]):
                import predict
                if predict.present(a):
                    _state["day"] = now.date().isoformat()
                    text = await asyncio.to_thread(gather, a, now)
                    import analytics
                    analytics.record("notice", "morning", True, 0, "")
                    await a.notify("[Morning briefing, not a request] Good morning. Tell him his day in under a minute, "
                                   "warmly, most important first (meetings and what is due before messages):\n" + text)
        except Exception as e:                                       # noqa: BLE001
            log.warning("morning briefing: %s", str(e)[:120])
        await asyncio.sleep(60)

"""Mission clock: big countdowns to the deadlines that matter.

"Rose, add a mission: GSoC proposal, Dec 20 6pm." The nearest one sits on
the notch badge as "T-2d 4h", the HUD shows the next three, and Rose tells
you when one's time comes. Missions are kept in missions.json in Rose's
data folder.
"""

from __future__ import annotations

import asyncio
import re
import time
from datetime import datetime, timedelta
from typing import Any

from ..core import paths
from ..core.skills import Skill
from ..core.textio import JsonFile
from ..core.tools import tool
from ._hud_core import clock_text, countdown, duration_words, plural

MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
          "november", "december")
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
END_OF_DAY = (23, 59)
KEEP_PASSED = 24 * 3600  # a passed mission stays listed for a day, then goes


def month_number(word: str) -> int | None:
    word = word.lower().rstrip(".")
    if len(word) < 3:
        return None
    for i, name in enumerate(MONTHS, 1):
        if name.startswith(word) or (word == "sept" and i == 9):
            return i
    return None


def weekday_number(word: str) -> int | None:
    word = word.lower()
    if len(word) < 3:
        return None
    for i, name in enumerate(WEEKDAYS):
        if name.startswith(word) or (word in ("tues", "thur", "thurs") and name.startswith(word[:3])):
            return i
    return None


def parse_clock(text: str) -> tuple[int, int] | None:
    """'6pm', '6 pm', '18:00', '6:30 am', 'noon', 'midnight' -> (hour, minute)."""
    t = text.strip().lower().replace(".", "")
    t = re.sub(r"^at\s+", "", t)
    if t == "noon":
        return 12, 0
    if t in ("midnight", "end of day", "eod"):
        return END_OF_DAY
    m = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", t)
    if not m:
        return None
    hh, mm, ampm = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    if ampm:
        if not 1 <= hh <= 12:
            return None
        if ampm == "pm" and hh < 12:
            hh += 12
        if ampm == "am" and hh == 12:
            hh = 0
    elif m.group(2) is None and hh > 24:
        return None
    if hh == 24 and mm == 0:
        return END_OF_DAY
    if not (0 <= hh < 24 and 0 <= mm < 60):
        return None
    return hh, mm


def _at(day: datetime, clock: tuple[int, int] | None) -> datetime:
    hh, mm = clock or END_OF_DAY
    return day.replace(hour=hh, minute=mm, second=0, microsecond=0)


_TIME_TAIL = r"(?:\s+(?:at\s+)?(?P<time>.+))?"
_MD = re.compile(r"(?P<mon>[a-z]+)\.?\s+(?P<day>\d{1,2})(?:st|nd|rd|th)?(?:\s+(?P<year>\d{4}))?" + _TIME_TAIL)
_DM = re.compile(r"(?P<day>\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?(?P<mon>[a-z]+)\.?(?:\s+(?P<year>\d{4}))?" + _TIME_TAIL)
_ISO = re.compile(r"(?P<year>\d{4})-(?P<mon>\d{1,2})-(?P<day>\d{1,2})(?:[ t](?:at\s+)?(?P<time>.+))?")
_REL = re.compile(r"(?:in\s+)?(?P<n>a|an|one|\d+(?:\.\d+)?)\s+(?P<unit>minute|min|hour|hr|day|week|month)s?"
                  r"(?:\s+(?:at\s+)?(?P<time>.+))?")
_WORD = re.compile(r"(?:(?P<next>next|this)\s+)?(?P<word>today|tonight|tomorrow|[a-z]+)" + _TIME_TAIL)


def _date_with_clock(year: int, mon: int, day: int, time_text: str | None, now: datetime,
                     year_given: bool) -> datetime | None:
    clock = None
    if time_text:
        clock = parse_clock(time_text)
        if clock is None:
            return None
    try:
        when = _at(datetime(year, mon, day), clock)
    except ValueError:
        return None
    if not year_given and when < now:
        try:
            when = when.replace(year=year + 1)
        except ValueError:
            return None
    return when


def parse_deadline(text: str, now: datetime | None = None) -> datetime | None:
    """Understands 'Dec 20 6pm', '20 December', 'December 20th at 18:30', '2027-01-05',
    'in 3 days', 'in 2 weeks', 'in 5 hours', 'tomorrow 9am', 'friday', 'next friday 5pm',
    'tonight', '9pm'. A date without a time means the end of that day (23:59)."""
    now = (now or datetime.now()).replace(microsecond=0)
    t = re.sub(r"[,]", " ", (text or "").strip().lower())
    t = re.sub(r"\s+", " ", t).strip()
    t = re.sub(r"^(?:by|on|due|at|before)\s+", "", t)
    t = re.sub(r"\s+from now$", "", t)
    if not t:
        return None

    m = _REL.fullmatch(t)
    if m:
        n = 1.0 if m.group("n") in ("a", "an", "one") else float(m.group("n"))
        unit = m.group("unit")
        if unit in ("minute", "min"):
            return now + timedelta(minutes=n)
        if unit in ("hour", "hr"):
            return now + timedelta(hours=n)
        days = n * {"day": 1, "week": 7, "month": 30}[unit]
        when = now + timedelta(days=days)
        if m.group("time"):
            clock = parse_clock(m.group("time"))
            if clock is None:
                return None
            when = _at(when, clock)
        return when

    m = _ISO.fullmatch(t)
    if m:
        return _date_with_clock(int(m.group("year")), int(m.group("mon")), int(m.group("day")),
                                m.group("time"), now, True)

    for rx in (_MD, _DM):
        m = rx.fullmatch(t)
        if m and month_number(m.group("mon")):
            year = int(m.group("year")) if m.group("year") else now.year
            return _date_with_clock(year, month_number(m.group("mon")) or 1, int(m.group("day")),
                                    m.group("time"), now, bool(m.group("year")))

    m = _WORD.fullmatch(t)
    if m:
        word, time_text = m.group("word"), m.group("time")
        clock = None
        if time_text:
            clock = parse_clock(time_text)
            if clock is None:
                return None
        day: datetime | None = None
        if word == "today":
            day = now
        elif word == "tonight":
            day, clock = now, clock or (21, 0)
        elif word == "tomorrow":
            day = now + timedelta(days=1)
        else:
            wd = weekday_number(word)
            if wd is not None:
                ahead = (wd - now.weekday()) % 7
                day = now + timedelta(days=ahead)
                if ahead == 0 and (m.group("next") == "next" or _at(day, clock) <= now):
                    day += timedelta(days=7)
        if day is not None:
            return _at(day, clock)

    # A time on its own, the "time then date" order, or one of the reminder forms.
    parts = t.split(" ")
    for cut in (1, 2):
        if len(parts) > cut and parse_clock(" ".join(parts[:cut])):
            rest = " ".join(parts[cut:])
            rest = re.sub(r"^on\s+", "", rest)
            base = parse_deadline(rest, now)
            if base is not None:
                hh, mm = parse_clock(" ".join(parts[:cut])) or END_OF_DAY
                return base.replace(hour=hh, minute=mm, second=0)
    clock = parse_clock(t)
    if clock:
        when = _at(now, clock)
        return when if when > now else when + timedelta(days=1)
    try:
        from .messages import parse_when  # noqa: PLC0415

        return parse_when(t, now)
    except Exception:  # noqa: BLE001
        return None


def when_words(at: datetime) -> str:
    return f"{at:%A} {at:%B} {at.day} at {clock_text(at)}"


def left_words(seconds: float) -> str:
    return "now" if seconds <= 0 else f"in {duration_words(seconds)}"


def find_mission(missions: list[dict[str, Any]], name: str) -> dict[str, Any] | None:
    key = name.strip().lower()
    if not key:
        return None
    for m in missions:
        if m["name"].lower() == key:
            return m
    hits = [m for m in missions if key in m["name"].lower() or m["name"].lower() in key]
    return hits[0] if len(hits) == 1 else None


def badge_text(mission: dict[str, Any] | None, now: float) -> str:
    if not mission:
        return ""
    return f"{countdown(float(mission['at']) - now)} {mission['name']}"[:24]


def list_line(missions: list[dict[str, Any]], now: float) -> str:
    if not missions:
        return "No missions on the clock."
    bits = [f"{m['name']} {left_words(float(m['at']) - now)}" for m in missions[:5]]
    more = f", and {len(missions) - 5} more" if len(missions) > 5 else ""
    return f"{plural(len(missions), 'mission')}: " + "; ".join(bits) + more + "."


class MissionClock(Skill):
    name = "mission_clock"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.file = JsonFile(paths.data_dir() / "missions.json", [])
        self.missions: list[dict[str, Any]] = []
        self.task: asyncio.Task | None = None
        self._badge_set = False

    async def start(self) -> None:
        loaded = self.file.load()
        self.missions = [m for m in loaded if isinstance(m, dict) and m.get("name") and m.get("at")] \
            if isinstance(loaded, list) else []
        self.ctx.extras["missions"] = self.upcoming
        self.task = self.ctx.task(self._tick_forever())

    async def stop(self) -> None:
        if self.task:
            self.task.cancel()
        if self.ctx.extras.get("missions") == self.upcoming:
            self.ctx.extras.pop("missions", None)

    # -- data -------------------------------------------------------------------
    def _save(self) -> None:
        self.file.save(self.missions)

    def upcoming(self, include_passed: bool = False) -> list[dict[str, Any]]:
        now = time.time()
        out = [m for m in self.missions if include_passed or float(m["at"]) > now]
        return sorted(out, key=lambda m: float(m["at"]))

    def nearest(self) -> dict[str, Any] | None:
        up = self.upcoming()
        return up[0] if up else None

    # -- the minute tick ------------------------------------------------------------
    async def tick(self, now: float | None = None) -> None:
        now = time.time() if now is None else now
        changed = False
        for m in self.missions:
            if float(m["at"]) <= now and not m.get("announced"):
                m["announced"] = True
                changed = True
                await self.ctx.notice(f"Mission time: {m['name']} is due now.", priority="high", kind="reminder")
        keep = [m for m in self.missions if float(m["at"]) > now - KEEP_PASSED]
        if len(keep) != len(self.missions):
            self.missions, changed = keep, True
        if changed:
            self._save()
        self.update_badge(now)

    def update_badge(self, now: float | None = None) -> None:
        if not self.ctx.settings.get("hud", "mission_badge"):
            return
        now = time.time() if now is None else now
        up = [m for m in self.missions if float(m["at"]) > now]
        text = badge_text(min(up, key=lambda m: float(m["at"])) if up else None, now)
        if text:
            self.ctx.show("badge", text)
            self._badge_set = True
        elif self._badge_set:
            self.ctx.show("badge", "")
            self._badge_set = False

    async def _tick_forever(self) -> None:
        while True:
            try:
                await self.tick()
            except Exception:  # noqa: BLE001, S110 - the clock keeps going
                pass
            await asyncio.sleep(60 - (time.time() % 60) + 0.5)

    # -- tools ---------------------------------------------------------------------
    @tool("mission_add", "Put a deadline on the mission clock (a big countdown on the notch and HUD). "
                         "name: what it is. when: e.g. 'Dec 20 6pm', 'in 3 days', 'next friday', '2027-01-05'.",
          {"name": {"type": "string", "description": "Short name of the mission, e.g. GSoC proposal."},
           "when": {"type": "string", "description": "The deadline, e.g. Dec 20 6pm or in 3 days."}},
          ["name", "when"])
    async def mission_add(self, name: str, when: str) -> str:
        name = " ".join(name.split())[:60]
        if not name:
            return "What should I call the mission?"
        at = parse_deadline(when)
        if at is None:
            return f"I couldn't understand {when}. Try Dec 20 6pm, in 3 days, or next Friday."
        left = at.timestamp() - time.time()
        if left <= 0:
            return "That time has already passed."
        old = find_mission(self.missions, name)
        if old and old["name"].lower() == name.lower():
            self.missions.remove(old)
        entry = {"name": name, "at": at.timestamp(), "added": time.time()}
        self.missions.append(entry)
        self._save()
        self.update_badge()

        async def revert() -> None:
            if entry in self.missions:
                self.missions.remove(entry)
                self._save()
                self.update_badge()

        self.ctx.undo.push(f"adding mission {name}", revert)
        return f"Mission {name} is on the clock for {when_words(at)}, {duration_words(left)} from now."

    @tool("mission_list", "List the missions on the clock with how long is left on each.")
    async def mission_list(self) -> str:
        up = self.upcoming()
        now = time.time()
        if up:
            self.ctx.show("missions", "\n".join(
                f"{countdown(float(m['at']) - now)}  {m['name']}  ({when_words(datetime.fromtimestamp(float(m['at'])))})"
                for m in up[:8]))
        return list_line(up, now)

    @tool("mission_remove", "Take a mission off the clock by its name.",
          {"name": {"type": "string", "description": "The mission's name, or part of it."}}, ["name"])
    async def mission_remove(self, name: str) -> str:
        m = find_mission(self.missions, name)
        if m is None:
            names = ", ".join(x["name"] for x in self.upcoming()[:4])
            return f"I didn't find a mission called {name}." + (f" On the clock: {names}." if names else "")
        self.missions.remove(m)
        self._save()
        self.update_badge()

        async def revert() -> None:
            if m not in self.missions:
                self.missions.append(m)
                self._save()
                self.update_badge()

        self.ctx.undo.push(f"removing mission {m['name']}", revert)
        return f"Removed {m['name']} from the mission clock."

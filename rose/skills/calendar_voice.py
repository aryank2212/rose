"""Google Calendar by voice: "what's on tomorrow?", "add gym on Friday at
6pm for an hour", "move my 3pm to 5", "cancel the dentist".

Reading is free. Every change (add, move, cancel) is shown to you first and
waits for your Allow, because it can invite or notify other people.
Sign in once with ``rose google-login``.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Any

from ..core.google import Google, GoogleNotSetUp
from ..core.skills import Skill
from ..core.tools import tool
from .messages import parse_when

API = "https://www.googleapis.com/calendar/v3/calendars"
DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def split_day(text: str, today: date | None = None) -> tuple[date, str]:
    """Pull a day out of spoken words and return (day, the rest).

    'friday at 6pm' -> (next Friday, 'at 6pm'); 'tomorrow 9am' -> (tomorrow,
    '9am'); 'on the 20th 4pm' -> (the 20th, '4pm'); no day word -> today."""
    today = today or date.today()
    t = " " + text.strip().lower() + " "
    if " day after tomorrow " in t:
        return today + timedelta(days=2), t.replace(" day after tomorrow ", " ").strip()
    if " tomorrow " in t:
        return today + timedelta(days=1), t.replace(" tomorrow ", " ").strip()
    if " today " in t or " tonight " in t:
        return today, t.replace(" today ", " ").replace(" tonight ", " ").strip()
    for i, name in enumerate(DAYS):
        m = re.search(rf"\s(?:on\s+|next\s+|this\s+)?{name}\s", t)
        if m:
            ahead = (i - today.weekday()) % 7 or 7
            return today + timedelta(days=ahead), (t[: m.start()] + " " + t[m.end():]).strip()
    m = re.search(r"\s(?:on\s+)?(?:the\s+)?(\d{1,2})(?:st|nd|rd|th)\s", t)
    if m:
        n = int(m.group(1))
        d = today.replace(day=1)
        for _ in range(13):
            try:
                cand = d.replace(day=n)
                if cand >= today:
                    return cand, (t[: m.start()] + " " + t[m.end():]).strip()
            except ValueError:
                pass
            d = (d + timedelta(days=32)).replace(day=1)
    return today, t.strip()


def parse_start(text: str, today: date | None = None) -> datetime | None:
    day, rest = split_day(text, today)
    rest = rest.removeprefix("at ").strip()
    if not rest:
        return None
    t = parse_when(rest, datetime.combine(day, datetime.min.time()))
    if t is None:
        return None
    return datetime.combine(day, t.time())


def minutes_from(words: str) -> int:
    t = words.lower()
    m = re.search(r"(\d+(?:\.\d+)?)\s*(hour|hr|h\b|min)", t)
    if m:
        n = float(m.group(1))
        return int(n * 60 if m.group(2).startswith("h") else n)
    if "half an hour" in t or "half hour" in t:
        return 30
    if "an hour" in t or "one hour" in t:
        return 60
    return 60


def clock(dt: datetime) -> str:
    """'6 PM', '9:30 AM'. Works on Windows too (no %-I there)."""
    h = dt.hour % 12 or 12
    m = f":{dt.minute:02d}" if dt.minute else ""
    return f"{h}{m} {'AM' if dt.hour < 12 else 'PM'}"


def _event_start(ev: dict) -> datetime | None:
    s = ev.get("start", {})
    raw = s.get("dateTime") or s.get("date")
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone().replace(tzinfo=None)
    except ValueError:
        return None


class CalendarVoice(Skill):
    name = "calendar"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.google = Google(ctx.settings)

    @property
    def cal(self) -> str:
        return f"{API}/{self.ctx.settings.get('google', 'calendar_id') or 'primary'}/events"

    async def events_on(self, day: date) -> list[dict]:
        start = datetime.combine(day, datetime.min.time()).astimezone()
        end = start + timedelta(days=1)
        data = await self.google.request("GET", self.cal, params={
            "timeMin": start.isoformat(), "timeMax": end.isoformat(), "singleEvents": "true",
            "orderBy": "startTime", "maxResults": 50})
        return data.get("items", [])

    async def find(self, words: str, day: date | None = None) -> list[dict]:
        """Events that match a title or a time like '3pm', in the next 14 days."""
        days = [day] if day else [date.today() + timedelta(days=i) for i in range(14)]
        want = words.lower().strip()
        at = parse_when(want) if re.search(r"\d", want) else None
        hits = []
        for d in days:
            for ev in await self.events_on(d):
                title = ev.get("summary", "").lower()
                st = _event_start(ev)
                if (want and want in title) or (at and st and (st.hour, st.minute) == (at.hour, at.minute)):
                    hits.append(ev)
            if hits:
                break
        return hits

    @tool("calendar_day", "What's on the owner's Google Calendar on a day (today, tomorrow, Friday).",
          {"day": {"type": "string"}})
    async def calendar_day(self, day: str = "today") -> str:
        try:
            d, _ = split_day(day)
            items = await self.events_on(d)
        except GoogleNotSetUp as e:
            return str(e)
        label = "today" if d == date.today() else d.strftime("%A")
        if not items:
            return f"Nothing on your calendar {label}."
        parts = []
        for ev in items[:8]:
            st = _event_start(ev)
            when = "all day" if "date" in ev.get("start", {}) else (clock(st) if st else "")
            parts.append(f"{ev.get('summary', 'busy')} {when}".strip())
        return f"{label.capitalize()}: " + "; ".join(parts) + "."

    @tool("calendar_add", "Add an event to the owner's calendar. when: spoken day and time, like 'friday 6pm'. "
          "length: like '1 hour' or '30 minutes'.",
          {"title": {"type": "string"}, "when": {"type": "string"}, "length": {"type": "string"}},
          ["title", "when"], action_kind="calendar_change",
          summarize=lambda a: f"Add '{a.get('title')}' to your calendar ({a.get('when')})")
    async def calendar_add(self, title: str, when: str, length: str = "1 hour") -> str:
        start = parse_start(when)
        if start is None:
            return "I didn't catch the time. Say it like Friday at 6 pm."
        end = start + timedelta(minutes=minutes_from(length))
        body: dict[str, Any] = {"summary": title,
                                "start": {"dateTime": start.astimezone().isoformat()},
                                "end": {"dateTime": end.astimezone().isoformat()}}
        try:
            ev = await self.google.request("POST", self.cal, json=body, params={"sendUpdates": "none"})
        except GoogleNotSetUp as e:
            return str(e)
        url = f"{self.cal}/{ev.get('id')}"
        self.ctx.undo.push(f"adding {title}", lambda: self.google.request("DELETE", url),
                           kind="calendar_change")
        return f"Added {title} on {start:%A} at {clock(start)}."

    @tool("calendar_move", "Move an event to a new time. which: its title or its time; to: new day and time.",
          {"which": {"type": "string"}, "to": {"type": "string"}}, ["which", "to"],
          action_kind="calendar_change",
          summarize=lambda a: f"Move '{a.get('which')}' to {a.get('to')}")
    async def calendar_move(self, which: str, to: str) -> str:
        try:
            hits = await self.find(which)
        except GoogleNotSetUp as e:
            return str(e)
        if not hits:
            return f"I couldn't find {which} in the next two weeks."
        if len(hits) > 1:
            names = ", ".join(h.get("summary", "an event") for h in hits[:4])
            return f"More than one event fits: {names}. Which one?"
        ev = hits[0]
        old = _event_start(ev)
        new = parse_start(to if re.search(r"[a-z]{3}", to.lower()) else
                         f"{old:%A} {to}" if old else to)
        if new is None or old is None:
            return "I didn't catch the new time."
        if "dateTime" not in ev.get("start", {}):
            return "That's an all-day event. Move it in your calendar app."
        old_end = datetime.fromisoformat(ev["end"]["dateTime"].replace("Z", "+00:00")).astimezone().replace(tzinfo=None)
        length = old_end - old
        url = f"{self.cal}/{ev['id']}"
        patch = {"start": {"dateTime": new.astimezone().isoformat()},
                 "end": {"dateTime": (new + length).astimezone().isoformat()}}
        back = {"start": ev["start"], "end": ev["end"]}
        has_guests = bool(ev.get("attendees"))
        await self.google.request("PATCH", url, json=patch, params={"sendUpdates": "all" if has_guests else "none"})
        self.ctx.undo.push(f"moving {ev.get('summary')}",
                           lambda: self.google.request("PATCH", url, json=back,
                                                       params={"sendUpdates": "all" if has_guests else "none"}),
                           kind="calendar_change")
        tail = " Your guests were told." if has_guests else ""
        return f"Moved {ev.get('summary', 'it')} to {new:%A} at {clock(new)}.{tail}"

    @tool("calendar_cancel", "Delete an event from the owner's calendar. which: its title or time.",
          {"which": {"type": "string"}}, ["which"], action_kind="calendar_change",
          summarize=lambda a: f"Delete '{a.get('which')}' from your calendar")
    async def calendar_cancel(self, which: str) -> str:
        try:
            hits = await self.find(which)
        except GoogleNotSetUp as e:
            return str(e)
        if len(hits) != 1:
            return f"I couldn't pick one event for {which}." if hits else f"I couldn't find {which}."
        ev = hits[0]
        if ev.get("attendees") and not ev.get("organizer", {}).get("self"):
            return "Someone else organised that one. Decline it in your calendar app instead."
        url = f"{self.cal}/{ev['id']}"
        await self.google.request("DELETE", url, params={"sendUpdates": "all" if ev.get("attendees") else "none"})
        copy = {k: ev[k] for k in ("summary", "start", "end", "description", "location") if k in ev}
        self.ctx.undo.push(f"deleting {ev.get('summary')}",
                           lambda: self.google.request("POST", self.cal, json=copy, params={"sendUpdates": "none"}),
                           kind="calendar_change")
        return f"Deleted {ev.get('summary', 'it')}."

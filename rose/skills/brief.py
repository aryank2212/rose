"""Morning and night in a minute. At the times in your settings (and
whenever you ask), Rose gives a spoken summary of under a minute: weather,
messages waiting, reminders, anton's health and anything set to send later."""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta

import httpx

from ..core.settings import hhmm
from ..core.skills import Skill
from ..core.tools import tool

WEATHER_CODES = {
    0: "clear", 1: "mostly clear", 2: "partly cloudy", 3: "cloudy", 45: "foggy", 48: "foggy",
    51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 61: "light rain", 63: "rain", 65: "heavy rain",
    71: "light snow", 73: "snow", 75: "heavy snow", 80: "showers", 81: "showers", 82: "heavy showers",
    95: "thunderstorms", 96: "thunderstorms with hail", 99: "thunderstorms with hail",
}


def next_time(hm: tuple[int, int], now: datetime) -> datetime:
    t = now.replace(hour=hm[0], minute=hm[1], second=0, microsecond=0)
    return t if t > now else t + timedelta(days=1)


class Brief(Skill):
    name = "brief"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.task: asyncio.Task | None = None

    async def start(self) -> None:
        self.task = asyncio.get_running_loop().create_task(self._schedule())

    async def stop(self) -> None:
        if self.task:
            self.task.cancel()

    async def _schedule(self) -> None:
        while True:
            now = datetime.now()
            times = [(w, next_time(hhmm(t), now)) for w in ("morning", "night")
                     if (t := self.ctx.settings.get("brief", w))]
            if not times:
                await asyncio.sleep(300)  # both turned off; look again later
                continue
            which, at = min(times, key=lambda x: x[1])
            if (at - now).total_seconds() > 600:
                await asyncio.sleep(300)  # wake often, so a changed time is picked up
                continue
            await asyncio.sleep(max(1.0, (at - now).total_seconds()))
            try:
                text = await self.build(which)
                await self.ctx.bus.emit("notice", kind="brief", priority="high", text=text)
            except Exception:  # noqa: BLE001
                pass
            await asyncio.sleep(61)

    async def weather(self) -> str:
        lat = self.ctx.settings.get("space", "latitude")
        lon = self.ctx.settings.get("space", "longitude")
        try:
            async with httpx.AsyncClient(timeout=10) as c:
                r = await c.get("https://api.open-meteo.com/v1/forecast", params={
                    "latitude": lat, "longitude": lon, "current": "temperature_2m,weather_code",
                    "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max",
                    "timezone": "auto", "forecast_days": 2})
                d = r.json()
        except (httpx.HTTPError, ValueError):
            return ""
        cur = d.get("current", {})
        daily = d.get("daily", {})
        desc = WEATHER_CODES.get(int(cur.get("weather_code", -1)), "")
        hi = daily.get("temperature_2m_max", [None])[0]
        lo = daily.get("temperature_2m_min", [None])[0]
        rain = daily.get("precipitation_probability_max", [0])[0] or 0
        line = f"It's {round(cur.get('temperature_2m', 0))} degrees and {desc}"
        if hi is not None and lo is not None:
            line += f", between {round(lo)} and {round(hi)} today"
        if rain >= 40:
            line += f", with a {rain} percent chance of rain"
        return line + "."

    @tool("weather_now", "The weather right now and today's high and low.")
    async def weather_now(self) -> str:
        return await self.weather() or "I couldn't get the weather right now."

    async def build(self, which: str) -> str:
        owner = self.ctx.owner
        parts = [f"Good morning, {owner}." if which == "morning" else f"Here's your night wrap, {owner}."]
        if which == "morning":
            w = await self.weather()
            if w:
                parts.append(w)
        hub = self.ctx.messaging
        if hub is not None:
            groups = hub.inbox(mark_read=False)
            if groups:
                people = ", ".join(g["person"] for g in groups[:3])
                more = f" and {len(groups) - 3} more" if len(groups) > 3 else ""
                parts.append(f"Messages waiting from {people}{more}.")
            waiting = hub.store.waiting()
            if waiting:
                parts.append(f"{len(waiting)} message{'s' if len(waiting) != 1 else ''} set to send later.")
        tools = self.ctx.tools
        if tools.get("list_reminders"):
            r = await tools.call("list_reminders", {})
            if r != "No reminders.":
                parts.append(f"Reminders: {r}.")
        if tools.get("homelab_status") and self.ctx.settings.get("homelab", "host"):
            status = await tools.call("homelab_status", {})
            parts.append(status if "Down:" in status else f"{self.ctx.settings.get('homelab', 'host')} is healthy.")
        if which == "night" and tools.get("screen_time"):
            parts.append(await tools.call("screen_time", {}))
        if which == "morning":
            for hook in list(self.ctx.extras.get("brief_hooks", {}).values()):
                try:
                    line = await asyncio.wait_for(hook(), 10)
                except Exception:  # noqa: BLE001
                    line = ""
                if line:
                    parts.append(line)
        if which == "morning" and tools.get("space_fact"):
            parts.append("Space fact: " + await tools.call("space_fact", {}))
        if which == "morning" and tools.get("habits_today"):
            h = await tools.call("habits_today", {})
            if h and not h.startswith("You don't"):
                parts.append(h)
        return " ".join(parts)

    @tool("daily_brief", "The morning brief (or the night wrap after 6pm): weather, messages, reminders, homelab.")
    async def daily_brief(self) -> str:
        return await self.build("morning" if datetime.now().hour < 18 else "night")


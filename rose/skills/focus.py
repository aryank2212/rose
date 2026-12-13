"""Focus guard: "focus for 50 minutes". While it's on, notifications wait,
and if a blocked app or site comes to the front Rose nudges you once and
puts the previous window back.

Focus streaks: every finished session is logged, and a day with at least
25 focused minutes keeps your streak going. The streak shows on the notch.
"""

from __future__ import annotations

import asyncio
import time
from datetime import date, timedelta

from ..core.paths import data_dir
from ..core.textio import JsonFile

from ..core.skills import Skill
from ..core.tools import tool


class Focus(Skill):
    name = "focus"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.until = 0.0
        self.task: asyncio.Task | None = None
        self.nudges = 0
        self.started = 0.0
        self.log = JsonFile(data_dir() / "focus_log.json", {})

    async def start(self) -> None:
        streak = self.streak()
        if streak:
            self.ctx.show("streak", str(streak))

    def _record(self) -> None:
        if not self.started:
            return
        minutes = int((min(time.time(), self.until or time.time()) - self.started) // 60)
        self.started = 0.0
        if minutes < 1:
            return
        data = self.log.load()
        key = date.today().isoformat()
        data[key] = int(data.get(key, 0)) + minutes
        self.log.save(data)
        self.ctx.show("streak", str(self.streak()))

    def streak(self, today: date | None = None, need: int = 25) -> int:
        data = self.log.load()
        day = today or date.today()
        if int(data.get(day.isoformat(), 0)) < need:
            day -= timedelta(days=1)  # today isn't over yet
        n = 0
        while int(data.get(day.isoformat(), 0)) >= need:
            n += 1
            day -= timedelta(days=1)
        return n

    @property
    def on(self) -> bool:
        return time.time() < self.until

    @tool("start_focus", "Start a focus session for some minutes (default 50).", {"minutes": {"type": "integer"}})
    async def start_focus(self, minutes: int = 50) -> str:
        minutes = max(5, min(int(minutes or 50), 240))
        self.until = time.time() + minutes * 60
        self.nudges = 0
        self.started = time.time()
        self.ctx.extras["focus_until"] = self.until
        if self.task is None or self.task.done():
            self.task = asyncio.get_running_loop().create_task(self._guard())
        self.ctx.show("mode", f"Focus {minutes} min")
        return f"Focus on for {minutes} minutes. Messages will wait unless they're from important people."

    @tool("end_focus", "End the focus session now.")
    async def end_focus(self) -> str:
        if not self.on:
            return "Focus wasn't on."
        self.until = time.time()
        self._record()
        self.until = 0
        self.ctx.extras.pop("focus_until", None)
        return f"Focus off. I nudged you {self.nudges} times."

    async def _guard(self) -> None:
        blocked = [str(b).lower() for b in self.ctx.settings.get("focus", "blocked")]
        previous = None
        while self.on:
            try:
                w = await self.ctx.desktop.active_window() if self.ctx.desktop else None
                if w is not None:
                    hay = f"{w.app} {w.title}".lower()
                    hit = next((b for b in blocked if b and b in hay), None)
                    if hit:
                        self.nudges += 1
                        await self.ctx.bus.emit("notice", kind="focus", priority="high",
                                                text=f"That's {hit}. You're in focus for "
                                                     f"{int((self.until - time.time()) // 60)} more minutes.")
                        if previous is not None:
                            await self.ctx.desktop.focus(previous.title or previous.app)
                        await asyncio.sleep(20)
                    else:
                        previous = w
            except Exception:  # noqa: BLE001
                pass
            await asyncio.sleep(3)
        self.ctx.extras.pop("focus_until", None)
        if self.until:  # ended by the clock, not by "end focus"
            self._record()
            await self.ctx.bus.emit("notice", kind="focus", priority="high",
                                    text="Focus time is over. Nice work.")

    @tool("focus_streak", "The owner's focus streak and focused minutes today and this week.")
    async def focus_streak(self) -> str:
        data = self.log.load()
        today = int(data.get(date.today().isoformat(), 0))
        week = sum(int(data.get((date.today() - timedelta(days=i)).isoformat(), 0)) for i in range(7))
        streak = self.streak()
        days = f"{streak} day streak" if streak else "no streak yet"
        return f"{days}. {today} focused minutes today, {week // 60} hours {week % 60} minutes this week."

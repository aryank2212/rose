"""Focus guard: "focus for 50 minutes". While it's on, notifications wait,
and if a blocked app or site comes to the front Rose nudges you once and
puts the previous window back."""

from __future__ import annotations

import asyncio
import time

from ..core.skills import Skill
from ..core.tools import tool


class Focus(Skill):
    name = "focus"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.until = 0.0
        self.task: asyncio.Task | None = None
        self.nudges = 0

    @property
    def on(self) -> bool:
        return time.time() < self.until

    @tool("start_focus", "Start a focus session for some minutes (default 50).", {"minutes": {"type": "integer"}})
    async def start_focus(self, minutes: int = 50) -> str:
        minutes = max(5, min(int(minutes or 50), 240))
        self.until = time.time() + minutes * 60
        self.nudges = 0
        self.ctx.extras["focus_until"] = self.until
        if self.task is None or self.task.done():
            self.task = asyncio.get_running_loop().create_task(self._guard())
        self.ctx.show("mode", f"Focus {minutes} min")
        return f"Focus on for {minutes} minutes. Messages will wait unless they're from important people."

    @tool("end_focus", "End the focus session now.")
    async def end_focus(self) -> str:
        if not self.on:
            return "Focus wasn't on."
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
            await self.ctx.bus.emit("notice", kind="focus", priority="high",
                                    text="Focus time is over. Nice work.")

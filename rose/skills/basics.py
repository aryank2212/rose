"""Reminders and timers. They survive a restart."""

from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime

from ..core import paths
from ..core.skills import Skill
from ..core.tools import tool
from .messages import parse_when


class Basics(Skill):
    name = "basics"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.file = paths.data_dir() / "reminders.json"
        self.items: list[dict] = []
        self.task: asyncio.Task | None = None

    def _save(self) -> None:
        self.file.write_text(json.dumps(self.items), encoding="utf-8")

    async def start(self) -> None:
        try:
            self.items = json.loads(self.file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.items = []
        self.task = asyncio.get_running_loop().create_task(self._run())

    async def stop(self) -> None:
        if self.task:
            self.task.cancel()

    async def _run(self) -> None:
        while True:
            now = time.time()
            due = [r for r in self.items if r["at"] <= now]
            if due:
                self.items = [r for r in self.items if r["at"] > now]
                self._save()
                for r in due:
                    await self.ctx.bus.emit("notice", kind="reminder", priority="high",
                                            text=f"Reminder: {r['text']}")
            await asyncio.sleep(5)

    @tool("remind_me", "Set a reminder, e.g. at 6pm or in 10 minutes.",
          {"what": {"type": "string"}, "when": {"type": "string"}}, ["what", "when"])
    async def remind_me(self, what: str, when: str) -> str:
        at = parse_when(when)
        if at is None:
            return f"I couldn't understand {when}. Try 6pm or in 10 minutes."
        self.items.append({"text": what, "at": at.timestamp()})
        self._save()
        return f"I'll remind you at {at.strftime('%I:%M %p').lstrip('0')}."

    @tool("list_reminders", "List upcoming reminders.")
    async def list_reminders(self) -> str:
        if not self.items:
            return "No reminders."
        return "; ".join(f"{r['text']} at {datetime.fromtimestamp(r['at']).strftime('%I:%M %p').lstrip('0')}"
                         for r in sorted(self.items, key=lambda r: r["at"]))

    @tool("cancel_reminder", "Cancel a reminder by what it's about.", {"what": {"type": "string"}}, ["what"])
    async def cancel_reminder(self, what: str) -> str:
        keep = [r for r in self.items if what.lower() not in r["text"].lower()]
        gone = len(self.items) - len(keep)
        self.items = keep
        self._save()
        return f"Cancelled {gone} reminder{'s' if gone != 1 else ''}." if gone else "I didn't find that reminder."

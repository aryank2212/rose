"""Rewind your day: every 30 seconds Rose notes which app and window title
was in front (text only, never pictures), kept on this computer for 30 days.
Ask "what was I doing at 3?" or "how long was I on YouTube today?"."""

from __future__ import annotations

import asyncio
import sqlite3
import time
from datetime import datetime, timedelta

from ..core import paths
from ..core.skills import Skill
from ..core.tools import tool
from .messages import parse_when


class Rewind(Skill):
    name = "rewind"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.db = sqlite3.connect(paths.data_dir() / "rewind.sqlite3", check_same_thread=False)
        self.db.execute("CREATE TABLE IF NOT EXISTS seen(at REAL, app TEXT, title TEXT)")
        self.db.execute("CREATE INDEX IF NOT EXISTS seen_at ON seen(at)")
        self.task: asyncio.Task | None = None

    async def start(self) -> None:
        if self.ctx.settings.get("rewind", "enabled") and self.ctx.desktop is not None:
            self.task = asyncio.get_running_loop().create_task(self._sample())

    async def stop(self) -> None:
        if self.task:
            self.task.cancel()

    async def _sample(self) -> None:
        every = max(5, int(self.ctx.settings.get("rewind", "sample_seconds")))
        last = None
        while True:
            try:
                w = await self.ctx.desktop.active_window()
                if w is not None:
                    now = (w.app, w.title[:200])
                    # Store a row on change, and a heartbeat every 5 minutes.
                    if now != last or int(time.time()) % 300 < every:
                        self.db.execute("INSERT INTO seen VALUES (?,?,?)", (time.time(), *now))
                        self.db.commit()
                        last = now
                keep = int(self.ctx.settings.get("rewind", "keep_days"))
                self.db.execute("DELETE FROM seen WHERE at < ?", (time.time() - keep * 86400,))
            except Exception:  # noqa: BLE001
                pass
            await asyncio.sleep(every)

    def rows(self, start: float, end: float) -> list[tuple[float, str, str]]:
        return self.db.execute("SELECT at, app, title FROM seen WHERE at BETWEEN ? AND ? ORDER BY at",
                               (start, end)).fetchall()

    def time_per_app(self, start: float, end: float) -> dict[str, float]:
        rows = self.rows(start, end)
        totals: dict[str, float] = {}
        for (at, app, _), nxt in zip(rows, rows[1:] + [(min(end, time.time()), "", "")]):
            gap = min(nxt[0] - at, 600)  # an idle gap counts at most 10 minutes
            totals[app or "unknown"] = totals.get(app or "unknown", 0) + max(0, gap)
        return dict(sorted(totals.items(), key=lambda kv: -kv[1]))

    @tool("what_was_i_doing", "What the owner was doing on the computer around a time today, e.g. 3pm.",
          {"when": {"type": "string"}}, ["when"])
    async def what_was_i_doing(self, when: str) -> str:
        at = parse_when(when)
        if at is None:
            return f"I couldn't understand {when}."
        if at > datetime.now():
            at -= timedelta(days=1)
        rows = self.rows(at.timestamp() - 900, at.timestamp() + 900)
        if not rows:
            return f"I have nothing around {at.strftime('%I:%M %p').lstrip('0')}."
        seen = []
        for _, app, title in rows:
            item = f"{app}: {title}"
            if item not in seen:
                seen.append(item)
        return f"Around {at.strftime('%I:%M %p').lstrip('0')}: " + "; ".join(seen[:6])

    @tool("screen_time", "How long the owner spent in each app today, or on one app if named.",
          {"app": {"type": "string"}})
    async def screen_time(self, app: str = "") -> str:
        midnight = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        totals = self.time_per_app(midnight, time.time())
        if app:
            rows = self.rows(midnight, time.time())
            mins = 0.0
            for (at, a, t), nxt in zip(rows, rows[1:] + [(time.time(), "", "")]):
                if app.lower() in f"{a} {t}".lower():
                    mins += min(nxt[0] - at, 600) / 60
            return f"About {int(mins)} minutes on {app} today."
        if not totals:
            return "I haven't seen anything today yet."
        return "Today: " + ", ".join(f"{a} {int(s // 60)} min" for a, s in list(totals.items())[:6])

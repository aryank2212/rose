"""Daily log you can talk to. Each evening Rose writes a short journal of
the day from what she saw (apps and windows, focus sessions, study time,
habits, things you told her), and you can ask "what was I stuck on
Tuesday?" or add a line: "note for today: the GOWA bridge finally works".

Kept as plain Markdown files in Rose's data folder, one per day.
"""

from __future__ import annotations

import asyncio
import re
import time
from datetime import date, datetime, timedelta

from ..core.paths import data_dir
from ..core.skills import Skill
from ..core.tools import tool

DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def day_from_words(text: str, today: date | None = None) -> date:
    today = today or date.today()
    t = text.lower()
    if "yesterday" in t:
        return today - timedelta(days=1)
    for i, name in enumerate(DAYS):
        if name in t:
            back = (today.weekday() - i) % 7 or (7 if "last" in t else 0)
            return today - timedelta(days=back)
    m = re.search(r"(\d+)\s+days?\s+ago", t)
    if m:
        return today - timedelta(days=int(m.group(1)))
    m = re.search(r"(\d{4}-\d{2}-\d{2})", t)
    if m:
        return date.fromisoformat(m.group(1))
    return today


class DailyLog(Skill):
    name = "daily_log"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.folder = data_dir() / "journal"
        self.task: asyncio.Task | None = None

    def path(self, d: date):  # noqa: ANN201
        return self.folder / f"{d.isoformat()}.md"

    async def start(self) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        self.task = self.ctx.task(self._nightly())

    async def stop(self) -> None:
        if self.task:
            self.task.cancel()

    async def _nightly(self) -> None:
        while True:
            now = datetime.now()
            at = now.replace(hour=23, minute=30, second=0, microsecond=0)
            if at <= now:
                at += timedelta(days=1)
            await asyncio.sleep((at - now).total_seconds())
            try:
                await self.write_day(date.today())
            except Exception:  # noqa: BLE001
                pass

    def facts_for(self, d: date) -> list[str]:
        start = datetime.combine(d, datetime.min.time()).timestamp()
        end = start + 86400
        facts = []
        manager = self.ctx.extras.get("skill_manager")
        rw = manager.skills.get("rewind") if manager else None
        if rw is not None:
            per = sorted(rw.time_per_app(start, end).items(), key=lambda kv: -kv[1])[:6]
            if per:
                facts.append("Time by app: " + ", ".join(f"{a} {int(s // 60)} min" for a, s in per))
            titles = [t for _, _, t in rw.rows(start, end)]
            seen, uniq = set(), []
            for t in titles:
                if t and t not in seen:
                    seen.add(t)
                    uniq.append(t)
            if uniq:
                facts.append("Windows: " + " | ".join(uniq[:40]))
        for e in self.ctx.activity.since(start):
            if e.get("at", 0) < end:
                facts.append(f"Did: {e.get('summary', '')}")
        return facts

    async def write_day(self, d: date) -> str:
        facts = self.facts_for(d)
        p = self.path(d)
        notes = p.read_text(encoding="utf-8") if p.exists() else ""
        mine = "\n".join(ln for ln in notes.splitlines() if ln.startswith("- note:"))
        summary = ""
        if self.ctx.brain is not None and facts:
            summary = (await self.ctx.brain.complete(
                "Write a short first-person journal entry (5 to 8 bullet points) of this person's day from these "
                "facts. Say what they worked on, where they seemed stuck (long time on one error or page), and what "
                "they finished. Don't invent anything.\n\n" + "\n".join(facts[:80]) + "\n" + mine)).strip()
        text = f"# {d:%A %d %B %Y}\n\n{summary or chr(10).join('- ' + f for f in facts[:20])}\n\n{mine}\n"
        p.write_text(text, encoding="utf-8")
        return text

    @tool("log_note", "Add a line to today's journal.", {"note": {"type": "string"}}, ["note"])
    async def log_note(self, note: str) -> str:
        p = self.path(date.today())
        with p.open("a", encoding="utf-8") as f:
            f.write(f"- note: {time.strftime('%H:%M')} {note.strip()}\n")
        return "Added to today's log."

    @tool("ask_my_log", "Answer a question about what the owner did on a day, from the daily log.",
          {"question": {"type": "string"}}, ["question"])
    async def ask_my_log(self, question: str) -> str:
        d = day_from_words(question)
        p = self.path(d)
        text = p.read_text(encoding="utf-8") if p.exists() else ""
        if not text and d == date.today():
            text = await self.write_day(d)
        if not text:
            return f"I don't have a log for {d:%A %d %B}."
        if self.ctx.brain is None:
            self.ctx.show("journal", text)
            return f"Your log for {d:%A} is on your screen."
        return (await self.ctx.brain.complete(
            f"Using only this journal, answer in one or two spoken English sentences: {question}\n\n{text}")).strip()

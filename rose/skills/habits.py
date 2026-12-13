"""Habit tracker by voice: "add a habit: run 3 km", "I ran today",
"how am I doing with my habits?". Rose keeps a simple weekly chart and
mentions what's left in the morning brief.
"""

from __future__ import annotations

from datetime import date, timedelta
from difflib import get_close_matches

from ..core.paths import data_dir
from ..core.skills import Skill
from ..core.textio import JsonFile
from ..core.tools import tool


class Habits(Skill):
    name = "habits"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.file = JsonFile(data_dir() / "habits.json", {"habits": [], "done": {}})

    def _match(self, data: dict, name: str) -> str | None:
        names = data["habits"]
        low = {n.lower(): n for n in names}
        n = name.strip().lower()
        if n in low:
            return low[n]
        hit = next((orig for key, orig in low.items() if n in key or key in n), None)
        if hit:
            return hit
        close = get_close_matches(n, list(low), n=1, cutoff=0.6)
        return low[close[0]] if close else None

    @tool("add_habit", "Start tracking a habit.", {"habit": {"type": "string"}}, ["habit"])
    async def add_habit(self, habit: str) -> str:
        data = self.file.load()
        if self._match(data, habit) == habit.strip():
            return f"You already track {habit}."
        data["habits"].append(habit.strip())
        self.file.save(data)
        return f"Tracking {habit.strip()} from today."

    @tool("remove_habit", "Stop tracking a habit.", {"habit": {"type": "string"}}, ["habit"])
    async def remove_habit(self, habit: str) -> str:
        data = self.file.load()
        h = self._match(data, habit)
        if not h:
            return "I don't track that one."
        data["habits"].remove(h)
        self.file.save(data)
        return f"Stopped tracking {h}. Its history is kept."

    @tool("habit_done", "Mark a habit as done today (or yesterday).",
          {"habit": {"type": "string"}, "yesterday": {"type": "boolean"}}, ["habit"])
    async def habit_done(self, habit: str, yesterday: bool = False) -> str:
        data = self.file.load()
        h = self._match(data, habit)
        if not h:
            names = ", ".join(data["habits"]) or "none yet"
            return f"I don't track that. Your habits are: {names}."
        day = (date.today() - timedelta(days=1 if yesterday else 0)).isoformat()
        done = data["done"].setdefault(day, [])
        if h not in done:
            done.append(h)
        self.file.save(data)
        n = self.streak(data, h)
        return f"Nice, {h} done." + (f" That's {n} days in a row." if n > 1 else "")

    def streak(self, data: dict, habit: str) -> int:
        d, n = date.today(), 0
        if habit not in data["done"].get(d.isoformat(), []):
            d -= timedelta(days=1)
        while habit in data["done"].get(d.isoformat(), []):
            n += 1
            d -= timedelta(days=1)
        return n

    def chart(self, data: dict) -> str:
        days = [date.today() - timedelta(days=i) for i in range(6, -1, -1)]
        head = "            " + " ".join(d.strftime("%a")[0] for d in days)
        rows = [head]
        for h in data["habits"]:
            marks = " ".join("■" if h in data["done"].get(d.isoformat(), []) else "·" for d in days)
            rows.append(f"{h[:11]:<11} {marks}")
        return "\n".join(rows)

    @tool("habits_today", "Which habits are done and left today.")
    async def habits_today(self) -> str:
        data = self.file.load()
        if not data["habits"]:
            return "You don't track any habits yet."
        today = data["done"].get(date.today().isoformat(), [])
        left = [h for h in data["habits"] if h not in today]
        return "All habits done today." if not left else f"Habits left today: {', '.join(left)}."

    @tool("habits_week", "How the owner did on their habits this week, with a chart on screen.")
    async def habits_week(self) -> str:
        data = self.file.load()
        if not data["habits"]:
            return "You don't track any habits yet."
        self.ctx.show("habits", self.chart(data))
        week = [(date.today() - timedelta(days=i)).isoformat() for i in range(7)]
        parts = []
        for h in data["habits"]:
            n = sum(1 for d in week if h in data["done"].get(d, []))
            parts.append(f"{h} {n} of 7")
        return "This week: " + ", ".join(parts) + ". The chart is on your screen."

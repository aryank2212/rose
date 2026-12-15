"""Study mode for your ML roadmap: keeps the roadmap, times study sessions
against your daily target, quizzes you out loud, and tells you what's next.

The roadmap is a plain text file (study_roadmap.md in Rose's data folder):
one topic per line, "- [x]" for done and "- [ ]" for not yet. Edit it any
time.
"""

from __future__ import annotations

import re
import time
from datetime import date

from ..core.paths import data_dir
from ..core.skills import Skill
from ..core.textio import JsonFile
from ..core.tools import tool

STARTER = """# ML roadmap
- [ ] Linear algebra: vectors, matrices, eigenvalues
- [ ] Probability and statistics
- [ ] Calculus for gradients
- [ ] Python, NumPy and pandas
- [ ] Linear and logistic regression
- [ ] Decision trees and ensembles
- [ ] Neural networks and backpropagation
- [ ] PyTorch basics
- [ ] CNNs
- [ ] RNNs and sequence models
- [ ] Attention and transformers
- [ ] Training tricks: regularisation, optimisers, schedules
- [ ] Fine-tuning and LoRA
- [ ] Evaluation and experiment tracking
- [ ] A project end to end
"""

LINE = re.compile(r"^\s*-\s*\[( |x|X)\]\s*(.+)$")


def parse_roadmap(text: str) -> list[tuple[bool, str]]:
    return [(m.group(1).lower() == "x", m.group(2).strip()) for m in map(LINE.match, text.splitlines()) if m]


class Study(Skill):
    name = "study"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.path = data_dir() / "study_roadmap.md"
        self.log = JsonFile(data_dir() / "study_log.json", {})
        self.started: float = 0.0
        self.topic = ""
        self.quiz: list[dict] = []

    def roadmap(self) -> list[tuple[bool, str]]:
        if not self.path.exists():
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(STARTER, encoding="utf-8")
        return parse_roadmap(self.path.read_text(encoding="utf-8"))

    def minutes_today(self) -> int:
        return int(self.log.load().get(date.today().isoformat(), 0))

    def _add_minutes(self, minutes: int) -> None:
        data = self.log.load()
        key = date.today().isoformat()
        data[key] = int(data.get(key, 0)) + minutes
        self.log.save(data)

    @tool("study_next", "What the owner should study next on the ML roadmap, and today's study time.")
    async def study_next(self) -> str:
        items = self.roadmap()
        nxt = next((t for done, t in items if not done), None)
        done = sum(1 for d, _ in items if d)
        target = int(self.ctx.settings.get("study", "daily_minutes"))
        today = self.minutes_today()
        if nxt is None:
            return f"You've finished all {len(items)} topics on your roadmap. Add more to the file."
        return (f"Next up: {nxt}. You've done {done} of {len(items)} topics. "
                f"Today you've studied {today} of {target} minutes.")

    @tool("study_start", "Start a study session timer on a topic (default: the next roadmap topic).",
          {"topic": {"type": "string"}})
    async def study_start(self, topic: str = "") -> str:
        if not topic:
            topic = next((t for done, t in self.roadmap() if not done), "your roadmap")
        self.started, self.topic = time.time(), topic
        self.ctx.show("mode", f"Studying: {topic}")
        return f"Study timer started on {topic}. Say stop studying when you're done."

    @tool("study_stop", "Stop the study timer and log the time.")
    async def study_stop(self) -> str:
        if not self.started:
            return "There's no study timer running."
        minutes = max(1, int((time.time() - self.started) // 60))
        self._add_minutes(minutes)
        self.started = 0
        left = int(self.ctx.settings.get("study", "daily_minutes")) - self.minutes_today()
        tail = f" {left} minutes to go today." if left > 0 else " You've hit today's target."
        return f"Logged {minutes} minutes on {self.topic}.{tail}"

    @tool("study_done", "Mark a roadmap topic as finished.", {"topic": {"type": "string"}}, ["topic"])
    async def study_done(self, topic: str) -> str:
        self.roadmap()
        lines = self.path.read_text(encoding="utf-8").splitlines()
        for i, line in enumerate(lines):
            m = LINE.match(line)
            if m and topic.lower() in m.group(2).lower():
                lines[i] = line.replace("[ ]", "[x]", 1)
                self.path.write_text("\n".join(lines) + "\n", encoding="utf-8")
                return f"Marked {m.group(2)} as done."
        return "I couldn't find that topic on your roadmap."

    @tool("study_quiz", "Ask the owner a spoken quiz question on a topic (default: the current or next topic).",
          {"topic": {"type": "string"}})
    async def study_quiz(self, topic: str = "") -> str:
        topic = topic or self.topic or next((t for d, t in self.roadmap() if not d), "machine learning")
        if self.ctx.brain is None:
            return "Quizzes need the AI brain to be set up."
        q = (await self.ctx.brain.complete(
            f"Ask one short spoken quiz question about {topic} for a student learning ML. Only the question.")).strip()
        self.quiz.append({"topic": topic, "q": q})
        self.ctx.extras["ask_text"] = q
        return q

    @tool("study_answer", "Check the owner's answer to the last quiz question.", {"answer": {"type": "string"}},
          ["answer"])
    async def study_answer(self, answer: str) -> str:
        if not self.quiz or self.ctx.brain is None:
            return "There's no quiz question waiting."
        q = self.quiz[-1]
        return (await self.ctx.brain.complete(
            f"Question: {q['q']}\nStudent's answer: {answer}\nSay in two spoken English sentences whether it's right "
            "and the key point they missed, if any.")).strip()

"""Paper reader: give Rose an arXiv link or a PDF and she explains it at
your level: what problem it solves, the key idea, the results and what to
read next. Ask follow-up questions about it ("what's the loss function?").
"""

from __future__ import annotations

from ..core.skills import Skill
from ..core.textio import read_source
from ..core.tools import tool

LEVELS = {
    "simple": "someone who knows basic Python and school maths",
    "student": "an undergraduate learning machine learning",
    "expert": "an ML researcher",
}


class Papers(Skill):
    name = "papers"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.title = ""
        self.text = ""

    @tool("explain_paper", "Read a paper (arXiv link, PDF link or file) and explain it. level: simple, student or "
                           "expert.", {"source": {"type": "string"}, "level": {"type": "string"}}, ["source"])
    async def explain_paper(self, source: str, level: str = "student") -> str:
        if self.ctx.brain is None:
            return "The paper reader needs the AI brain."
        title, text = await read_source(source)
        if len(text) < 500:
            return "I couldn't read enough of that paper. Is it a PDF or an arXiv link?"
        self.title, self.text = title or "the paper", text
        who = LEVELS.get(level.lower(), LEVELS["student"])
        notes = await self.ctx.brain.complete(
            f"Explain this paper to {who}. Markdown with: The problem, The key idea, How it works (3 to 5 bullets), "
            "Results, Limits, What to read next. Use only what's in the paper.\n\n" + text[:120000])
        self.ctx.show("notes", notes)
        spoken = await self.ctx.brain.complete(
            "In three short spoken English sentences, say what this paper does and why it matters:\n\n" + notes)
        return spoken.strip() + " The full notes are on your screen."

    @tool("ask_paper", "Answer a question about the paper Rose last read.", {"question": {"type": "string"}},
          ["question"])
    async def ask_paper(self, question: str) -> str:
        if not self.text or self.ctx.brain is None:
            return "Give me a paper first."
        return (await self.ctx.brain.complete(
            f"Using only this paper, answer in two or three spoken English sentences: {question}\n\n"
            + self.text[:120000])).strip()

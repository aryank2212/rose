"""Read-aloud for anything: a web page, a PDF, a file, or what's on your
clipboard. Rose reads it in her English voice, sentence by sentence, and
stops the moment you say "stop" or talk over her. "Continue reading" picks
up where she stopped. Sentences that aren't English are skipped and
counted, because the laptop voice only speaks English.
"""

from __future__ import annotations

import asyncio

from ..core.english import is_english
from ..core.skills import Skill
from ..core.textio import read_source, sentences
from ..core.tools import tool
from ..desktop import extras


PART_CHARS = 320  # read in parts of a few sentences when Rose's own voice reads


class ReadAloud(Skill):
    name = "read_aloud"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.lines: list[str] = []
        self.pos = 0
        self.title = ""
        self.task: asyncio.Task | None = None
        self.offs: list = []

    async def start(self) -> None:
        self.offs = [self.ctx.bus.on("speech.stopped", self._halt), self.ctx.bus.on("stop", self._halt)]

    async def stop(self) -> None:
        for off in self.offs:
            off()
        await self._halt(None)

    async def _halt(self, _event) -> None:  # noqa: ANN001
        if self.task and not self.task.done() and self.task is not asyncio.current_task():
            self.task.cancel()

    async def _reader(self) -> None:
        skipped = 0
        exact = self.ctx.extras.get("say_exact")  # inside Rose 1.x: her own voice reads it word for word
        while self.pos < len(self.lines):
            line = self.lines[self.pos]
            self.pos += 1
            if not is_english(line):
                skipped += 1
                continue
            if exact is None:
                await self.ctx.say(line)
                continue
            start, part = self.pos - 1, [line]
            while (self.pos < len(self.lines) and sum(map(len, part)) < PART_CHARS
                   and is_english(self.lines[self.pos])):
                part.append(self.lines[self.pos])
                self.pos += 1
            try:
                done = await exact(" ".join(part))
            except asyncio.CancelledError:
                self.pos = start  # stopped mid-part: "continue reading" starts this part again
                raise
            if not done:
                self.pos = start
                return
        if skipped:
            await self.ctx.say(f"Done. I skipped {skipped} lines that weren't in English.")

    @tool("read_aloud", "Read a web page, PDF, file or the clipboard aloud. source: a URL, a file path, or "
                        "'clipboard'.", {"source": {"type": "string"}}, ["source"])
    async def read_aloud(self, source: str) -> str:
        if source.strip().lower() in ("clipboard", "this", "what i copied"):
            text, title = await extras.clipboard_get(), "your clipboard"
        else:
            title, text = await read_source(source)
        self.lines = [s for s in sentences(text) if len(s) > 2]
        if not self.lines:
            return "I couldn't find any text to read there."
        self.pos, self.title = 0, title or "that"
        await self._halt(None)
        self.task = self.ctx.task(self._reader())
        minutes = max(1, sum(len(s.split()) for s in self.lines) // 150)
        return f"Reading {self.title}, about {minutes} minutes. Say stop whenever you like."

    @tool("read_aloud_continue", "Continue reading aloud from where Rose stopped.")
    async def read_aloud_continue(self) -> str:
        if self.pos >= len(self.lines):
            return "There's nothing left to read."
        await self._halt(None)
        self.task = self.ctx.task(self._reader())
        return f"Carrying on with {self.title}."

    @tool("read_aloud_stop", "Stop reading aloud.")
    async def read_aloud_stop(self) -> str:
        await self._halt(None)
        return "Stopped."

"""Dictation anywhere: say "start dictation", talk, and Rose types it into
whatever window has focus. Say "stop dictation" to end. English only, like
everything else Rose hears."""

from __future__ import annotations

import re

from ..core.skills import Skill
from ..core.tools import tool

PUNCTUATION = {
    "comma": ",", "full stop": ".", "period": ".", "question mark": "?", "exclamation mark": "!",
    "colon": ":", "semicolon": ";", "new line": "\n", "new paragraph": "\n\n",
}
_PUNCT_RE = re.compile(r"\s*\b(" + "|".join(sorted(map(re.escape, PUNCTUATION), key=len, reverse=True)) + r")\b",
                       re.IGNORECASE)
STOP = ("stop dictation", "end dictation", "stop typing")


def spoken_to_text(said: str) -> str:
    text = _PUNCT_RE.sub(lambda m: PUNCTUATION[m.group(1).lower()], said.strip())
    text = re.sub(r"[ \t]+([,.?!:;])", r"\1", text)
    text = re.sub(r"[ \t]*\n[ \t]*", "\n", text)
    return text


class Dictation(Skill):
    name = "dictation"

    @property
    def active(self) -> bool:
        return bool(self.ctx.extras.get("dictation"))

    @tool("start_dictation", "Start typing everything the owner says into the focused window.")
    async def start_dictation(self) -> str:
        if self.ctx.desktop is None:
            return "Typing isn't available on this computer."
        self.ctx.extras["dictation"] = self.handle
        self.ctx.show("mode", "Dictation on")
        return "Dictation is on. Say stop dictation when you're done."

    async def handle(self, said: str) -> bool:
        """Called by the voice loop with each English sentence while dictation is on.
        Returns False when dictation ended."""
        low = said.lower()
        cut = min((i for i in (low.find(s) for s in STOP) if i >= 0), default=-1)
        if cut >= 0:
            before = said[:cut].strip(" ,")
            if before:
                await self.ctx.desktop.type_text(spoken_to_text(before))
            self.ctx.extras.pop("dictation", None)
            self.ctx.show("mode", "Dictation off")
            await self.ctx.say("Dictation off.")
            return False
        text = spoken_to_text(said)
        if text and text[-1] not in "\n":
            text += " "
        await self.ctx.desktop.type_text(text)
        return True

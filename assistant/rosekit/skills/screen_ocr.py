"""Screen OCR: copy the text out of anything on screen ("copy the text in
this window", "grab the text from that picture").

Reads the whole screen, the active window, or an area you drag out, then
puts the text on the clipboard. Uses pytesseract when installed (stays on
this laptop), otherwise the brain's vision. The screenshot is deleted
straight after; the text itself is never spoken.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from ..core.skills import Skill
from ..core.tools import tool
from ..desktop.base import DesktopError
from . import _ocr


class ScreenOcr(Skill):
    name = "screen_ocr"

    @tool(
        "screen_ocr",
        "Copy the text from the screen to the clipboard (OCR). Region: 'full' for the whole screen, "
        "'active window' for the window in front, or 'select' to let the owner drag out an area.",
        {"region": {"type": "string", "enum": ["full", "active window", "select"],
                    "description": "Which part of the screen to read."}},
    )
    async def screen_ocr(self, region: str = "full") -> str:
        if self.ctx.desktop is None:
            return "I can't see the screen right now."
        try:
            with tempfile.TemporaryDirectory(prefix="rose-ocr-") as tmp:
                shot, note = await _ocr.capture(self.ctx, region, Path(tmp) / "screen.png")
                text, how = await _ocr.read_text(self.ctx, shot)
        except _ocr.OcrError as exc:
            return str(exc)
        except DesktopError as exc:
            return f"I couldn't take a screenshot: {exc}"
        if not text:
            return ((note + " ") if note else "") + "I didn't find any text there."
        try:
            await _ocr.copy_text(text)
        except DesktopError as exc:
            self.ctx.show("ocr", text[:2000])
            return f"I read the text but couldn't copy it: {exc} It's on your screen instead."
        n = _ocr.word_count(text)
        self.ctx.show("ocr", text[:600])
        self.ctx.activity.record("screen", f"Copied {n} words from the screen", method=how)
        reply = f"Copied {n} word{'s' if n != 1 else ''}."
        return f"{note} {reply}" if note else reply

"""Smart clipboard: remembers what you copy so you can say "paste the link
I copied an hour ago" or "summarise what I just copied".

Kept only on this laptop. Anything that looks like a password, a one-time
code, a card number or a key is never stored. It's switched by the owner
only ([owner_only] clipboard_history), never by voice.
"""

from __future__ import annotations

import asyncio
import re
import sqlite3
import time

from ..core.paths import data_dir
from ..core.skills import Skill
from ..core.tools import tool
from ..desktop import extras

SECRET_PATTERNS = [
    re.compile(r"\b\d{4,8}\b\s*$"),                       # a lone OTP
    re.compile(r"\b(?:\d[ -]?){13,19}\b"),                 # card-like numbers
    re.compile(r"(?i)\b(sk|pk|rk)[-_][A-Za-z0-9]{16,}"),   # API keys
    re.compile(r"AIza[0-9A-Za-z_\-]{20,}"),
    re.compile(r"(?i)gh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"(?i)\b(password|passwd|pwd|otp|pin)\s*[:=]"),
]


def looks_secret(text: str) -> bool:
    t = text.strip()
    if not t:
        return True
    if any(p.search(t) for p in SECRET_PATTERNS):
        return True
    # A single "word" with letters, digits and symbols, no spaces: likely a password.
    if 8 <= len(t) <= 64 and " " not in t and re.search(r"[A-Z]", t) and re.search(r"[a-z]", t) \
            and re.search(r"\d", t) and re.search(r"[^A-Za-z0-9]", t) and "://" not in t:
        return True
    return False


def kind_of(text: str) -> str:
    t = text.strip()
    if re.match(r"https?://\S+$", t):
        return "link"
    if re.match(r"[\w.+-]+@[\w-]+\.[\w.]+$", t):
        return "email"
    if "\n" in t and re.search(r"[{};()=]|def |class |import ", t):
        return "code"
    return "text"


class ClipboardHistory(Skill):
    name = "clipboard_history"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.db: sqlite3.Connection | None = None
        self.task: asyncio.Task | None = None
        self.last = ""

    def _open(self) -> sqlite3.Connection:
        if self.db is None:
            self.db = sqlite3.connect(data_dir() / "clipboard.sqlite3")
            self.db.execute("create table if not exists clips(at real, kind text, text text)")
        return self.db

    async def start(self) -> None:
        self.task = self.ctx.task(self._watch())

    async def stop(self) -> None:
        if self.task:
            self.task.cancel()
        if self.db:
            self.db.close()
            self.db = None

    @property
    def enabled(self) -> bool:
        return bool(self.ctx.settings.get("owner_only", "clipboard_history"))

    def remember(self, text: str) -> bool:
        if not text or text == self.last or len(text) > 20000 or looks_secret(text):
            return False
        self.last = text
        db = self._open()
        db.execute("insert into clips values (?,?,?)", (time.time(), kind_of(text), text))
        keep = self.ctx.settings["clipboard"]
        db.execute("delete from clips where at < ?", (time.time() - keep["keep_days"] * 86400,))
        db.execute("delete from clips where rowid not in (select rowid from clips order by at desc limit ?)",
                   (keep["max_items"],))
        db.commit()
        return True

    async def _watch(self) -> None:
        while True:
            await asyncio.sleep(1.5)
            if not self.enabled:
                continue
            try:
                self.remember(await extras.clipboard_get())
            except Exception:  # noqa: BLE001
                await asyncio.sleep(10)

    def find(self, what: str = "", kind: str = "", minutes_ago: int = 0) -> list[tuple[float, str, str]]:
        db = self._open()
        sql, args = "select at, kind, text from clips where 1=1", []
        if kind:
            sql += " and kind = ?"
            args.append(kind)
        if what:
            sql += " and text like ?"
            args.append(f"%{what}%")
        if minutes_ago:
            target = time.time() - minutes_ago * 60
            sql += " order by abs(at - ?) limit 5"
            args.append(target)
        else:
            sql += " order by at desc limit 5"
        return list(db.execute(sql, args))

    @tool("clipboard_recall", "Find something copied earlier. kind: link, email, code or text.",
          {"what": {"type": "string"}, "kind": {"type": "string"}, "minutes_ago": {"type": "integer"}})
    async def clipboard_recall(self, what: str = "", kind: str = "", minutes_ago: int = 0) -> str:
        if not self.enabled:
            return "Clipboard history is off. You can switch it on in Rose's settings window."
        rows = self.find(what, kind, minutes_ago)
        if not rows:
            return "I don't have anything like that in your clipboard history."
        at, k, text = rows[0]
        await extras.clipboard_set(text)
        self.ctx.show("clipboard", text[:400])
        ago = int((time.time() - at) // 60)
        return f"Found the {k} you copied {ago} minutes ago. It's back on your clipboard, say paste it."

    @tool("clipboard_paste", "Paste what's on the clipboard into the current window.")
    async def clipboard_paste(self) -> str:
        await extras.paste_keys()
        return "Pasted."

    @tool("clipboard_summarise", "Summarise or explain what's on the clipboard now.")
    async def clipboard_summarise(self) -> str:
        text = (await extras.clipboard_get()).strip()
        if not text:
            return "Your clipboard is empty."
        if self.ctx.brain is None:
            return text[:300]
        return (await self.ctx.brain.complete(
            "Summarise this in two short spoken English sentences. If it is code, say what it does:\n\n"
            + text[:12000])).strip()

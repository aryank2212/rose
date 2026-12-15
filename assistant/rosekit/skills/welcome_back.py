"""Welcome back: when you talk to Rose after a while away (no voice command
for [hud] away_minutes, 45 by default), she finishes answering and then
says one line on what came in meanwhile. "What did I miss?" gives a bit more.

It watches Rose's voice state: every command you give moves her to
"thinking" with the reason "question" (guests don't count), and it counts
the notices that arrive on the bus while you're away.
"""

from __future__ import annotations

import asyncio
import time
from collections import deque
from typing import Any, Callable

from ..core.skills import Skill
from ..core.state import Change, Mode
from ..core.tools import tool
from ._hud_core import build_welcome_line, duration_words, missed_details, plural, speak_aside

OWN_KIND = "welcome_back"


class WelcomeBack(Skill):
    name = "welcome_back"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.active = False
        self.last_command = time.time()
        self.prev_command = self.last_command
        self.notices: deque[dict[str, Any]] = deque(maxlen=500)
        self.pending: str | None = None
        self.last_away: dict[str, Any] | None = None
        self._off: Callable[[], None] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._subscribed = False

    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        self.active = True
        self.last_command = self.prev_command = time.time()
        offs = [self.ctx.bus.on("notice", self._on_notice),
                self.ctx.bus.on("message.received", self._on_message),
                self.ctx.bus.on("email.received", self._on_message)]
        self._off = lambda: [off() for off in offs]
        if not self._subscribed:  # VoiceState has no unsubscribe; `active` silences it after stop
            self.ctx.state.subscribe(self._on_change)
            self._subscribed = True

    async def stop(self) -> None:
        self.active = False
        if self._off:
            self._off()

    # -- listening ------------------------------------------------------------------
    async def _on_notice(self, event) -> None:  # noqa: ANN001
        if event.get("kind") == OWN_KIND:
            return
        self.notices.append({
            "ts": time.time(),
            "kind": event.get("kind", "message" if event.get("sender") else "system"),
            "priority": event.get("priority", "normal"),
            "text": str(event.get("text", ""))[:300],
            "sender": str(event.get("sender", ""))[:60],
            "app": str(event.get("app", ""))[:20],
        })

    async def _on_message(self, event) -> None:  # noqa: ANN001
        # Only messages the host passes on (Rose 1.1: her own WhatsApp, Instagram, Gmail, ...). The kit's own
        # messaging hub announces with a "notice" instead, so it isn't counted twice.
        if event.source != "rose":
            return
        email = event.name == "email.received"
        self.notices.append({
            "ts": time.time(),
            "kind": "email" if email else "message",
            "priority": "normal",
            "text": str(event.get("snippet" if email else "text", ""))[:300],
            "sender": str(event.get("sender" if email else "contact", ""))[:60],
            "app": "Gmail" if email else str(event.get("platform") or str(event.get("app", "")).title())[:20],
        })

    def _on_change(self, change: Change) -> None:
        if not self.active:
            return
        if change.after is Mode.THINKING and change.reason == "question":
            self.on_command(change.at)
        elif self.pending and (change.after is Mode.ASLEEP
                               or (change.after is Mode.LISTENING and change.reason == "follow-up")):
            if self._loop is not None:
                self._loop.call_soon_threadsafe(lambda: self.ctx.task(self.deliver()))

    def on_command(self, at: float) -> None:
        gap = at - self.last_command
        away = float(self.ctx.settings.get("hud", "away_minutes")) * 60
        if gap > away > 0:
            missed = [n for n in self.notices if n["ts"] >= self.last_command]
            self.last_away = {"start": self.last_command, "end": at, "notices": missed}
            if self.ctx.settings.get("hud", "welcome_back"):
                self.pending = build_welcome_line(self.ctx.owner, gap, missed)
        self.prev_command, self.last_command = self.last_command, at

    async def deliver(self) -> None:
        line, self.pending = self.pending, None
        if line:
            await speak_aside(self.ctx, line)

    # -- tool ------------------------------------------------------------------------
    def report(self, now: float | None = None) -> str:
        now = time.time() if now is None else now
        if self.last_away and now - self.last_away["end"] < 3600:
            notices = self.last_away["notices"]
            span = self.last_away["end"] - self.last_away["start"]
            head = f"While you were away for {duration_words(span)}"
        else:
            since = self.prev_command
            notices = [n for n in self.notices if n["ts"] >= since]
            head = f"In the last {duration_words(now - since)}"
        if not notices:
            return f"{head}, nothing came in."
        details = missed_details(notices)
        if details:
            self.ctx.show("missed", "\n".join(details))
        lines = " ".join(details)
        return f"{head}, {plural(len(notices), 'notice')} came in. {lines}".strip()

    @tool("what_did_i_miss", "What came in (messages, reminders, alerts) while you were away from Rose.")
    async def what_did_i_miss(self) -> str:
        self.pending = None  # this answer covers it; don't say the welcome line as well
        return self.report()

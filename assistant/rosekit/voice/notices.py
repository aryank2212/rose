"""Notices wait their turn.

CLOVE read every WhatsApp and Instagram notification aloud the moment it
arrived, even while you were talking to it. Rose never does that. Incoming
messages are collected here. When you call Rose, she answers you. At the next
pause she offers one line ("3 new messages, want them?") and reads them only
if you say yes.

Reminders you set yourself and Allow/Deny questions are "high" priority and
are spoken at the next pause without asking first.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field


@dataclass
class Notice:
    text: str
    kind: str = "message"   # message, reminder, approval, system
    priority: str = "normal"  # normal or high
    sender: str = ""
    app: str = ""
    at: float = field(default_factory=time.time)


class NoticeBoard:
    def __init__(self, important: list[str] | None = None) -> None:
        self.important = {n.lower() for n in (important or [])}
        self._items: list[Notice] = []
        self._offered_upto = 0.0

    def add(self, notice: Notice) -> None:
        self._items.append(notice)

    def take_high(self) -> list[Notice]:
        high = [n for n in self._items if n.priority == "high"]
        self._items = [n for n in self._items if n.priority != "high"]
        return high

    @property
    def messages(self) -> list[Notice]:
        return [n for n in self._items if n.kind == "message"]

    def offer_line(self) -> str:
        """One short line about new messages, or "" if there is nothing new to offer."""
        new = [n for n in self.messages if n.at > self._offered_upto]
        if not new:
            return ""
        self._offered_upto = max(n.at for n in new)
        total = len(self.messages)
        people = {n.sender for n in self.messages if n.sender}
        vip = [p for p in people if p.lower() in self.important]
        noun = "message" if total == 1 else "messages"
        if vip:
            return f"{total} new {noun}, including one from {vip[0]}. Want them?"
        if len(people) == 1:
            return f"{total} new {noun} from {next(iter(people))}. Want them?"
        return f"{total} new {noun}. Want them?"

    def read_out(self) -> list[str]:
        """Messages grouped by person, important people first. Clears them."""
        msgs = self.messages
        self._items = [n for n in self._items if n.kind != "message"]
        by_person: dict[str, list[Notice]] = {}
        for n in msgs:
            by_person.setdefault(n.sender or n.app or "Someone", []).append(n)
        order = sorted(by_person, key=lambda p: (p.lower() not in self.important, -len(by_person[p])))
        lines = []
        for person in order:
            items = by_person[person]
            app = items[0].app
            where = f" on {app}" if app else ""
            if len(items) == 1:
                lines.append(f"{person}{where} says: {items[0].text}")
            else:
                lines.append(f"{person}{where} sent {len(items)} messages. The latest: {items[-1].text}")
        return lines

    def clear(self) -> None:
        self._items.clear()

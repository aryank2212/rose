"""Command undo: "undo that" reverses Rose's last change.

Skills that change something (a volume level, a file move, an app she
opened, a mood she set) push an entry with a short description and a
function that puts things back. Undo runs the newest entry that is less
than an hour old. Messages already sent can't be unsent this way, and Rose
says so instead of pretending.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Awaitable, Callable

Revert = Callable[[], Awaitable[str | None]]


@dataclass
class UndoEntry:
    what: str
    revert: Revert
    at: float = field(default_factory=time.time)
    # An action kind (like "calendar_change") when undoing it changes
    # something on the owner's accounts: the guard asks before it runs.
    kind: str = ""


class UndoLog:
    def __init__(self, keep: int = 30, max_age: float = 3600.0) -> None:
        self.keep = keep
        self.max_age = max_age
        self._items: list[UndoEntry] = []

    def push(self, what: str, revert: Revert, kind: str = "") -> None:
        self._items.append(UndoEntry(what, revert, kind=kind))
        del self._items[: -self.keep]

    def peek(self) -> UndoEntry | None:
        self._expire()
        return self._items[-1] if self._items else None

    def _expire(self) -> None:
        cutoff = time.time() - self.max_age
        self._items = [e for e in self._items if e.at >= cutoff]

    async def undo(self, guard=None) -> str:  # noqa: ANN001
        entry = self.peek()
        if entry is None:
            return "There's nothing of mine to undo from the last hour."
        if entry.kind and guard is not None:
            from .guard import Action  # noqa: PLC0415

            ran, _ = await guard.run(Action(entry.kind, f"Undo {entry.what}"), entry.revert)
            if not ran:
                return "Okay, I left it as it is."
            self._items.remove(entry)
            return f"Undone: {entry.what}."
        self._items.pop()
        await entry.revert()
        return f"Undone: {entry.what}."

    def __len__(self) -> int:
        self._expire()
        return len(self._items)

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

# A revert returns None or a note (success), (ok, message) to say whether it worked, or raises on failure.
Revert = Callable[[], Awaitable["str | None | tuple[bool, str]"]]


def revert_outcome(result: object) -> tuple[bool, str]:
    """(worked, message) from what a revert returned. None or anything else means it worked (older reverts
    return None, a note, or whatever the call they wrap returns); only an explicit (False, why) fails."""
    if isinstance(result, tuple) and len(result) == 2 and isinstance(result[0], bool):
        return result[0], str(result[1] or "").strip()[:200]
    if isinstance(result, str):
        return True, result.strip()[:200]
    return True, ""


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

            try:
                ran, result = await guard.run(Action(entry.kind, f"Undo {entry.what}"), entry.revert)
            except Exception as exc:  # noqa: BLE001
                return self._failed(entry, exc)
            if not ran:
                return "Okay, I left it as it is."
        else:
            try:
                result = await entry.revert()
            except Exception as exc:  # noqa: BLE001
                return self._failed(entry, exc)
        ok, message = revert_outcome(result)
        if not ok:
            # Keep the entry: nothing was put back, so it can be tried again.
            return f"I couldn't undo {entry.what}" + (f": {message}" if message else ".")
        # The list may have changed while the revert ran (or waited for Allow): drop this exact entry only.
        self._items = [e for e in self._items if e is not entry]
        return f"Undone: {entry.what}." + (f" {message}" if message else "")

    @staticmethod
    def _failed(entry: UndoEntry, exc: BaseException) -> str:
        detail = str(exc).strip()[:200]
        return f"I couldn't undo {entry.what}" + (f": {detail}" if detail else ".")

    def __len__(self) -> int:
        self._expire()
        return len(self._items)

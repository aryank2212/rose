"""Rose's voice state, kept in one place.

CLOVE went quiet because "muted" was spread across several flags (one for the
microphone, one for output, one for a background observer), and waking up
reset only some of them. Rose has exactly one state value. Whether she may
listen, think or speak is worked out from it, so "wake up" cannot leave half
of her muted.

    ASLEEP     waiting for the wake word (local only, nothing leaves the laptop)
    LISTENING  in a conversation, hearing you
    THINKING   working on an answer
    SPEAKING   talking (you can talk over her)
    MUTED      deaf and silent; only the local "wake up" detector runs
"""

from __future__ import annotations

import enum
import threading
import time
from dataclasses import dataclass
from typing import Callable


class Mode(enum.Enum):
    ASLEEP = "asleep"
    LISTENING = "listening"
    THINKING = "thinking"
    SPEAKING = "speaking"
    MUTED = "muted"


ALLOWED: dict[Mode, set[Mode]] = {
    Mode.ASLEEP: {Mode.LISTENING, Mode.SPEAKING, Mode.MUTED},
    Mode.LISTENING: {Mode.THINKING, Mode.ASLEEP, Mode.SPEAKING, Mode.MUTED},
    Mode.THINKING: {Mode.SPEAKING, Mode.LISTENING, Mode.ASLEEP, Mode.MUTED},
    Mode.SPEAKING: {Mode.LISTENING, Mode.ASLEEP, Mode.THINKING, Mode.MUTED},
    Mode.MUTED: {Mode.LISTENING, Mode.ASLEEP},
}


class TransitionError(RuntimeError):
    pass


@dataclass(frozen=True)
class Change:
    before: Mode
    after: Mode
    reason: str
    at: float


class VoiceState:
    def __init__(self) -> None:
        self._mode = Mode.ASLEEP
        self._lock = threading.RLock()
        self._listeners: list[Callable[[Change], None]] = []
        self.history: list[Change] = []

    @property
    def mode(self) -> Mode:
        return self._mode

    # Everything else is derived from the one mode value.
    @property
    def may_listen(self) -> bool:
        return self._mode in (Mode.LISTENING, Mode.SPEAKING)

    @property
    def may_think(self) -> bool:
        return self._mode in (Mode.LISTENING, Mode.THINKING)

    @property
    def may_speak(self) -> bool:
        return self._mode is not Mode.MUTED

    @property
    def muted(self) -> bool:
        return self._mode is Mode.MUTED

    def subscribe(self, fn: Callable[[Change], None]) -> None:
        self._listeners.append(fn)

    def to(self, mode: Mode, reason: str = "") -> Change:
        with self._lock:
            before = self._mode
            if mode is before:
                change = Change(before, mode, reason, time.time())
                return change
            if mode not in ALLOWED[before]:
                raise TransitionError(f"Rose cannot go from {before.value} to {mode.value}.")
            self._mode = mode
            change = Change(before, mode, reason, time.time())
            self.history.append(change)
            if len(self.history) > 200:
                del self.history[:100]
        for fn in list(self._listeners):
            try:
                fn(change)
            except Exception:  # noqa: BLE001
                pass
        return change

    def mute(self, reason: str = "mute") -> Change:
        return self.to(Mode.MUTED, reason)

    def unmute(self, reason: str = "wake up") -> Change:
        """Bring back hearing, thinking and speaking in one step."""
        with self._lock:
            if self._mode is not Mode.MUTED:
                return Change(self._mode, self._mode, reason, time.time())
            return self.to(Mode.LISTENING, reason)

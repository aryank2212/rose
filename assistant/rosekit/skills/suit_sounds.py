"""Suit sounds: tiny synthesized chimes, made in memory, never saved.

- "listening" when Rose wakes up and starts listening
- "done" when a job on the jobs board finishes
- "warning" for a high-priority notice
- "error" when a tool call fails or a job fails

Needs sounddevice (a normal Rose dependency); without it the chimes are
skipped silently."""

from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
from typing import Any, Callable

import numpy as np

from ..core import paths
from ..core.jobs import get_jobs
from ..core.skills import Skill
from ..core.state import Change, Mode
from ..core.textio import JsonFile
from ..core.tools import tool

log = logging.getLogger("rose.suit_sounds")

RATE = 44100

# (frequency Hz, start s, length s) notes of each chime.
CHIMES: dict[str, list[tuple[float, float, float]]] = {
    "listening": [(660.0, 0.0, 0.09), (990.0, 0.07, 0.14)],
    "done": [(784.0, 0.0, 0.10), (1046.5, 0.08, 0.10), (1318.5, 0.16, 0.18)],
    "warning": [(587.0, 0.0, 0.12), (587.0, 0.18, 0.12)],
    "error": [(440.0, 0.0, 0.14), (311.0, 0.12, 0.22)],
}


def make_chime(kind: str, volume: float = 0.25, rate: int = RATE) -> np.ndarray:
    """A float32 mono chime with soft attack and exponential decay."""
    notes = CHIMES.get(kind)
    if not notes:
        raise ValueError(f"unknown chime {kind}")
    volume = max(0.0, min(1.0, float(volume)))
    total = max(start + length for _, start, length in notes)
    out = np.zeros(int(total * rate) + 1, dtype=np.float32)
    for freq, start, length in notes:
        n = int(length * rate)
        t = np.arange(n, dtype=np.float32) / rate
        tone = np.sin(2 * np.pi * freq * t) + 0.25 * np.sin(2 * np.pi * freq * 2 * t)
        attack = np.minimum(1.0, t / 0.006)
        decay = np.exp(-t * (5.0 / length))
        i = int(start * rate)
        out[i:i + n] += (tone * attack * decay).astype(np.float32)[: len(out) - i]
    peak = float(np.max(np.abs(out))) or 1.0
    return (out / peak * 0.9 * volume).astype(np.float32)


class Throttle:
    """At most one chime per gap seconds (rapid events would otherwise stack)."""

    def __init__(self, gap: float = 0.35, clock: Callable[[], float] = time.monotonic) -> None:
        self.gap, self.clock, self.last = gap, clock, -1e9

    def ready(self) -> bool:
        now = self.clock()
        if now - self.last < self.gap:
            return False
        self.last = now
        return True


def chime_for_state(change: Change) -> str | None:
    """Chime only when Rose wakes into listening, not after every reply."""
    if change.after is Mode.LISTENING and change.before in (Mode.ASLEEP, Mode.MUTED):
        return "listening"
    return None


def chime_for_tool_result(name: str, result: str) -> str | None:
    return "error" if result.startswith(f"{name} failed:") else None


def finished_jobs(before: dict[int, str], jobs: dict[int, Any]) -> tuple[list[str], dict[int, str]]:
    """Compare job statuses; return chimes for jobs that just ended and the new status map."""
    chimes, now = [], {}
    for jid, job in jobs.items():
        now[jid] = job.status
        was = before.get(jid, "running")
        if was == "running" and job.status == "done":
            chimes.append("done")
        elif was == "running" and job.status == "failed":
            chimes.append("error")
    return chimes, now


class _ToolFailureWatch(logging.Handler):
    """ToolBox logs "Tool %s failed" when a tool raises, and has no event for it
    yet, so the error chime listens to that log line."""

    def __init__(self, on_fail: Callable[[], None]) -> None:
        super().__init__(level=logging.ERROR)
        self.on_fail = on_fail

    def emit(self, record: logging.LogRecord) -> None:
        if record.msg == "Tool %s failed":
            try:
                self.on_fail()
            except Exception:  # noqa: BLE001
                pass


def _default_player() -> Callable[[np.ndarray, int], None] | None:
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return None  # never beep during the test suite
    try:
        import sounddevice as sd  # noqa: PLC0415
    except Exception:  # noqa: BLE001 - not installed or no PortAudio
        return None

    def play(data: np.ndarray, rate: int) -> None:
        sd.play(data, rate, blocking=False)

    return play


class SuitSounds(Skill):
    name = "suit_sounds"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.active = False
        self.throttle = Throttle()
        self._player: Callable[[np.ndarray, int], None] | None = None
        self._player_loaded = False
        self._cache: dict[tuple[str, float], np.ndarray] = {}
        self._job_status: dict[int, str] = {}
        self._off: list[Callable[[], None]] = []
        self.played: list[str] = []  # last few chimes, for tests and debugging
        self._log_watch: logging.Handler | None = None
        self.state_file = JsonFile(paths.data_dir() / "suit_sounds.json", {})
        # The on/off choice made by voice (saved in state_file). It wins over the settings
        # value until changed by voice again, so a settings reload can't undo it.
        self._voice_on: bool | None = None

    # -- wiring ------------------------------------------------------------------------------
    async def start(self) -> None:
        saved = self.state_file.load()
        if isinstance(saved, dict) and isinstance(saved.get("on"), bool):
            self._voice_on = saved["on"]
            self.ctx.settings.set("suit_sounds", "on", saved["on"])
        self.active = True
        self.ctx.state.subscribe(self._on_state)  # VoiceState has no unsubscribe; `active` gates it
        self._off.append(self.ctx.bus.on("notice", self._on_notice))
        self._off.append(self.ctx.bus.on("tool.failed", lambda _e: self.chime("error")))
        self.ctx.tools.listeners.append(self._on_tool)
        if not getattr(self.ctx.tools, "on_fail", None):
            # Older cores have no tool.failed event: watch the tool log instead.
            self._log_watch = _ToolFailureWatch(lambda: self.chime("error"))
            logging.getLogger("rose.tools").addHandler(self._log_watch)
        board = get_jobs(self.ctx)
        self._job_status = {jid: j.status for jid, j in board.jobs.items()}
        board.listeners.append(self._on_jobs)

    async def stop(self) -> None:
        self.active = False
        for off in self._off:
            off()
        self._off.clear()
        if self._on_tool in self.ctx.tools.listeners:
            self.ctx.tools.listeners.remove(self._on_tool)
        if self._log_watch is not None:
            logging.getLogger("rose.tools").removeHandler(self._log_watch)
            self._log_watch = None
        board = get_jobs(self.ctx)
        if self._on_jobs in board.listeners:
            board.listeners.remove(self._on_jobs)

    def _on_state(self, change: Change) -> None:
        kind = chime_for_state(change)
        if kind:
            self.chime(kind)

    def _on_notice(self, event: Any) -> None:
        if str(event.get("priority", "")).lower() == "high":
            self.chime("warning")

    def _on_tool(self, name: str, args: dict[str, Any], result: str) -> None:
        kind = chime_for_tool_result(name, result)
        if kind:
            self.chime(kind)

    def _on_jobs(self, board: Any) -> None:
        chimes, self._job_status = finished_jobs(self._job_status, board.jobs)
        if chimes:
            self.chime("error" if "error" in chimes else "done")

    # -- playing -----------------------------------------------------------------------------
    def _enabled(self) -> bool:
        if self._voice_on is not None:
            return self._voice_on
        try:
            return bool(self.ctx.settings.get("suit_sounds", "on"))
        except Exception:  # noqa: BLE001
            return False

    def _volume(self) -> float:
        try:
            return max(0.0, min(1.0, float(self.ctx.settings.get("suit_sounds", "volume"))))
        except Exception:  # noqa: BLE001
            return 0.25

    def player(self) -> Callable[[np.ndarray, int], None] | None:
        if not self._player_loaded:
            self._player, self._player_loaded = _default_player(), True
        return self._player

    def chime(self, kind: str) -> bool:
        """Play a chime if enabled. Never raises; returns True when one was started."""
        if not self.active or not self._enabled() or not self.throttle.ready():
            return False
        player = self.player()
        if player is None:
            return False
        vol = round(self._volume(), 2)
        if vol <= 0:
            return False
        data = self._cache.get((kind, vol))
        if data is None:
            data = self._cache[(kind, vol)] = make_chime(kind, vol)
        self.played = (self.played + [kind])[-10:]

        def go() -> None:
            try:
                player(data, RATE)
            except Exception:  # noqa: BLE001 - no output device and the like
                log.debug("Chime %s not played", kind, exc_info=True)

        try:
            asyncio.get_running_loop().run_in_executor(None, go)
        except RuntimeError:  # called from a thread with no loop
            threading.Thread(target=go, daemon=True).start()
        return True

    # -- tool ----------------------------------------------------------------------------------
    @tool("suit_sounds", "Turn Rose's short suit chimes (listening, done, warning, error) on or off.",
          {"on": {"type": "boolean", "description": "true to turn chimes on, false to turn them off"}}, ["on"])
    async def suit_sounds(self, on: bool) -> str:
        if isinstance(on, str):
            on = on.strip().lower() in ("true", "yes", "on", "1")
        on = bool(on)
        self._voice_on = on
        self.ctx.settings.set("suit_sounds", "on", on)
        # Remembered in Rose's data folder, so the settings file you edit is left alone.
        self.state_file.save({"on": on})
        if not on:
            return "Suit sounds off."
        if self.player() is None:
            return "Suit sounds are on, but I need the sounddevice package to play them: pip install sounddevice."
        self.chime("done")
        return "Suit sounds on."

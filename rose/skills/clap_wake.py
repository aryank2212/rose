"""Clap wake: clap twice and Rose wakes up, as if you'd said her name.

Off unless you switch it on ("turn on clap wake" or the clap_wake.on
setting). The detector runs on this laptop and only looks at sound levels;
nothing is saved or sent. Your voice is still checked after she wakes.
"""

from __future__ import annotations

import logging
import time
from typing import Callable

import numpy as np

from ..core.paths import data_dir
from ..core.skills import Skill
from ..core.textio import JsonFile
from ..core.tools import tool
from ._sound_detect import ClapDetector

log = logging.getLogger("rose.clap_wake")


def clamp_sensitivity(value: object) -> int:
    try:
        return max(1, min(10, int(value)))  # type: ignore[call-overload]
    except (TypeError, ValueError):
        return 5


class ClapWake(Skill):
    name = "clap_wake"
    description = "Wake Rose with a double clap."

    def __init__(self, ctx, clock: Callable[[], float] = time.monotonic) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.file = JsonFile(data_dir() / "clap_wake.json", {})
        self.detector = ClapDetector(sensitivity=self._sensitivity())
        self.clock = clock
        self._last_wake = -1e9
        self.wakes = 0
        saved = self.file.load().get("on")
        self._override: bool | None = saved if isinstance(saved, bool) else None

    def _sensitivity(self) -> int:
        try:
            return clamp_sensitivity(self.ctx.settings.get("clap_wake", "sensitivity"))
        except Exception:  # noqa: BLE001
            return 5

    @property
    def on(self) -> bool:
        if self._override is not None:
            return self._override  # what you last said by voice wins
        try:
            return bool(self.ctx.settings.get("clap_wake", "on"))
        except Exception:  # noqa: BLE001
            return False

    async def start(self) -> None:
        taps = self.ctx.extras.setdefault("audio_taps", [])
        if self.tap not in taps:
            taps.append(self.tap)

    async def stop(self) -> None:
        taps = self.ctx.extras.get("audio_taps", [])
        while self.tap in taps:
            taps.remove(self.tap)

    # -- the mic tap (sync, fast) ------------------------------------------
    def tap(self, frame: np.ndarray) -> None:
        if not self.on:
            return
        self.detector.sensitivity = self._sensitivity()
        if self.detector.feed(frame):
            self.clapped()

    def clapped(self) -> bool:
        now = self.clock()
        if now - self._last_wake < 2.0:
            return False
        loop = self.ctx.extras.get("voice_loop")
        if loop is None or not hasattr(loop, "wake_by_signal"):
            return False
        self._last_wake = now
        self.wakes += 1
        # The tap runs inside the voice loop's coroutine, so there is a running loop.
        self.ctx.task(loop.wake_by_signal("clap"))
        return True

    def _set(self, value: bool) -> None:
        data = self.file.load()
        data["on"] = value
        self.file.save(data)
        self._override = value
        self.detector = ClapDetector(sensitivity=self._sensitivity())

    # -- tools ----------------------------------------------------------------
    @tool("clap_wake_on", "Turn on clap wake: a double clap wakes Rose without saying her name.")
    async def clap_wake_on(self) -> str:
        self._set(True)
        if self.ctx.extras.get("voice_loop") is None:
            return "Clap wake is on, but my voice isn't running right now, so claps won't wake me yet."
        return "Clap wake is on. Clap twice and I'll listen."

    @tool("clap_wake_off", "Turn off clap wake, so claps no longer wake Rose.")
    async def clap_wake_off(self) -> str:
        self._set(False)
        return "Clap wake is off."

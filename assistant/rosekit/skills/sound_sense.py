"""Sound sense: Rose notices the cooker whistle, an alarm beeping or the doorbell.

Everything happens on this laptop with cheap spectrum checks on the mic
frames Rose already gets. No sound is ever saved or sent anywhere; the
detector keeps only a few seconds of numbers (levels and peak pitch).
Cooker whistles are counted, so "how many whistles?" has an answer.
Off unless you switch it on ("turn on sound sense", or the sound_sense.on setting).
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
from ._sound_detect import Cooldown, SoundDetector

log = logging.getLogger("rose.sound_sense")

KINDS = ("whistle", "alarm", "doorbell")
NAMES = {"whistle": "cooker whistle", "alarm": "alarm beeping", "doorbell": "doorbell"}


def ordinal_whistle(n: int) -> str:
    return f"That's whistle {n}."


def notice_text(kind: str, whistles: int = 0) -> str:
    if kind == "whistle":
        return f"I hear the cooker whistle. {ordinal_whistle(whistles)}" if whistles else "I hear the cooker whistle."
    if kind == "alarm":
        return "I hear an alarm beeping. Please check for smoke or fire."
    if kind == "doorbell":
        return "I think the doorbell just rang."
    return "I heard something."


def wanted_kinds(raw: object) -> set[str]:
    """Settings list -> the known kinds in it ("cooker", "smoke" and "bell" are understood too)."""
    aliases = {"cooker": "whistle", "pressure_cooker": "whistle", "whistle": "whistle", "smoke": "alarm",
               "alarm": "alarm", "beep": "alarm", "doorbell": "doorbell", "bell": "doorbell", "door": "doorbell"}
    out = set()
    for item in raw if isinstance(raw, (list, tuple, set)) else []:
        kind = aliases.get(str(item).strip().lower().replace(" ", "_"))
        if kind:
            out.add(kind)
    return out


class SoundSense(Skill):
    name = "sound_sense"
    description = "Notices the cooker whistle, alarm beeps and the doorbell, offline."

    def __init__(self, ctx, clock: Callable[[], float] = time.monotonic) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.detector = SoundDetector()
        self.cooldown = Cooldown(float(self._setting("cooldown_seconds", 120)), clock)
        self.whistles = 0
        self.last_heard: dict[str, float] = {}
        self.clock = clock
        self.file = JsonFile(data_dir() / "sound_sense.json", {})
        saved = self.file.load().get("on")
        self._override: bool | None = saved if isinstance(saved, bool) else None

    def _setting(self, key: str, default):  # noqa: ANN001, ANN205
        try:
            return self.ctx.settings.get("sound_sense", key)
        except Exception:  # noqa: BLE001 - settings section not merged (very old config)
            return default

    @property
    def on(self) -> bool:
        if self._override is not None:
            return self._override  # what you last said by voice wins
        return bool(self._setting("on", False))

    def _set(self, value: bool) -> None:
        data = self.file.load()
        data["on"] = value
        self.file.save(data)
        self._override = value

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
        for kind in self.detector.feed(frame):
            self.heard(kind)

    def heard(self, kind: str) -> str:
        """Handle one detected sound. Returns the notice text, or "" when quiet."""
        if kind not in wanted_kinds(self._setting("kinds", list(KINDS))):
            return ""
        self.last_heard[kind] = time.time()
        if kind == "whistle":
            self.whistles += 1
        self.cooldown.seconds = float(self._setting("cooldown_seconds", 120))
        if not self.cooldown.ready(kind):
            return ""
        text = notice_text(kind, self.whistles if kind == "whistle" else 0)
        self.ctx.activity.record("sound_sense", text)
        self.ctx.show("sound", text)
        try:
            self.ctx.task(self.ctx.notice(text, priority="high", kind="sound"))
        except RuntimeError:  # no running loop (called from a plain test)
            log.info("Sound sense: %s", text)
        return text

    # -- tools ----------------------------------------------------------------
    @tool("sound_sense_status", "Say whether Rose is listening for the cooker whistle, alarms and the doorbell.")
    async def sound_sense_status(self) -> str:
        if not self.on:
            return "Sound sense is off. Say turn on sound sense to switch it on."
        kinds = [NAMES[k] for k in KINDS if k in wanted_kinds(self._setting("kinds", list(KINDS)))]
        if not kinds:
            return "Sound sense is on, but no sounds are chosen in the settings."
        listed = kinds[0] if len(kinds) == 1 else ", ".join(kinds[:-1]) + " and " + kinds[-1]
        extra = f" I've counted {self.whistles} cooker whistle{'s' if self.whistles != 1 else ''}." if self.whistles else ""
        return f"I'm listening for the {listed}, all on this laptop.{extra}"

    @tool("sound_sense_on", "Turn on sound sense: Rose listens for the cooker whistle, alarm beeps and the doorbell, "
                            "on this laptop only.")
    async def sound_sense_on(self) -> str:
        self._set(True)
        if self.ctx.extras.get("voice_loop") is None:
            return "Sound sense is on, but my microphone isn't running right now, so I can't hear anything yet."
        return "Sound sense is on. I'll tell you when I hear the cooker whistle, an alarm or the doorbell."

    @tool("sound_sense_off", "Turn off sound sense, so Rose stops listening for the cooker, alarms and the doorbell.")
    async def sound_sense_off(self) -> str:
        self._set(False)
        return "Sound sense is off."

    @tool("cooker_count", "How many pressure-cooker whistles Rose has heard since the count was reset.")
    async def cooker_count(self) -> str:
        if self.whistles == 0:
            return "I haven't heard any cooker whistles yet."
        if self.whistles == 1:
            return "I've heard one cooker whistle."
        return f"I've heard {self.whistles} cooker whistles."

    @tool("cooker_reset", "Reset the cooker whistle count to zero, for example when starting new cooking.")
    async def cooker_reset(self) -> str:
        self.whistles = 0
        return "Whistle count reset. I'll count from one."

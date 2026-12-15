"""The heart of Rose: hear, decide, answer, speak.

States: starting -> asleep (waiting for "Rose") -> listening (follow-up
window, no name needed) -> thinking -> speaking -> listening ... The mic is
paused while Rose speaks so she never answers herself.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Callable

import numpy as np

from .stt import split_wake

log = logging.getLogger("rose")

STOP_WORDS = {"stop", "be quiet", "shut up", "cancel", "never mind", "nevermind", "that's all", "thanks rose",
              "thank you rose"}


class Rose:
    def __init__(self, settings: dict[str, Any], brain: Any, stt: Any, voice: Any,
                 emit: Callable[[dict[str, Any]], None] | None = None, clock: Callable[[], float] = time.monotonic) -> None:
        self.s = settings
        self.brain = brain
        self.stt = stt
        self.voice = voice
        self.emit = emit or (lambda _e: None)
        self.clock = clock
        self.state = "starting"
        self.follow_until = 0.0
        self.muted = False
        self.mic: Any = None
        self.busy = asyncio.Lock()
        self.queue: asyncio.Queue[np.ndarray] = asyncio.Queue(maxsize=4)

    # -- state shown on screen ------------------------------------------------------------
    def set_state(self, state: str) -> None:
        self.state = state
        self.emit({"type": "state", "state": state, "muted": self.muted})

    def awake(self) -> bool:
        return self.clock() < self.follow_until

    def keep_awake(self) -> None:
        self.follow_until = self.clock() + float(self.s["follow_up_seconds"])

    def rest_state(self) -> str:
        return "muted" if self.muted else ("listening" if self.awake() else "asleep")

    # -- audio in --------------------------------------------------------------------------
    def utterance(self, audio: np.ndarray) -> None:
        """Called on the event loop for each stretch of speech the mic heard."""
        if self.muted or self.state in ("thinking", "speaking"):
            return
        try:
            self.queue.put_nowait(audio)
        except asyncio.QueueFull:
            log.info("Dropping speech: still working on earlier speech.")

    async def worker(self) -> None:
        while True:
            audio = await self.queue.get()
            try:
                await self.hear(audio)
            except Exception as exc:  # noqa: BLE001 - keep listening whatever happens
                log.exception("Couldn't handle speech")
                self.emit({"type": "error", "text": f"Speech failed: {exc}"})
                self.set_state(self.rest_state())

    async def hear(self, audio: np.ndarray) -> None:
        was_awake = self.awake()
        self.emit({"type": "hearing"})
        text = await self.stt.transcribe(audio)
        secs = getattr(self.stt, "last_seconds", 0.0)
        if not text:
            self.emit({"type": "heard", "text": "", "for_me": False, "secs": secs})
            self.set_state(self.rest_state())
            return
        woke, rest = split_wake(text, self.s["wake_word"])
        # still inside the window if it was open when you started speaking
        for_me = woke or was_awake or self.awake()
        self.emit({"type": "heard", "text": text, "for_me": for_me, "secs": round(secs, 2)})
        if not for_me:
            self.set_state(self.rest_state())
            return
        request = rest if woke else text
        if not request:
            self.keep_awake()
            self.set_state("listening")
            await self.speak("Yes?")
            return
        if request.lower().strip(" .!?,") in STOP_WORDS:
            self.follow_until = 0.0
            self.voice.stop()
            self.set_state(self.rest_state())
            return
        await self.answer(request)

    # -- answering -------------------------------------------------------------------------
    async def answer(self, text: str, typed: bool = False) -> str:
        async with self.busy:
            self.emit({"type": "you", "text": text, "typed": typed})
            self.set_state("thinking")
            started = time.perf_counter()
            try:
                reply = await self.brain.ask(text)
            except Exception as exc:  # noqa: BLE001
                reply = str(exc) or "Something went wrong."
                log.warning("Brain error: %s", reply)
                self.emit({"type": "error", "text": reply})
            self.emit({"type": "rose", "text": reply, "secs": round(time.perf_counter() - started, 2)})
            await self.speak(reply)
            self.keep_awake()
            self.set_state(self.rest_state())
            return reply

    async def speak(self, text: str) -> None:
        if not self.s["speak"] or not text:
            return
        self.set_state("speaking")
        if self.mic is not None:
            self.mic.paused = True
        try:
            await self.voice.say(text)
        finally:
            if self.mic is not None:
                await asyncio.sleep(0.25)  # let the room go quiet before listening again
                self.mic.paused = False

    async def announce(self, text: str) -> None:
        """For things that happen on their own, like a timer ending."""
        self.emit({"type": "rose", "text": text})
        await self.speak(text)
        self.set_state(self.rest_state())

    def toggle_mute(self) -> None:
        self.muted = not self.muted
        if self.muted:
            self.follow_until = 0.0
            self.voice.stop()
        self.set_state(self.rest_state())

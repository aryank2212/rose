"""The conversation loop: wake, listen, think, speak, and talk over her.

What changed from CLOVE, on purpose:

* Saying "Rose" gets "Yes, Aryan?" straight from the laptop (a prepared
  clip), with no cloud round trip and no "Done".
* "Rose, open Firefox" in one breath works: the command after the wake word
  is used directly.
* After an answer Rose keeps listening for a few seconds, so follow-ups need
  no name.
* "Mute yourself" really stops listening and thinking. While muted only a
  local detector for "wake up" runs, and nothing you say is kept or sent.
* "Wake up" turns hearing and speaking back on together and says so.
* Notifications never interrupt; they are offered at the next pause.
* What you say must be English. Hinglish gets a polite "say that in English".
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Awaitable, Callable

import numpy as np

from ..brain.base import BrainError, Conversation
from ..core.context import Context
from ..core.english import is_english
from ..core.state import Mode
from .notices import Notice, NoticeBoard
from .speaker import VoiceID
from .stt import Transcriber, has_phrase, normalize, split_wake
from .tts import SpeechOut
from .vad import Segmenter, rms

log = logging.getLogger("rose.voice")

STOP_WORDS = {"stop", "cancel", "never mind", "nevermind", "shut up", "quiet", "enough"}
SLEEP_WORDS = {"thats all", "that's all", "goodbye", "bye", "go to sleep", "thank you thats all", "nothing", "no thanks"}
YES_WORDS = {"yes", "yeah", "yep", "sure", "go ahead", "read them", "yes please", "ok", "okay", "please"}
ALLOW_WORDS = {"allow", "allow it", "yes allow", "yes allow it", "approve", "do it", "go ahead", "yes",
               "yes please", "send it", "yes send it", "sure"}
DENY_WORDS = {"deny", "deny it", "dont", "don't", "no", "no dont", "cancel it"}
MUTE_EXTRA = {"mute", "go silent", "be silent", "stop listening"}


class VoiceLoop:
    def __init__(
        self,
        ctx: Context,
        frames: "asyncio.Queue[np.ndarray]",
        quick_stt: Transcriber,
        stt: Transcriber,
        speech: SpeechOut,
        conversation: Conversation,
        notices: NoticeBoard,
        voice_id: VoiceID | None = None,
        segmenter: Segmenter | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.ctx = ctx
        self.frames = frames
        self.quick_stt = quick_stt
        self.stt = stt
        self.speech = speech
        self.conversation = conversation
        self.notices = notices
        self.voice_id = voice_id
        self.seg = segmenter or Segmenter()
        self.clock = clock
        v = ctx.settings["voice"]
        self.wake_word: str = v["wake_word"]
        self.follow_up = float(v["follow_up_seconds"])
        self.barge_in = bool(v["barge_in"])
        self.mute_phrase: str = v["mute_phrase"]
        self.unmute_phrase: str = v["unmute_phrase"]
        self.deadline = 0.0
        self._task: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()
        self._loud_while_speaking = 0
        self._awaiting_notices = False
        self.greeting = f"Yes, {ctx.owner}?"

        ctx.bus.on("notice", self._on_notice)

    # -- helpers --------------------------------------------------------------
    @property
    def state(self):  # noqa: ANN201
        return self.ctx.state

    async def _on_notice(self, event) -> None:  # noqa: ANN001
        self.notices.add(
            Notice(
                text=event.get("text", ""),
                kind=event.get("kind", "message" if event.get("sender") else "system"),
                priority=event.get("priority", "normal"),
                sender=event.get("sender", ""),
                app=event.get("app", ""),
            )
        )
        if self.state.mode is Mode.ASLEEP and event.get("priority") == "high":
            await self.pause_point()

    async def say(self, text: str) -> None:
        if not self.state.may_speak:
            return
        if self.state.mode is not Mode.SPEAKING:
            self.state.to(Mode.SPEAKING, "speak")
        self.ctx.show("rose", text)
        await self.speech.say(text)

    def _listen_again(self) -> None:
        if self.state.mode is not Mode.MUTED:
            self.state.to(Mode.LISTENING, "follow-up")
            self.deadline = self.clock() + self.follow_up
            self.ctx.show("listening", "")

    # -- frames -----------------------------------------------------------------
    async def run(self) -> None:
        while True:
            frame = await self.frames.get()
            await self.on_frame(frame)

    async def on_frame(self, frame: np.ndarray) -> None:
        mode = self.state.mode
        if mode is Mode.SPEAKING and self.barge_in:
            # Talking over Rose: a quarter second of clear speech cuts her off.
            if rms(frame) >= max(self.seg.threshold() * 2.0, 0.02):
                self._loud_while_speaking += 1
            else:
                self._loud_while_speaking = 0
            if self._loud_while_speaking >= 8:
                self._loud_while_speaking = 0
                self.interrupt()
        elif mode is Mode.SPEAKING:
            return  # without barge-in, ignore the mic while she talks
        utterance = self.seg.feed(frame)
        if utterance is not None:
            self._spawn(self.handle(utterance))
        if (
            self.state.mode is Mode.LISTENING
            and not self.seg.active
            and not self._lock.locked()
            and self.clock() > self.deadline
            and not self.ctx.extras.get("dictation")
        ):
            self.state.to(Mode.ASLEEP, "follow-up over")
            self.ctx.show("asleep", "")
            self._spawn(self.pause_point())

    def _spawn(self, coro: Awaitable[None]) -> None:
        task = asyncio.ensure_future(coro)
        task.add_done_callback(_log_failure)

    def interrupt(self) -> None:
        """You talked over her: stop speaking and the answer behind it."""
        self.speech.stop()
        if self._task and not self._task.done():
            self._task.cancel()
        if self.state.mode is not Mode.MUTED:
            self.state.to(Mode.LISTENING, "barge-in")
            self.deadline = self.clock() + self.follow_up

    async def ask_aloud(self, action) -> None:  # noqa: ANN001
        """Guard approver: ask out loud. The answer comes back through command()."""
        if not self.state.may_speak:
            return None
        text = action.details.get("text") if action.kind == "send_message" else None
        if text is not None and not is_english(str(text)):
            # The message is in Hinglish: it stays on the screen, the voice stays English.
            line = f"Send the message on the screen to {action.details.get('to', 'them')}? Say allow or deny."
        else:
            line = f"Before I do it: {action.summary}. Say allow or deny."
        await self.speech.say(line)
        return None

    # -- utterances ---------------------------------------------------------------
    async def handle(self, audio: np.ndarray) -> None:
        mode = self.state.mode
        if mode is Mode.MUTED:
            await self._while_muted(audio)
            return
        if mode is Mode.ASLEEP:
            await self._while_asleep(audio)
            return
        if mode is Mode.THINKING:
            text = await self.quick_stt.transcribe(audio)
            said = normalize(text)
            if self.ctx.guard.pending and (said in ALLOW_WORDS or said in DENY_WORDS):
                # Rose is waiting on your Allow in the middle of a task.
                if self.voice_id and not self.voice_id.is_owner(audio):
                    return
                self.ctx.guard.answer(self.ctx.guard.pending[-1], said in ALLOW_WORDS)
            elif said in STOP_WORDS:
                self.interrupt()
            return
        text = await self.stt.transcribe(audio)
        if not text:
            return
        if self.voice_id and not self.voice_id.is_owner(audio):
            log.info("Ignored a voice that isn't yours")
            return
        woke, rest = split_wake(text, self.wake_word)
        await self.command(rest if woke and rest else text)

    async def _while_muted(self, audio: np.ndarray) -> None:
        # Only the local "wake up" check. The words are not kept or sent anywhere.
        text = await self.quick_stt.transcribe(audio)
        if not has_phrase(text, self.unmute_phrase):
            return
        if self.voice_id and not self.voice_id.is_owner(audio):
            return
        await self.unmute()

    async def unmute(self) -> None:
        self.state.unmute("wake up")
        self.ctx.show("listening", "")
        await self.say("I'm back. I can hear you and talk again.")
        self._listen_again()

    async def mute(self) -> None:
        self.speech.stop()
        if self._task and not self._task.done() and self._task is not asyncio.current_task():
            self._task.cancel()
        await self.speech.say(f"Muted. Say {self.unmute_phrase} when you need me.")
        self.state.mute("mute yourself")
        self.seg.reset()
        self.ctx.show("muted", "")

    async def _while_asleep(self, audio: np.ndarray) -> None:
        quick = await self.quick_stt.transcribe(audio)
        woke, rest = split_wake(quick, self.wake_word)
        if not woke:
            return
        if self.voice_id and not self.voice_id.is_owner(audio):
            log.info("Wake word in a voice that isn't yours; ignored")
            return
        if len(rest.split()) >= 2:
            # "Rose, open Firefox": get the command right with the better model.
            full = await self.stt.transcribe(audio)
            woke2, rest2 = split_wake(full, self.wake_word)
            self.state.to(Mode.LISTENING, "wake word")
            await self.command(rest2 if woke2 and rest2 else rest)
            return
        self.state.to(Mode.LISTENING, "wake word")
        self.deadline = self.clock() + self.follow_up
        await self.say(self.greeting)
        self._listen_again()

    # -- one thing you said -----------------------------------------------------------
    async def command(self, text: str) -> None:
        text = text.strip()
        if not text:
            self._listen_again()
            return
        said = normalize(text)
        self.ctx.show("you", text)

        if has_phrase(text, self.mute_phrase) or said in MUTE_EXTRA:
            await self.mute()
            return
        dictation = self.ctx.extras.get("dictation")
        if dictation is not None:
            if not is_english(text):
                await self.say("Sorry, I only type English.")
            else:
                await dictation(text)
            self._listen_again()
            return
        if said in STOP_WORDS:
            self.interrupt()
            return
        if said in SLEEP_WORDS:
            await self.say("Okay.")
            self.state.to(Mode.ASLEEP, "you said that's all")
            self.ctx.show("asleep", "")
            return
        if self.ctx.guard.pending and (said in ALLOW_WORDS or said in DENY_WORDS):
            self.ctx.guard.answer(self.ctx.guard.pending[-1], said in ALLOW_WORDS)
            await self.say("Allowed." if said in ALLOW_WORDS else "Okay, I won't.")
            self._listen_again()
            return
        if self._awaiting_notices:
            self._awaiting_notices = False
            if said in YES_WORDS:
                for line in self.notices.read_out():
                    await self.say(line)
                self._listen_again()
                return
        if not is_english(text):
            await self.say("Sorry, please say that in English.")
            self._listen_again()
            return

        async with self._lock:
            self._task = asyncio.current_task()
            self.state.to(Mode.THINKING, "question")
            self.ctx.show("thinking", "")
            try:
                reply = await self.conversation.ask(text, on_sentence=self._speak_sentence)
                if not reply and self._ran_tool_recently():
                    await self.say("Done.")
                await self._drain()
            except asyncio.CancelledError:
                return
            except BrainError as exc:
                await self.say(str(exc))
            except Exception:  # noqa: BLE001
                log.exception("Answer failed")
                await self.say("Something went wrong on my side. Please try again.")
            finally:
                self._task = None
            self._listen_again()

    def _ran_tool_recently(self) -> bool:
        hist = self.conversation.history
        return bool(hist) and any(m.role == "tool" for m in hist[-4:])

    async def _speak_sentence(self, sentence: str) -> None:
        if not self.state.may_speak:
            return
        if self.state.mode is not Mode.SPEAKING:
            self.state.to(Mode.SPEAKING, "answer")
        self.ctx.show("rose", sentence)
        await self.speech.say(sentence, wait=False)

    async def _drain(self) -> None:
        while self.speech.speaking or not self.speech._queue.empty():  # noqa: SLF001
            await asyncio.sleep(0.05)

    async def pause_point(self) -> None:
        """At a pause: high-priority notices first, then one line about messages."""
        if self.state.mode not in (Mode.ASLEEP, Mode.LISTENING):
            return
        for n in self.notices.take_high():
            await self.say(n.text)
        # During a focus session messages wait (reminders and questions still come).
        line = "" if self.ctx.extras.get("focus_until") else self.notices.offer_line()
        if line:
            await self.say(line)
            self._awaiting_notices = True
            self._listen_again()
        elif self.state.mode is Mode.SPEAKING:
            self.state.to(Mode.ASLEEP, "pause done")


def _log_failure(task: asyncio.Future) -> None:  # noqa: ANN001
    if task.cancelled():
        return
    exc = task.exception()
    if exc:
        log.error("Voice task failed", exc_info=exc)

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
* "No, I meant tomorrow" right after a request corrects it instead of
  starting over.
* Saying "Rose" across the room turns music down while she listens, and
  quiet, far-away speech is brought up before it's transcribed.
* Guest mode: a friend's voice gets music, weather and space facts, and
  nothing that touches your messages, files or accounts.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Awaitable, Callable

import re

import numpy as np

from ..brain.base import BrainError, Conversation
from ..core.context import Context
from ..core.english import is_english
from ..core.state import Mode
from ..core.tools import ToolView
from .notices import Notice, NoticeBoard
from .speaker import VoiceID
from .stt import Transcriber, has_phrase, normalize, split_wake
from .tts import SpeechOut
from .vad import Segmenter, normalise, rms

log = logging.getLogger("rose.voice")

STOP_WORDS = {"stop", "cancel", "never mind", "nevermind", "shut up", "quiet", "enough"}
SLEEP_WORDS = {"thats all", "that's all", "goodbye", "bye", "go to sleep", "thank you thats all", "nothing", "no thanks"}
YES_WORDS = {"yes", "yeah", "yep", "sure", "go ahead", "read them", "yes please", "ok", "okay", "please"}
ALLOW_WORDS = {"allow", "allow it", "yes allow", "yes allow it", "approve", "do it", "go ahead", "yes",
               "yes please", "send it", "yes send it", "sure"}
DENY_WORDS = {"deny", "deny it", "dont", "don't", "no", "no dont", "cancel it"}
MUTE_EXTRA = {"mute", "go silent", "be silent", "stop listening"}
CORRECTION = re.compile(r"^(no[, ]+|nah[, ]+)?(i meant|i mean|i said|actually|not that[, ]*|sorry[, ]+i meant|make that|"
                        r"change that to|instead)\b[ ,:]*", re.IGNORECASE)
CORRECTION_WINDOW = 30.0
GUEST_SYSTEM = ("You are Rose, a friendly voice assistant on {owner}'s laptop, talking to a guest{name}. Speak plain "
                "English in short sentences. You can only use the tools you're given. You can't see or do anything with "
                "{owner}'s messages, files, accounts or settings, and you say so kindly if asked.")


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
        self.far_field = bool(v.get("far_field", True))
        if self.far_field:
            self.seg.min_level = min(self.seg.min_level, 0.004)
        self.duck_to = int(v.get("duck_music_to", 0) or 0)
        self._ducked_from: int | None = None
        self.last_request = ""
        self.last_request_at = -1e9
        self._guest_chat: Conversation | None = None
        # Questions asked aloud by ask_aloud that still wait for allow or deny.
        self._asking: set[str] = set()
        ctx.guard.closed_listeners.append(self._question_closed)

        ctx.bus.on("notice", self._on_notice)
        ctx.bus.on("stop", self._on_stop)
        ctx.bus.on("offer.answer", self._on_offer_answer)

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

    async def _on_stop(self, event) -> None:  # noqa: ANN001
        if self.state.mode in (Mode.SPEAKING, Mode.THINKING):
            self.interrupt()

    async def _on_offer_answer(self, event) -> None:  # noqa: ANN001
        # A gesture can only take up Rose's own offer to read messages, never an Allow.
        if self._awaiting_notices and event.get("yes"):
            self._awaiting_notices = False
            for line in self.notices.read_out():
                await self.say(line)
            self._listen_again()

    # -- music ducking ------------------------------------------------------------
    async def _duck(self) -> None:
        d = self.ctx.desktop
        if not self.duck_to or d is None or self._ducked_from is not None or not hasattr(d, "volume_now"):
            return
        try:
            from ..desktop.extras import volume_number

            now = volume_number(await d.volume_now())
            if now is not None and now > self.duck_to:
                self._ducked_from = now
                await d.set_volume(self.duck_to)
        except Exception:  # noqa: BLE001
            log.debug("Ducking failed", exc_info=True)

    async def _unduck(self) -> None:
        if self._ducked_from is None or self.ctx.desktop is None:
            return
        level, self._ducked_from = self._ducked_from, None
        try:
            await self.ctx.desktop.set_volume(level)
        except Exception:  # noqa: BLE001
            log.debug("Restoring volume failed", exc_info=True)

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
        # Skills that listen to raw sound (claps, doorbells) get each frame first.
        # They only see sound levels on this laptop; nothing is saved or sent.
        for tap in tuple(self.ctx.extras.get("audio_taps", ())):
            try:
                tap(frame)
            except Exception:  # noqa: BLE001
                log.exception("A sound listener failed")
        mode = self.state.mode
        if mode is Mode.SPEAKING and self.barge_in:
            # Talking over Rose: a quarter second of clear speech cuts her off.
            if rms(frame) >= max(self.seg.threshold() * 2.0, 0.02):
                self._loud_while_speaking += 1
            else:
                self._loud_while_speaking = 0
            if self._loud_while_speaking >= 8:
                self._loud_while_speaking = 0
                if self._asking_open():
                    # Talking over the Allow question is the answer, not a stop:
                    # cut the question short and listen, but keep the task alive.
                    self.speech.stop()
                    self._listen_for_answer()
                else:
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
            and not self._asking_open()
            and self.clock() > self.deadline
            and not self.ctx.extras.get("dictation")
        ):
            self.state.to(Mode.ASLEEP, "follow-up over")
            self.ctx.show("asleep", "")
            self._spawn(self._unduck())
            self._spawn(self.pause_point())

    def _spawn(self, coro: Awaitable[None]) -> None:
        task = asyncio.ensure_future(coro)
        task.add_done_callback(_log_failure)

    def interrupt(self) -> None:
        """You talked over her: stop speaking and the answer behind it."""
        self.speech.stop()
        if self._task and not self._task.done():
            self._task.cancel()
        self.ctx.bus.emit_soon("speech.stopped")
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
            first = str(action.summary).strip().splitlines()[0] if str(action.summary).strip() else "this"
            line = f"Before I do it: {first.rstrip(':.')}. The details are on the screen. Say allow or deny."
        self._asking.add(action.id)
        await self.speech.say(line)
        if action.id in self.ctx.guard.pending:
            # The answer is spoken: hear it even if an answer sentence left Rose
            # in SPEAKING (barge-in would cancel the task, no barge-in ignores the mic).
            self._listen_for_answer()
        else:
            self._asking.discard(action.id)  # answered elsewhere while she was asking
        return None

    def _spoken_question(self) -> str | None:
        """The oldest open question Rose asked out loud (the notch also answers the oldest).

        A spoken yes/no answers only a question that was asked aloud: questions shown
        only on the phone, the web page or the notch (or asked while Rose may not speak)
        are not answered by a "yes" meant for something else, such as the notices offer."""
        return next((a for a in self.ctx.guard.pending if a in self._asking), None)

    def _asking_open(self) -> bool:
        pending = self.ctx.guard.pending
        return any(a in pending for a in self._asking)

    def _listen_for_answer(self) -> None:
        if self.state.mode in (Mode.MUTED, Mode.LISTENING):
            return
        self.state.to(Mode.LISTENING, "approval question")
        self.deadline = self.clock() + self.follow_up
        self.ctx.show("listening", "")

    def _back_to_work(self) -> None:
        """After the Allow question closes mid-task, Rose is working again, not listening."""
        if self._working() and self.state.mode is Mode.LISTENING and not self.speech.speaking:
            self.state.to(Mode.THINKING, "approval answered")
            self.ctx.show("thinking", "")

    def _working(self) -> bool:
        """A request is still running (and isn't being cancelled by a stop)."""
        t = self._task
        return t is not None and not t.done() and not t.cancelling()

    def _question_closed(self, action_id: str) -> None:
        if action_id in self._asking:
            self._asking.discard(action_id)
            self._back_to_work()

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
            asked = self._spoken_question()
            if asked and (said in ALLOW_WORDS or said in DENY_WORDS):
                # Rose asked out loud for your Allow in the middle of a task.
                if self.voice_id and not self.voice_id.is_owner(audio):
                    return
                self.ctx.guard.answer(asked, said in ALLOW_WORDS)
            elif said in STOP_WORDS:
                self.interrupt()
            return
        if self.far_field:
            audio = normalise(audio)
        text = await self.stt.transcribe(audio)
        if not text:
            return
        woke, rest = split_wake(text, self.wake_word)
        if self.voice_id and not self.voice_id.is_owner(audio):
            if self.ctx.extras.get("guest_mode"):
                await self.guest_command(rest if woke and rest else text, self.voice_id.identify(audio))
            else:
                log.info("Ignored a voice that isn't yours")
            return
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
        await self._unduck()
        self.seg.reset()
        self.ctx.show("muted", "")

    async def _while_asleep(self, audio: np.ndarray) -> None:
        if self.far_field:
            audio = normalise(audio)
        quick = await self.quick_stt.transcribe(audio)
        woke, rest = split_wake(quick, self.wake_word)
        if not woke:
            return
        if self.voice_id and not self.voice_id.is_owner(audio):
            if self.ctx.extras.get("guest_mode"):
                full = await self.stt.transcribe(audio)
                woke2, rest2 = split_wake(full, self.wake_word)
                name = self.voice_id.identify(audio)
                if woke2 and rest2:
                    await self.guest_command(rest2, name)
                else:
                    self.state.to(Mode.LISTENING, "guest wake word")
                    await self.say(f"Hi{' ' + name.title() if name else ''}, what can I do?")
                    self._listen_again()
                return
            log.info("Wake word in a voice that isn't yours; ignored")
            return
        await self._duck()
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

    async def wake_by_signal(self, why: str = "signal") -> bool:
        """Wake Rose without the wake word (a double clap). What you say next
        still has to be in your voice, as with the wake word."""
        if self.state.mode is not Mode.ASLEEP:
            return False
        await self._duck()
        self.state.to(Mode.LISTENING, why)
        self.deadline = self.clock() + self.follow_up
        self.ctx.show("listening", "")
        await self.say("Yes?")
        self._listen_again()
        return True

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
            await self._unduck()
            self.state.to(Mode.ASLEEP, "you said that's all")
            self.ctx.show("asleep", "")
            return
        asked = self._spoken_question()
        if asked and (said in ALLOW_WORDS or said in DENY_WORDS):
            self.ctx.guard.answer(asked, said in ALLOW_WORDS)
            await self.say("Allowed." if said in ALLOW_WORDS else "Okay, I won't.")
            if self._working():
                # The request that asked is still running: back to work, not a new conversation turn.
                if self.state.mode is Mode.SPEAKING and not self.speech.speaking:
                    self.state.to(Mode.THINKING, "approval answered")
            else:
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
        # Skills that react to exact phrases (the emergency phrase) hear the owner's commands.
        await self.ctx.bus.emit("voice.command", source="voice", text=text)
        egg = self.ctx.extras.get("easter_egg_match")
        if egg and self.ctx.settings.get("eggs", "enabled"):
            line = egg(text)
            if line:
                await self.say(line)
                self._listen_again()
                return
        text = self.apply_correction(text)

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

    def apply_correction(self, text: str) -> str:
        """Turn "no, I meant Friday" into a fix of the request just before it."""
        now = self.clock()
        m = CORRECTION.match(text.strip())
        if m and self.last_request and now - self.last_request_at <= CORRECTION_WINDOW:
            fix = text.strip()[m.end():].strip()
            if fix:
                text = (f'Correction to my last request ("{self.last_request}"): {fix}. If you already did '
                        "something for the last request that this changes, put it right first.")
                self.last_request_at = now
                return text
        self.last_request, self.last_request_at = text, now
        return text

    async def guest_command(self, text: str, name: str = "") -> None:
        """A guest's request: English only, and only the guest tools exist."""
        text = text.strip()
        if not text:
            return
        self.ctx.show("you", f"(guest) {text}")
        if normalize(text) in STOP_WORDS:
            self.interrupt()
            return
        if not is_english(text):
            await self.say("Sorry, please say that in English.")
            self._listen_again()
            return
        if self._guest_chat is None:
            allowed = {str(t) for t in self.ctx.settings.get("voice", "guest_tools")}
            self._guest_chat = Conversation(
                self.conversation.brain, ToolView(self.ctx.tools, allowed),  # type: ignore[arg-type]
                GUEST_SYSTEM.format(owner=self.ctx.owner, name=f" called {name.title()}" if name else ""))
        async with self._lock:
            self._task = asyncio.current_task()
            self.state.to(Mode.THINKING, "guest question")
            try:
                await self._guest_chat.ask(text, on_sentence=self._speak_sentence)
                await self._drain()
            except asyncio.CancelledError:
                return
            except Exception:  # noqa: BLE001
                log.exception("Guest answer failed")
                await self.say("Sorry, I couldn't do that.")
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

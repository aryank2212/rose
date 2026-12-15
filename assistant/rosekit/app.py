"""Puts Rose together and runs her.

Start-up is quick on purpose: the microphone, the notch and the messaging
server start at once, while the speech models load in the background. Until
they're ready Rose still hears the wake word with the small model and speaks
with the system voice.
"""

from __future__ import annotations

import asyncio
import logging
import signal
from dataclasses import dataclass, field
from typing import Any

from .brain import BrainError, Conversation, make_brain, system_prompt
from .brain.base import Brain
from .core import paths
from .core.context import Context
from .core.english import TRANSLATE_PROMPT
from .core.settings import Settings
from .core.skills import SkillManager

log = logging.getLogger("rose")


class NoBrain(Brain):
    """Stands in when no brain is set up, so Rose can explain instead of crashing."""

    name = "none"

    def __init__(self, why: str) -> None:
        self.why = why

    async def stream(self, system, history, tools):  # noqa: ANN001, ANN201
        raise BrainError(self.why)
        yield  # pragma: no cover

    async def complete(self, prompt: str, system: str = "") -> str:
        raise BrainError(self.why)


def build_brain(settings: Settings) -> Brain:
    try:
        brain = make_brain(settings)
    except BrainError as exc:
        return NoBrain(str(exc))
    except Exception as exc:  # noqa: BLE001 - e.g. the brain's library is missing
        return NoBrain(f"My brain couldn't start: {exc}")
    if settings.get("brain", "provider") == "gemini" and not settings.secret("GEMINI_API_KEY"):
        return NoBrain("I don't have a Gemini key yet. Add it in Rose's settings, or switch the brain to Ollama.")
    return brain


@dataclass
class Rose:
    settings: Settings
    ctx: Context = field(init=False)
    skills: SkillManager = field(init=False)
    voice: Any = None
    notch: Any = None
    runners: list[Any] = field(default_factory=list)
    tasks: list[asyncio.Task] = field(default_factory=list)

    def __post_init__(self) -> None:
        paths.ensure_dirs()
        self.ctx = Context(settings=self.settings)
        self.ctx.brain = build_brain(self.settings)
        self.skills = SkillManager(self.ctx, paths.skills_dir())
        self.ctx.extras["skills_failed"] = self.skills.failed
        self.ctx.extras["skill_manager"] = self.skills
        self.text_chat = Conversation(self.ctx.brain, self.ctx.tools, system_prompt(self.ctx.owner))
        self._text_lock = asyncio.Lock()

    # -- parts ----------------------------------------------------------------
    def _desktop(self) -> None:
        from .desktop import make_desktop

        try:
            self.ctx.desktop = make_desktop(self.settings.get("desktop", "backend"))
        except Exception as exc:  # noqa: BLE001
            log.warning("Desktop control is off: %s", exc)

    async def _messaging(self) -> None:
        from .messaging import server
        from .messaging.bridge import Bridge, pairing_code
        from .messaging.hub import MessagingHub
        from .messaging.instagram import InstagramClient
        from .messaging.store import Store
        from .messaging.whatsapp import GowaClient

        s = self.settings
        m = s["messaging"]
        gowa = GowaClient(m["gowa_url"], s.secret("GOWA_USER"), s.secret("GOWA_PASSWORD"))
        instagram = None
        if m["instagram_enabled"] and s.secret("INSTAGRAM_ACCESS_TOKEN"):
            instagram = InstagramClient(s.secret("INSTAGRAM_ACCESS_TOKEN"), m["instagram_api_version"])
        bridge = Bridge(pairing_code()) if m["whatsapp_web_backup"] else None
        hub = MessagingHub(self.ctx, Store(), gowa, instagram, bridge)
        self.ctx.messaging = hub
        hub.start()
        try:
            runner = await server.start(
                hub, int(m["bridge_port"]),
                ig_app_secret=s.secret("INSTAGRAM_APP_SECRET"),
                ig_verify_token=s.secret("INSTAGRAM_VERIFY_TOKEN"),
                gowa_secret=s.secret("GOWA_WEBHOOK_SECRET"),
            )
            self.runners.append(runner)
        except OSError as exc:
            log.warning("Messaging server couldn't start on port %s: %s", m["bridge_port"], exc)
        if instagram is not None:
            self.tasks.append(asyncio.get_running_loop().create_task(self._sync_instagram()))

    async def _sync_instagram(self) -> None:
        try:
            n = await self.ctx.messaging.sync_instagram_contacts()
            log.info("Remembered %d Instagram people", n)
        except Exception as exc:  # noqa: BLE001
            log.warning("Instagram contacts: %s", exc)

    def _notch(self, loop: asyncio.AbstractEventLoop) -> None:
        from .ui.notch import Notch

        notch = Notch(loop, self.ctx.guard.answer)
        if notch.start():
            self.notch = notch
            self.ctx.set_screen(notch.show)
            self.ctx.guard.add_approver(notch.approver)
            self.ctx.guard.closed_listeners.append(lambda aid: notch.show("ask_closed", aid))
            # Rose's face follows her state, whoever changed it.
            self.ctx.state.subscribe(lambda change: notch.show(change.after.value, ""))
            self.ctx.extras["tk_call"] = notch.call
        else:
            self.ctx.set_screen(notch.show)  # prints to the terminal instead

    async def _voice(self) -> None:
        from .voice.audio import Microphone, SoundPlayer
        from .voice.loop import VoiceLoop
        from .voice.notices import NoticeBoard
        from .voice.speaker import VoiceID
        from .voice.stt import WhisperTranscriber
        from .voice.tts import PiperSynth, SpeechOut

        s = self.settings
        v = s["voice"]
        mic = Microphone(v["mic_device"])
        quick = WhisperTranscriber("tiny.en")
        main = WhisperTranscriber(v["stt_model"])

        async def translate(text: str) -> str:
            return await self.ctx.brain.complete(TRANSLATE_PROMPT + text)

        async def problem(kind: str, detail: str) -> None:
            self.ctx.activity.record("voice_problem", f"{kind}: {detail}")
            self.ctx.show("mode", f"Voice: {detail}")

        speech = SpeechOut(
            PiperSynth(v["tts_voice"]), SoundPlayer(v["speaker_device"]),
            fallback_after=float(v["silence_fallback_seconds"]), translate=translate, on_problem=problem,
            allowed=lambda: self.ctx.state.may_speak,
        )
        voice_id = VoiceID(float(v["speaker_threshold"])) if v["speaker_check"] else None
        conversation = Conversation(self.ctx.brain, self.ctx.tools, system_prompt(self.ctx.owner))
        notices = NoticeBoard([str(x) for x in s.get("messaging", "important_contacts")])
        loop = VoiceLoop(self.ctx, mic.frames, quick, main, speech, conversation, notices, voice_id)
        self.voice = loop
        self.ctx.extras["voice_loop"] = loop
        self.conversation = conversation
        self.ctx.set_voice(loop.say)
        self.ctx.guard.add_approver(loop.ask_aloud)
        speech.start()
        mic.start()
        self.mic = mic
        self.tasks.append(asyncio.get_running_loop().create_task(loop.run()))

        # Load the models in the background (fast start).
        async def warm() -> None:
            await asyncio.to_thread(quick.load)
            self.ctx.show("mode", "Ready")
            await asyncio.to_thread(main.load)
            try:
                await asyncio.to_thread(speech.synth.load)
                await speech.preload(f"Yes, {self.ctx.owner}?", "Okay.", "Done.")
            except Exception as exc:  # noqa: BLE001
                await problem("voice", f"Main voice not ready ({exc}); using the system voice.")
            if voice_id is not None and not voice_id.enrolled:
                self.ctx.show("mode", "Tip: run 'rose enroll' so Rose only obeys your voice.")

        self.tasks.append(asyncio.get_running_loop().create_task(warm()))

    async def ask_text(self, text: str, source: str = "text") -> str:
        """Typed questions (from the phone, or ``rose ask``) share Rose's tools."""
        async with self._text_lock:
            self.text_chat.brain = self.ctx.brain
            try:
                return await self.text_chat.ask(text)
            except BrainError as exc:
                return str(exc)

    async def _watch_settings(self) -> None:
        provider = (self.settings.get("brain", "provider"), self.settings.get("brain", "gemini_model"),
                    self.settings.get("brain", "ollama_model"), self.settings.secret("GEMINI_API_KEY"))
        while True:
            await asyncio.sleep(2)
            try:
                if not self.settings.reload():
                    continue
            except Exception as exc:  # noqa: BLE001 - a typo in the file must not stop Rose
                self.ctx.show("mode", f"Settings not reloaded: {exc}")
                continue
            now = (self.settings.get("brain", "provider"), self.settings.get("brain", "gemini_model"),
                   self.settings.get("brain", "ollama_model"), self.settings.secret("GEMINI_API_KEY"))
            if now != provider:
                provider = now
                self.ctx.brain = build_brain(self.settings)
                if self.voice is not None:
                    self.conversation.brain = self.ctx.brain
            self.ctx.activity.record("settings", "Settings reloaded")

    # -- run ------------------------------------------------------------------------
    async def start(self, voice: bool = True, ui: bool = True) -> None:
        loop = asyncio.get_running_loop()
        self.settings.reload()  # remember the file's time
        if ui:
            self._notch(loop)
        else:
            self.ctx.set_screen(lambda kind, text: print(f"[{kind}] {text}", flush=True)
                                if kind in ("rose", "you", "draft", "mode", "auto-sent") else None)
        self._desktop()
        await self._messaging()
        self.ctx.extras["ask_text"] = self.ask_text
        if voice:
            try:
                await self._voice()
            except Exception as exc:  # noqa: BLE001
                log.error("Voice couldn't start: %s", exc)
                self.ctx.show("mode", f"Voice is off: {exc}")
        await self._pages()

        def personality(event) -> None:  # noqa: ANN001
            for chat in (self.text_chat, getattr(self, "conversation", None)):
                if chat is not None:
                    chat.system = system_prompt(self.ctx.owner, event.get("prompt", ""))

        self.ctx.bus.on("personality.changed", personality)
        await self.skills.load_builtin()
        self.skills.start_watching()
        self.ctx.bus.emit_soon("rose.started", source="app")
        self.tasks.append(loop.create_task(self._watch_settings()))
        self.tasks.append(loop.create_task(self._first_check()))
        self.ctx.activity.record("start", "Rose started")

    async def _pages(self) -> None:
        from .core.pages import get_pages

        pages = get_pages(self.ctx)
        try:
            await pages.start(phone=bool(self.settings.get("owner_only", "phone_hud")))
        except OSError as exc:
            log.warning("Rose's pages couldn't start on port %s: %s", pages.port, exc)
            self.ctx.show("mode", f"Rose's pages couldn't use port {pages.port}. Change [pages] port in settings.")

    async def _first_check(self) -> None:
        from .skills.selfcheck import run_checks

        await asyncio.sleep(8)
        checks = await run_checks(self.ctx)
        bad = [c for c in checks if not c.ok]
        if bad:
            self.ctx.show("mode", f"{len(bad)} checks need attention. Say: Rose, self check.")

    async def stop(self) -> None:
        pages = self.ctx.extras.get("pages")
        if pages:
            await pages.stop()
        for t in self.tasks:
            t.cancel()
        for name in list(self.skills.skills):
            await self.skills.remove(name)
        for r in self.runners:
            await r.cleanup()
        if getattr(self, "mic", None):
            self.mic.stop()


async def run(voice: bool = True, ui: bool = True) -> None:
    settings = Settings.load()
    rose = Rose(settings)
    await rose.start(voice=voice, ui=ui)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except (NotImplementedError, RuntimeError):  # Windows
            pass
    print(f"Rose is running. Say \"{settings.get('voice', 'wake_word').capitalize()}\" to talk. Ctrl+C to stop.")
    try:
        await stop.wait()
    finally:
        await rose.stop()

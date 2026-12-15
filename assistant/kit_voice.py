"""The feature kit's voice features, inside Rose's own audio (Rose 1.1).

The first Rose had her own voice loop; the kit's skills reached it through ``ctx.extras["voice_loop"]``,
``ctx.extras["audio_taps"]``, "voice.command" events and "speech.stopped" events. Rose 1.x hears and speaks the
CLOVE way (base.on_mic, the wake gate, the voice check, turn-taking, the brain's own voice), so this file connects
the two without changing how Rose listens:

* sound listeners (clap wake, sound sense) get Rose's microphone frames: 16 kHz mono int16 from base.on_mic,
  turned into the float frames the kit expects. The audio thread only puts bytes in a small queue (dropped when
  full) and the listeners run on Rose's event loop, so they can never hold up her hearing. Nothing reaches them
  while Rose is deaf (muted, not observing) or while her own voice is on the speakers;
* ``wake_by_signal`` (a double clap) wakes Rose the way her own wake word does: the wake window opens and the wake
  sound plays. It never unmutes her, and what is said next still has to pass her voice check;
* read aloud: Rose's own voice reads each part word for word (the brain is asked to read it exactly, as CLOVE's
  study reader does), and when he talks over her (CLOVE's turn-taking) or presses stop, the kit hears
  "speech.stopped" and the reading stops;
* his finished spoken requests reach the kit as "voice.command" events (the emergency phrase), easter-egg phrases
  get their line through a note to the brain, and guest mode lets another voice in with only safe tools;
* captions go to Rose's window as a one-line banner, English only;
* the kit's "voice is off" checks see Rose's real voice state.

Where Rose (CLOVE) already does a feature her own way, hers stays in charge and the kit's copy is hidden from
kit_find (KIT_HIDDEN_TOOLS): dictation, and voice profiles (Rose's voice check knows one voice, his).
Interrupting her, correcting a request ("no, I meant Firefox"), hearing from across the room and music on the
speakers are CLOVE's: turn-taking, the brain, the adaptive noise gate and media_aware (which never changes the
music's volume, on purpose). The kit adds nothing to those.
"""
from __future__ import annotations

import asyncio
import json
import logging
import queue
import threading
import time
from typing import Any

import numpy as np

log = logging.getLogger("rose.kit.voice")

# Kit tools that Rose already does her own way: hidden from kit_find, and kit_run points to Rose's own tool.
KIT_HIDDEN_TOOLS: dict[str, str] = {
    "start_dictation": "dictate",        # dictate.py: local Whisper types what he says, "Rose, ..." hands back
    "known_voices": "voice_lock",        # voicegate.py: Rose knows one voice, his
    "forget_voice": "voice_lock",
}

QUEUE_FRAMES = 96             # ~3 s of 32 ms mic chunks; older sound is dropped rather than queued up
SAID_SETTLE_S = 1.5           # his words count as finished after this long with no new words
GUEST_IDLE_S = 120.0          # a guest's turn ends after this long without the guest's voice
READ_START_S = 12.0           # how long a read waits for Rose to start speaking it
READ_MAX_S = 180.0            # the longest one part may take to read
QUIET_HOLD_S = 0.6            # Rose's voice comes in pieces: this long without sound means she has finished
# Rose's own tools a guest may use; kit tools come from the kit's voice.guest_tools setting.
GUEST_ROSE_TOOLS = {"volume", "media", "play_spotify", "play_youtube", "kit_find", "kit_run"}


def hidden_reply(name: str) -> str:
    own = KIT_HIDDEN_TOOLS.get(name, "")
    return (f"error: {name} is done by Rose's own {own} tool here; call {own} instead." if own
            else f"error: the kit has no tool called {name}; use kit_find first")


def _kit(a) -> Any:   # noqa: ANN001
    return getattr(getattr(a, "kit", None), "voice", None)


def voice_on(a) -> bool:   # noqa: ANN001
    """Rose's real voice state: a microphone and a speaker, not muted or silenced, and a brain to talk to (which
    may still be connecting at start-up)."""
    if getattr(a, "mic", None) is None or getattr(a, "speaker", None) is None:
        return False
    if getattr(a, "muted", False) or getattr(a, "silent", False):
        return False
    return bool(getattr(a, "active", "") or getattr(a, "switching", "") or getattr(a, "brains", None))


class RoseVoiceID:
    """What the kit's guest mode needs from a voice check, answered by Rose's own (voicegate.py). Rose knows one
    voiceprint, his, so there are no named voices."""

    others: dict = {}

    @staticmethod
    def _gate():   # noqa: ANN205
        import voicegate
        return voicegate.gate

    @property
    def enrolled(self) -> bool:
        try:
            return bool(self._gate().active())
        except Exception:  # noqa: BLE001
            return False

    def is_owner(self, audio: np.ndarray) -> bool:
        try:
            pcm = (np.clip(np.asarray(audio, dtype=np.float32), -1, 1) * 32767).astype(np.int16).tobytes()
            import voicegate
            return voicegate.allow(pcm, False, True) == "owner"
        except Exception:  # noqa: BLE001
            return True

    def identify(self, audio: np.ndarray) -> str:   # noqa: ARG002
        return ""

    def forget(self, name: str) -> bool:   # noqa: ARG002
        return False


class RoseVoiceLoop:
    """Stands where the first Rose's VoiceLoop stood in ``ctx.extras["voice_loop"]``."""

    stt = None                # captions load their own English-only Whisper

    def __init__(self, kv: "KitVoice") -> None:
        self.kv = kv
        self.voice_id = RoseVoiceID()

    async def wake_by_signal(self, why: str = "signal") -> bool:
        return self.kv.wake(why)


class KitVoice:
    def __init__(self, a) -> None:   # noqa: ANN001
        self.a = a
        self.ctx = None
        self.loop: asyncio.AbstractEventLoop | None = None
        self.frames: queue.Queue[bytes] = queue.Queue(maxsize=QUEUE_FRAMES)
        self.dropped = 0
        self.fed = 0
        self.listening = False            # a sound listener is switched on (set on the loop, read by the audio thread)
        self._scheduled = False
        self._lock = threading.Lock()
        self.reading = 0                  # read-aloud parts being spoken now
        self._stopped_at = 0.0
        self._said_timer: asyncio.TimerHandle | None = None
        self._said_last = ""
        self._egg_for = ""
        self.guest_since = 0.0
        self.guest_last = 0.0
        self._upkeep_task: asyncio.Task | None = None

    # ---- start ----------------------------------------------------------------------------------------
    def attach(self, ctx) -> None:   # noqa: ANN001
        """Called by kit_host.start once the kit's Context exists, before its skills load."""
        self.ctx = ctx
        try:
            self.loop = asyncio.get_running_loop()
        except RuntimeError:
            self.loop = getattr(self.a, "loop", None)
        if getattr(self.a, "mic", None) is not None:      # no microphone (typed only): no voice loop for the kit
            ctx.extras["voice_loop"] = RoseVoiceLoop(self)
        ctx.extras["voice_ok"] = lambda: voice_on(self.a)
        ctx.extras["say_exact"] = self.say_exact
        ctx.extras.setdefault("audio_taps", [])
        show = getattr(ctx, "_show", None)

        def screen(kind: str, text: str) -> None:
            if kind == "captions":
                self.caption(text)
            elif show is not None:
                show(kind, text)
        ctx.set_screen(screen)
        ctx.bus.on("stop", self._on_stop)
        self._hook_speaker()

    async def loaded(self, skills) -> None:   # noqa: ANN001
        """Called by kit_host.start after the kit's skills loaded."""
        cap = getattr(skills, "skills", {}).get("captions")
        if cap is not None:
            # English only: the captions hear English and write English; speech in other languages is not shown.
            from rosekit.skills.captions import english_stt
            try:
                self.ctx.settings.set("captions", "translate", False)
            except Exception:  # noqa: BLE001
                pass
            cap.make_stt = lambda: english_stt(self.ctx)
        self.upkeep()
        if self.loop is not None and self._upkeep_task is None:
            self._upkeep_task = self.loop.create_task(self._upkeep())

    def detach(self) -> None:
        if self._upkeep_task is not None:
            self._upkeep_task.cancel()
            self._upkeep_task = None
        self.listening = False

    async def _upkeep(self) -> None:
        while True:
            await asyncio.sleep(1.0)
            try:
                self.upkeep()
            except Exception:  # noqa: BLE001
                log.debug("kit voice upkeep failed", exc_info=True)

    def upkeep(self) -> None:
        """Once a second: is any sound listener switched on, the guest turn over, the voice check hooked?"""
        self.listening = any(bool(getattr(getattr(t, "__self__", None), "on", True))
                             for t in tuple(self.ctx.extras.get("audio_taps", ()))) if self.ctx else False
        if self.guest_since and not self.guest_now():
            self._end_guest()
        self._hook_turns()
        self._hook_speaker()

    # ---- the microphone (audio thread) ----------------------------------------------------------------
    def feed(self, data: bytes, skip: bool = False) -> None:
        """base.on_mic, for every mic chunk. Never blocks: no listener on, deaf, or Rose's own voice -> nothing."""
        if skip or not self.listening or self.loop is None:
            return
        try:
            self.frames.put_nowait(data)
        except queue.Full:
            self.dropped += 1
            return
        with self._lock:
            if self._scheduled:
                return
            self._scheduled = True
        try:
            self.loop.call_soon_threadsafe(self._drain)
        except RuntimeError:                  # the loop is closed: Rose is stopping
            with self._lock:
                self._scheduled = False

    def _drain(self) -> None:
        """Rose's event loop: hand the queued sound to the kit's listeners."""
        with self._lock:
            self._scheduled = False
        taps = tuple(self.ctx.extras.get("audio_taps", ())) if self.ctx else ()
        while True:
            try:
                data = self.frames.get_nowait()
            except queue.Empty:
                return
            if not taps:
                continue
            frame = np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768.0
            self.fed += 1
            for tap in taps:
                try:
                    tap(frame)
                except Exception:  # noqa: BLE001
                    log.exception("a kit sound listener failed")

    # ---- waking (clap) ----------------------------------------------------------------------------------
    def wake(self, why: str = "signal") -> bool:
        """Wake Rose as her wake word does. Never unmutes her; False when she was already awake."""
        a = self.a
        gate = getattr(a, "wake", None)
        if getattr(a, "muted", False) or gate is None or not getattr(gate, "enabled", False):
            return False
        try:
            if gate.awake():
                return False
            gate.wake(why)
        except Exception:  # noqa: BLE001
            log.exception("waking by %s failed", why)
            return False
        try:
            import sounds
            sounds.play(a, "wake")
        except Exception:  # noqa: BLE001
            pass
        log.info("awake (%s, from the feature kit)", why)
        return True

    # ---- speaking: read aloud, and stopping when he talks over her ------------------------------------------
    def _hook_speaker(self) -> None:
        """Every way Rose stops talking (he talks over her, the stop button, silence) clears her speaker: the kit
        hears that as "speech.stopped" while it is reading."""
        sp = getattr(self.a, "speaker", None)
        if sp is None or getattr(sp, "_kit_voice", None) is self:
            return
        clear = sp.clear

        def cleared(*args, **kwargs):   # noqa: ANN002, ANN003, ANN202
            out = clear(*args, **kwargs)
            if self.reading:
                self._stopped_at = time.monotonic()
                if self.loop is not None:
                    try:
                        self.loop.call_soon_threadsafe(self._emit_stopped)
                    except RuntimeError:
                        pass
            return out
        sp.clear = cleared
        sp._kit_voice = self

    def _emit_stopped(self) -> None:
        if self.ctx is not None:
            self.ctx.bus.emit_soon("speech.stopped", source="rose")

    async def _on_stop(self, _event) -> None:   # noqa: ANN001
        """A kit "stop" (a gesture): stop Rose talking, as the stop button does."""
        stop = getattr(self.a, "stop_speaking", None)
        if stop is not None and self._speaking():
            stop()

    def _speaking(self) -> bool:
        try:
            return bool(self.a.speaking())
        except Exception:  # noqa: BLE001
            return False

    def may_speak(self) -> bool:
        a = self.a
        return (voice_on(a) and bool(getattr(a, "connected", False))
                and getattr(a, "mode", "off") not in ("dnd", "sleep"))

    async def say_exact(self, text: str) -> bool:
        """Rose reads one part aloud, word for word, in her own voice. Returns True when she read it to the end,
        False when she can't speak now or was stopped (he talked over her, pressed stop)."""
        from rosekit.core.english import is_english
        text = " ".join(str(text or "").split())
        if not text:
            return True
        if not is_english(text):
            return True                       # her voice speaks English only: the part is skipped
        if not self.may_speak():
            return False
        self.reading += 1
        try:
            await self._quiet(20.0)           # never over her own answer
            asked = time.monotonic()
            await self.a.notify("[System note from Rose's feature kit: reading aloud] Read this aloud exactly as "
                                "written, word for word, then stop. Add nothing before or after it and call no "
                                f"tools: {text[:1500]}")
            while not self._speaking():
                if time.monotonic() - asked > READ_START_S or self._stopped_at > asked:
                    return False
                await asyncio.sleep(0.1)
            await self._quiet(READ_MAX_S)
            return self._stopped_at <= asked
        finally:
            self.reading -= 1

    async def _quiet(self, cap: float) -> None:
        """Wait until Rose has been silent for QUIET_HOLD_S (her voice comes in pieces), at most `cap` seconds."""
        end, since, hold = time.monotonic() + cap, None, QUIET_HOLD_S
        while time.monotonic() < end:
            if self._speaking():
                since = None
            else:
                since = since or time.monotonic()
                if time.monotonic() - since >= hold:
                    return
            await asyncio.sleep(0.05)

    # ---- captions ------------------------------------------------------------------------------------
    def caption(self, text: str) -> None:
        """A live caption: one line in Rose's window (the banner), cleared with an empty caption."""
        text = " ".join(str(text or "").split())
        try:
            self.a.ui.send(type="notice", text=f"Captions: {text[:200]}" if text else "")
        except Exception:  # noqa: BLE001
            pass

    # ---- what he says -----------------------------------------------------------------------------------
    def heard(self, text: str, typed: bool = False) -> bool:
        """base.user_said, with everything he has said in this request so far. Returns True while a guest is the
        one speaking (base then doesn't take the words as his yes, or as a brain switch)."""
        if typed:
            self._end_guest()                 # typed in the window: that's him
        if self.ctx is None or self.loop is None:
            return self.guest_now()
        guest = self.guest_now()
        if not typed:
            self._egg(text, guest)
            try:
                self.loop.call_soon_threadsafe(self._arm)
            except RuntimeError:
                pass
        return guest

    def _arm(self) -> None:
        if self._said_timer is not None:
            self._said_timer.cancel()
        self._said_timer = self.loop.call_later(SAID_SETTLE_S, self._said)

    def _said(self) -> None:
        """His spoken request has settled: the kit hears it as a "voice.command" (the emergency phrase listens)."""
        self._said_timer = None
        from rosekit.core.english import is_english
        text = " ".join(str(getattr(self.a, "user_utt", "") or "").split())
        key = f"{getattr(getattr(self.a, 'tools', None), 'utterance', 0)}:{text}"
        if not text or key == self._said_last or not is_english(text) or self.ctx is None:
            return
        self._said_last = key
        self.ctx.bus.emit_soon("voice.command", source="voice", text=text, guest=self.guest_now())

    def _egg(self, text: str, guest: bool) -> None:
        """An easter-egg phrase ("I am Iron Man"): the brain is told its line before it answers."""
        match = self.ctx.extras.get("easter_egg_match")
        if match is None or guest:
            return
        try:
            if not self.ctx.settings.get("eggs", "enabled"):
                return
        except Exception:  # noqa: BLE001
            return
        line = match(text)
        key = f"{getattr(getattr(self.a, 'tools', None), 'utterance', 0)}:{line}"
        if not line or key == self._egg_for:
            return
        self._egg_for = key
        self._context("[System note from Rose's feature kit] He said one of his easter-egg phrases. If what he said "
                      f"is just that phrase and nothing more, answer with exactly this line: \"{line}\" Otherwise "
                      "ignore this note.")

    def _context(self, note: str) -> None:
        """A note the brain reads before it answers, without asking for a reply of its own (Gemini Live)."""
        def go() -> None:
            ctx_fn = getattr(getattr(self.a, "brain", None), "context", None)
            if ctx_fn is not None:
                asyncio.ensure_future(ctx_fn(note))
        if self.loop is not None:
            try:
                self.loop.call_soon_threadsafe(go)
            except RuntimeError:
                pass

    # ---- guest mode -----------------------------------------------------------------------------------
    def guest_mode(self) -> bool:
        return bool(self.ctx is not None and self.ctx.extras.get("guest_mode"))

    def guest_now(self) -> bool:
        return bool(self.guest_since and self.guest_mode() and time.monotonic() - self.guest_last < GUEST_IDLE_S)

    def guest_verdict(self, verdict: str) -> str:
        """Rose's voice check said who is speaking (voicegate.py). With guest mode on, a voice that isn't his
        ("other") is let in as a guest; his own voice ends the guest's turn. Music and everything else unchanged."""
        if verdict == "owner":
            if self.guest_since:
                self._end_guest()
            return verdict
        if verdict == "other" and self.guest_mode():
            now = time.monotonic()
            if not self.guest_now():
                self.guest_since = now
                owner = self._owner()
                self._context(f"[System note] Guest mode: the voice speaking now is a guest, not {owner}. Help them "
                              "only with music, volume, the weather, the time and space facts. Never touch "
                              f"{owner}'s messages, files, accounts, settings or plans, and say so kindly if asked.")
            self.guest_last = now
            return "owner"
        return verdict

    def _end_guest(self) -> None:
        if not self.guest_since:
            return
        self.guest_since = self.guest_last = 0.0
        self._context(f"[System note] Guest mode: {self._owner()} is the one speaking again.")

    def _owner(self) -> str:
        return str(getattr(self.ctx, "owner", "") or "the owner") if self.ctx is not None else "the owner"

    def guest_refusal(self, name: str, args: Any) -> str:
        """base.run_tool: while a guest speaks, only safe tools run."""
        if not self.guest_now():
            return ""
        if name in GUEST_ROSE_TOOLS:
            if name != "kit_run":
                return ""
            tool = str((args or {}).get("tool", "") if isinstance(args, dict) else "")
            try:
                allowed = {str(t) for t in self.ctx.settings.get("voice", "guest_tools")}
            except Exception:  # noqa: BLE001
                allowed = set()
            if tool in allowed:
                return ""
        return ("error: a guest is speaking (guest mode is on), and that isn't available to guests. Tell them kindly "
                "you can't do that for them.")

    def _hook_turns(self) -> None:
        """Let guest mode see the voice check of each brain's turn-taker (Gemini's), without changing it."""
        for brain in list((getattr(self.a, "brains", None) or {}).values()):
            turns = getattr(brain, "turns", None)
            gate = getattr(turns, "gate", None)
            if gate is None or getattr(gate, "_kit_voice", None) is self:
                continue

            def guested(pcm, final, _gate=gate):   # noqa: ANN001, ANN202
                return self.guest_verdict(_gate(pcm, final))
            guested._kit_voice = self
            turns.gate = guested

    # ---- for the report ---------------------------------------------------------------------------------
    def status(self) -> dict:
        return {"listening": self.listening, "fed": self.fed, "dropped": self.dropped, "reading": self.reading,
                "guest": self.guest_now(), "voice_on": voice_on(self.a)}

    def __repr__(self) -> str:
        return f"KitVoice({json.dumps(self.status())})"

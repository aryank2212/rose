"""Gemini brain: one Gemini Live session (auto-reconnecting, resumable) that hears, thinks and speaks."""
import asyncio
import logging
import re
import time

from google.genai import types

import config
from audio import IN_RATE
from jobs import Job
from prompt import system_prompt
from tools import TOOLS

log = logging.getLogger("rose")

# Safety net: the model said it would act right now but made no tool call since the user last spoke. Only the way a
# reply opens counts ("I'll open it", "Let me check", "Opening YouTube."): an explanation that happens to contain
# "running" or "creating", a promise about manner ("I'll keep it casual"), waiting ("I'll remain on standby") or
# something later ("I'll send it tomorrow", "I'll tell you once it's done") needs no tool now.
NUDGE = ("[System note] You told the user you would act but did not call any tool, so nothing happened. "
         "Call the correct tool now (delegate_to_claude if unsure). Do not apologise at length.")
ACTION_VERBS = {"open", "check", "search", "look", "find", "send", "create", "make", "write", "run", "start", "launch",
                "install", "set", "play", "pause", "close", "call", "ask", "hand", "pass", "get", "pull", "fetch", "read",
                "show", "put", "add", "remove", "delete", "move", "copy", "book", "schedule", "message", "text", "reply",
                "draft", "type", "click", "download", "build", "fix", "restart", "stop", "turn", "switch", "mute",
                "unmute", "save", "note", "update", "change", "rename", "share", "upload", "pin", "go"}
_FUTURE_ACT = re.compile(r"\b(?:i'?ll|i will|i'?m going to|let me)\s+(?:now\s+|just\s+|quickly\s+|go ahead and\s+|also\s+)?"
                         r"([a-z]+)(\s+sure)?", re.I)
_DOING_NOW = re.compile(r"^(?:on it[,.!]|(?:opening|launching|starting|sending|creating|running|searching|installing|"
                        r"checking|looking|calling|playing|setting|closing|handing|passing|pulling|fetching|downloading)\b)", re.I)
_NOT_NOW = re.compile(r"\b(?:tomorrow|tonight|later|next time|from now on|whenever|as soon as|the moment|once (?:you|it|she|he)|"
                      r"when (?:you|it|she|he)|if (?:you|it|she|he)|please (?:provide|share|tell|send)|tell me|let me know)\b",
                      re.I)


def _sentences(said: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?;])\s+", said) if s.strip()]


def promised_but_idle(said: str) -> bool:
    said = said.strip()
    if not said or said.endswith("?"):
        return False
    for s in _sentences(said)[:2]:                            # an action promise is how a reply opens
        if _NOT_NOW.search(s):
            continue
        if _DOING_NOW.search(s) and len(s.split()) <= 8:      # "Opening YouTube now." (not "Creating a network in C allows…")
            return True
        for m in _FUTURE_ACT.finditer(s):
            if m.group(1).lower() in ACTION_VERBS and not m.group(2):   # "I'll make sure…" is about later
                return True
    return False


class Reconnect(Exception):
    pass


# Gemini Live closes a session that gets no input for 120 s ("Session closed due to client inactivity", 1008). With
# smart turns, audio goes up only while he speaks, so every quiet stretch used to end the session and force a reconnect
# (about every 2 minutes), and sometimes the resume failed and ROSE forgot the conversation. 100 ms of silence, sent
# between turns once nothing has gone up for a while, keeps it open; outside a turn the model neither hears nor
# answers it.
KEEPALIVE_S = 60
SILENCE = bytes(int(IN_RATE * 0.1) * 2)                     # 100 ms of 16-bit mono

# When Gemini decides a turn wasn't for it (the TV, someone else, a lone "Clove"), it answers with a marker instead of
# words, "<no speech>{pause}" or "<no speech detected>", and VOICES it: he heard "no speech". The marker comes with the
# first audio, so a turn's audio is held until its first words arrive (at most HOLD_S): a marker drops the turn (no
# sound, no caption, nothing remembered); words play it at once.
SILENT_MARK = re.compile(r"^\s*<[a-z][a-z ]{1,30}>", re.I)
MARKUP = re.compile(r"\{pause\}|<[a-z][a-z ]{1,30}>", re.I)   # never shown in a caption
HOLD_S = 0.25


class GeminiBrain:
    key = "gemini"
    label = "Gemini"

    def __init__(self, a):
        self.a = a                                  # the shared assistant (ui, speaker, jobs, tools, memory…)
        self.mic_q: asyncio.Queue = asyncio.Queue(maxsize=60)
        self.session = None
        self.gen = 0                                # increments per connection; stale tool responses are dropped
        self.resume_handle = None
        self.turn_said = ""
        self.tools_since_user = False
        self.nudged = False
        self.skip_nudge = False
        self._logged_utt = ""
        self.handoff = ""                           # recent conversation from the other brain, for the next connect
        self._acc = bytearray()                     # mic audio waiting to fill a 40 ms frame
        self.turns = None
        if config.SMART_TURNS:
            from turn_taking import Recogniser, TurnTaker
            self.turns = TurnTaker(Recogniser.shared(), gate=self._voice_gate, gate_in_thread=True)
        self._reconnect = False        # set by reconnect() to drop the current session and re-connect
        self._last_input = time.monotonic()                 # when anything last went up to Gemini (see KEEPALIVE_S)
        self.transcriber = None                             # a better transcript of each spoken turn (transcriber.py)
        self._turn_pcm: bytearray | None = None             # the audio of the turn he is speaking now
        self._better: asyncio.Task | None = None            # its transcript, on the way
        self._gate: str | None = None                       # this model turn: None (undecided), "play" or "silent"
        self._held: list[bytes] = []                        # its first audio, until its first words say which
        self._turn_no = 0                                   # which model turn a hold timer belongs to

    # ---- availability / lifecycle --------------------------------------------------------
    def available(self) -> tuple[bool, str]:
        return (True, "") if self.a.client else (False, "no GEMINI_API_KEY in .env")

    async def prepare(self):
        """Nothing to warm up: the cloud connection is made when this brain starts running."""

    async def release(self):
        pass

    def adopt(self, history: list[tuple[str, str]]):
        """Take over the conversation from the other brain: goes into the instructions at the next connect."""
        self.resume_handle = None                   # a resumed session would still hold the OLD conversation
        him = config.USER_NAME or "He"
        self.handoff = "\n".join(f"{him if r == 'user' else 'You'}: {t}" for r, t in history[-10:])

    async def greet(self):
        if self.session:
            import interaction
            self.skip_nudge = True
            await self.session.send_realtime_input(
                text="[System note] He just switched you in from the other brain. Say "
                     f"'{interaction.adorn('Gemini here, sir.')}' and "
                     "nothing else. Do not call tools.")

    async def reconnect(self):
        """Signal run() to drop the current Gemini Live session and re-open it with the new voice config (Clove/Rose switch)."""
        self._reconnect = True
        self.resume_handle = None          # don't resume the old session's conversation state
        self.handoff = ""                  # no handoff needed for a voice switch
        session = self.session
        self.session = None
        self.a.connected = False
        if self.a.speaker:
            self.a.speaker.clear()
        if session is not None:
            close = getattr(session, "aclose", None) or getattr(session, "close", None)
            if close:
                try:
                    if asyncio.iscoroutinefunction(close):
                        await close()
                    else:
                        close()
                except Exception:
                    pass

    # ---- configuration -------------------------------------------------------------------
    def _config(self) -> types.LiveConnectConfig:
        prompt = system_prompt()
        if self.handoff:
            prompt += ("\n\nCONVERSATION SO FAR (you have just taken over from the other brain mid-conversation; "
                       "carry on naturally, don't re-introduce yourself):\n" + self.handoff)
        return types.LiveConnectConfig(
            response_modalities=["AUDIO"],
            system_instruction=prompt,
            tools=TOOLS,
            input_audio_transcription=types.AudioTranscriptionConfig(language_codes=["en-IN", "en-US"]),
            output_audio_transcription=types.AudioTranscriptionConfig(),
            speech_config=types.SpeechConfig(language_code="en-US", voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=config.ACTIVE_VOICE))),
            realtime_input_config=types.RealtimeInputConfig(automatic_activity_detection=(
                types.AutomaticActivityDetection(disabled=True) if config.SMART_TURNS else      # turns decided in turn_taking.py
                types.AutomaticActivityDetection(prefix_padding_ms=300, silence_duration_ms=config.VAD_SILENCE_MS))),
            session_resumption=types.SessionResumptionConfig(handle=self.resume_handle),
            context_window_compression=types.ContextWindowCompressionConfig(sliding_window=types.SlidingWindow()),
        )

    # ---- hooks from the assistant ---------------------------------------------------------
    def _voice_gate(self, pcm: bytes, final: bool) -> str:
        """His voice only, and no music (voicegate.py); run beside the audio thread (the speaker model takes ~0.1 s)."""
        import voicegate
        media = getattr(self.a, "media", None)
        return voicegate.allow(pcm, bool(media and media.playing), final)

    def feed_audio(self, chunks, voice, now):
        """Audio thread. With SMART_TURNS the turn-taker decides when he started and really finished speaking (a pause
        mid-thought is not the end), and pauses/stops Rose's voice when he talks over it."""
        if not config.SMART_TURNS:
            for c in chunks:
                self.a.loop.call_soon_threadsafe(self._enqueue, c)
            return
        for c in chunks:
            self._acc.extend(c)
            while len(self._acc) >= 1280:                          # 40 ms frames for the turn-taker
                frame = bytes(self._acc[:1280]); del self._acc[:1280]
                events = self.turns.on_frame(frame, rose_speaking=self.a.speaking(), now=now)
                for e in events:
                    if e == "start":
                        self.a.loop.call_soon_threadsafe(self._enqueue, ("start", bytes(self.turns.utterance)))
                    elif e == "audio" and "start" not in events:
                        self.a.loop.call_soon_threadsafe(self._enqueue, frame)
                    elif e == "end":
                        self.a.loop.call_soon_threadsafe(self._enqueue, ("end", b""))
                    elif e in ("duck", "unduck") and self.a.speaker:
                        self.a.speaker.hold(e == "duck")
                    elif e == "barge":
                        self.a.loop.call_soon_threadsafe(self.a.stop_speaking)

    def feed_replay(self, pcm: bytes, text: str) -> bool:
        """The sentence that woke ROSE ("Rose, open YouTube"): it already ended in silence and was read, so it goes to
        Gemini as one finished turn at once, instead of waiting through the turn-taker's silence and reading it all over
        again (about a second more). A sentence that trails off ("Rose, can you check my messages and") is left to
        the turn-taker, which waits for the rest. False: not handled."""
        from turn_taking import classify
        if not config.SMART_TURNS or not text or classify(text) == "incomplete":
            return False
        self.a.loop.call_soon_threadsafe(self._enqueue, ("start", pcm))
        self.a.loop.call_soon_threadsafe(self._enqueue, ("end", b""))
        log.info("woke on %r: sent as one turn", text[-60:])
        return True

    def _enqueue(self, data):
        if isinstance(data, tuple) or not self.mic_q.full():        # turn markers are never dropped
            self.mic_q.put_nowait(data)

    _sent_at = 0.0
    _sent_kind = ""

    def on_new_request(self):
        self.tools_since_user = False
        self.nudged = False

    async def send_text(self, text: str):
        if not self.session:
            self.a.ui.send(type="notice", text="Not connected yet; try again in a moment.")
            return
        self.a.awaiting, self.a.await_since = True, time.monotonic()
        self._sent_at, self._sent_kind = time.monotonic(), "typed"
        import privacy
        privacy.record("gemini-live", "typed turn")
        try:
            self._last_input = time.monotonic()
            await self.session.send_realtime_input(text=text)
        except Exception as e:
            log.warning("send_text failed: %s", e)

    async def notify(self, note: str):
        if self.session:
            self.skip_nudge = True
            self._last_input = time.monotonic()
            await self.session.send_realtime_input(text=note)
        else:
            self.a.pending_notes.append(note)

    async def context(self, note: str):
        """Add a fact to the conversation WITHOUT asking for a reply (what is on his screen)."""
        if self.session:
            self._last_input = time.monotonic()
            await self.session.send_client_content(
                turns=types.Content(role="user", parts=[types.Part(text=note)]), turn_complete=False)

    async def deliver_job(self, job: Job):
        if self.session and job.fc_id and job.session_gen == self.gen:
            try:
                self.skip_nudge = True
                await self.session.send_tool_response(function_responses=[types.FunctionResponse(
                    id=job.fc_id, name=job.fc_name, scheduling=types.FunctionResponseScheduling.WHEN_IDLE,
                    response={"result": f"{job.id} {job.status}: {job.result[:job.deliver_chars]}\n"
                                        + (job.instruction or f"(Tell {config.USER_NAME} the outcome in {job.report}. "
                                                              "Don't add details that aren't in it.)")})])
                return
            except Exception as e:
                log.warning("could not deliver %s as a function response: %s", job.id, e)
        await self.notify(self.a.job_note(job))

    # ---- session -----------------------------------------------------------------------------
    async def run(self):
        a, fails = self.a, 0
        while True:
            t0, last_error = time.monotonic(), ""
            try:
                async with a.client.aio.live.connect(model=config.LIVE_MODEL, config=self._config()) as session:
                    self.gen += 1
                    self.session = session
                    self._reconnect = False          # fresh connection: clear any pending reconnect signal
                    self._born = time.monotonic()
                    a.connected = True
                    a.ui.send(type="notice", text="")
                    log.info("gemini connected (session %d%s)", self.gen, ", resumed" if self.resume_handle else "")
                    if self.transcriber is None and config.SMART_TURNS:
                        from transcriber import Transcriber
                        self.transcriber = Transcriber.shared(a.client)
                        if self.transcriber.enabled():
                            asyncio.ensure_future(self.transcriber.warm())
                    self.handoff = ""
                    while not self.mic_q.empty():
                        self.mic_q.get_nowait()
                    if self.turns:
                        self.turns.in_turn = False
                    for n in a.take_notes():
                        await self.notify(n)
                    self._last_input = time.monotonic()
                    workers = [asyncio.create_task(self._send_mic(session)), asyncio.create_task(self._receive(session)),
                               asyncio.create_task(self._keepalive())]
                    try:
                        done, _ = await asyncio.wait(workers, return_when=asyncio.FIRST_COMPLETED)
                    finally:
                        for w in workers:
                            w.cancel()
                    for d in done:
                        try:
                            d.result()
                        except Exception as e:     # the session was closed (by the server, or by us for a switch)
                            if not self._reconnect:
                                log.info("gemini session %d ended: %s", self.gen, str(e).strip()[:160] or type(e).__name__)
                    if self._reconnect:
                        continue                # drop this session and re-connect with the new voice config
            except asyncio.CancelledError:
                raise
            except Reconnect as e:
                log.info("reconnecting: %s", e)
                fails = 0
                continue
            except Exception as e:
                last_error = repr(e).lower()
                msg = (str(e).strip().splitlines() or [type(e).__name__])[0][:150]
                log.warning("session error: %r", e)
                a.ui.send(type="notice", text=f"Reconnecting… ({msg})")
            finally:
                self.session = None
                a.connected = False
                if a.speaker:
                    a.speaker.clear()
            fails = fails + 1 if time.monotonic() - t0 < 15 else 0
            if self.resume_handle and "session not found or expired" in last_error:
                self.resume_handle = None             # the old session is gone: start fresh, but not blank
                if a.recent and not self.handoff:
                    self.adopt(list(a.recent))
                    log.info("resume refused; carrying the last %d lines into the new session", min(len(a.recent), 10))
            if fails >= 2:
                self.resume_handle = None             # a stale handle may be what keeps failing
            if fails >= 2 and any(q in last_error for q in ("429", "resource_exhausted", "quota")):
                # Hybrid first (its text models have their own quota), then your backup key, then Qwen on this PC.
                from brain_backup import quota_fallback, quota_notice
                fallback = ("hybrid" if "hybrid" in a.brains and a.brains["hybrid"].available()[0]
                            else quota_fallback(a, self.key))
                if fallback and not a.switching:
                    log.warning("Gemini Live is out of quota; handing over to %s", fallback)
                    a.ui.send(type="notice", text=(f"Gemini Live's free quota is used up; switching to "
                                                   f"{a.brains[fallback].label}." if fallback == "hybrid"
                                                   else quota_notice(a, fallback)))
                    a.request_switch(fallback, "quota")
            await asyncio.sleep(min(1.5 * fails, 15))

    async def _send_mic(self, session):
        in_turn = False
        while True:
            if self._reconnect:
                return
            data = await self.mic_q.get()
            self._last_input = time.monotonic()
            if isinstance(data, tuple):                              # a turn marker from the turn-taker
                kind, pre = data
                if kind == "keepalive":
                    if not in_turn:                                  # never inside his turn
                        await session.send_realtime_input(audio=types.Blob(data=SILENCE, mime_type=f"audio/pcm;rate={IN_RATE}"))
                    continue
                if kind == "start":
                    in_turn = True
                    self._turn_pcm = bytearray(pre)
                    await session.send_realtime_input(activity_start=types.ActivityStart())
                    for i in range(0, len(pre), 1280):
                        await session.send_realtime_input(audio=types.Blob(data=pre[i:i + 1280], mime_type=f"audio/pcm;rate={IN_RATE}"))
                else:
                    in_turn = False
                    self._transcribe_turn()
                    self._sent_at, self._sent_kind = time.monotonic(), "spoken"
                    import privacy
                    privacy.record("gemini-live", "spoken turn")
                    await session.send_realtime_input(activity_end=types.ActivityEnd())
                continue
            if in_turn and self._turn_pcm is not None and len(self._turn_pcm) < IN_RATE * 2 * 60:
                self._turn_pcm.extend(data)
            await session.send_realtime_input(audio=types.Blob(data=data, mime_type=f"audio/pcm;rate={IN_RATE}"))

    def _transcribe_turn(self):
        """His turn just ended: transcribe its audio again, better (transcriber.py), while Gemini answers."""
        pcm, self._turn_pcm = self._turn_pcm, None
        if not pcm or self.transcriber is None or not self.transcriber.enabled():
            self._better = None
            return
        self._better = asyncio.ensure_future(self.transcriber.turn(bytes(pcm), lambda: self.a.user_utt))

    async def _better_words(self):
        """Swap Gemini's transcript of his last turn for the better one, if it came (waits up to 2 s)."""
        task, self._better = self._better, None
        if task is None:
            return
        try:
            r = await asyncio.wait_for(asyncio.shield(task), 2.0)
        except Exception:                                    # too slow or failed: Gemini's words stay
            return
        if r and r.text and r.text.strip() != (self.a.user_utt or "").strip():
            self.a.replace_user_words(r.text)

    ROTATE_AFTER_S = 8.5 * 60       # Gemini Live ends a session after ~9-10 minutes, mid-sentence if it must

    def _rotate_due(self) -> bool:
        """Start the next session ourselves, in a quiet moment, shortly before the server would end this one in the middle
        of something: the last lines of the conversation go with it (a resume after expiry is refused)."""
        a = self.a
        if time.monotonic() - getattr(self, "_born", time.monotonic()) < self.ROTATE_AFTER_S:
            return False
        quiet = (not getattr(a, "awaiting", False) and not a.speaking() and not a.jobs.running()
                 and time.monotonic() - a.last_voice > 20 and not (a.tools.plan and a.tools.plan.get("approval") == "pending")
                 and not a.dictation.on)
        if not quiet:
            return False
        log.info("starting the next voice session during a quiet moment (this one is %.0f s old)", time.monotonic() - self._born)
        if a.recent:
            self.adopt(list(a.recent))
        self.resume_handle = None
        self._reconnect = True
        return True

    async def _keepalive(self):
        """Queue a keepalive (KEEPALIVE_S) when nothing has gone up for a while; _send_mic sends it between turns.
        Not while ROSE is answering, unless the 120 s limit is close."""
        a = self.a
        while not self._reconnect:
            await asyncio.sleep(5)
            if self._rotate_due():
                return
            idle = time.monotonic() - self._last_input
            if idle < KEEPALIVE_S:
                continue
            busy = getattr(a, "awaiting", False) or (callable(getattr(a, "speaking", None)) and a.speaking())
            if busy and idle < 100:
                continue
            self._last_input = time.monotonic()
            try:
                self._enqueue(("keepalive", b""))
            except asyncio.QueueFull:                            # the sender is stuck: the session will end anyway
                pass

    async def _receive(self, session):
        a = self.a
        while True:
            if self._reconnect:
                return
            try:
                async for msg in session.receive():
                    if self._reconnect:
                        return
                    upd = msg.session_resumption_update
                    if upd and upd.resumable and upd.new_handle:
                        self.resume_handle = upd.new_handle
                    if msg.go_away:
                        raise Reconnect(f"server asked to reconnect (time left {msg.go_away.time_left})")
                    sc = msg.server_content
                    if sc:
                        if sc.interrupted:
                            self._end_model_turn()
                            log.info("interrupted (said so far: %r)", self.turn_said[-60:])
                            import analytics
                            analytics.record("interrupt", "gemini")
                            if a.speaker:
                                a.speaker.clear()
                            a.mute_output = False
                        if sc.input_transcription and sc.input_transcription.text:
                            a.user_said(sc.input_transcription.text)
                        if sc.output_transcription and sc.output_transcription.text:
                            self._on_words(sc.output_transcription.text)
                        if sc.model_turn and sc.model_turn.parts:
                            for p in sc.model_turn.parts:
                                if p.inline_data and p.inline_data.data and not p.thought:
                                    self._on_audio(p.inline_data.data)
                    if msg.tool_call:
                        self.tools_since_user = True
                        a.awaiting = False
                        asyncio.create_task(self._on_tool_call(session, self.gen, msg.tool_call))
                    if msg.tool_call_cancellation:
                        log.info("tool calls cancelled by server: %s", msg.tool_call_cancellation.ids)
                    if sc and sc.turn_complete:
                        await self._turn_complete(session)
            except Exception:
                if self._reconnect:
                    return
                raise

    # ---- one model turn: its words decide whether its audio is played (SILENT_MARK) ------------------------------
    def _on_words(self, text: str):
        self.turn_said += text
        if self._gate is None:
            head = self.turn_said.lstrip()
            if head.startswith("<") and ">" not in head and len(head) < 40:
                return                                       # "<no spe…": wait for the rest; the audio stays held
            if SILENT_MARK.match(head):
                self._go_silent()
            else:
                self._go_play()
            return
        if self._gate == "play":
            piece = MARKUP.sub("", text)
            if piece:
                self.a.caption("rose", piece)

    def _on_audio(self, pcm: bytes):
        if self._gate == "play":
            self._play(pcm)
        elif self._gate is None:
            self._held.append(pcm)
            if len(self._held) == 1:                         # no words yet: play anyway after HOLD_S
                turn = self._turn_no
                self.a.loop.call_later(HOLD_S, lambda: self._gate is None and self._turn_no == turn and self._go_play())

    def _go_play(self):
        self._gate = "play"
        said = MARKUP.sub("", self.turn_said)
        if said.strip():
            self.a.caption("rose", said)
        held, self._held = self._held, []
        for pcm in held:
            self._play(pcm)

    def _go_silent(self):
        self._gate, self._held = "silent", []
        log.info("gemini chose silence (%r): nothing played", self.turn_said.strip()[:40])
        if self.a.speaker:
            self.a.speaker.clear()                           # in case a word slipped out before the marker came

    def _end_model_turn(self) -> bool:
        """Back to undecided for the next model turn; True if this one was a silence."""
        silent = self._gate == "silent"
        if self._gate is None and self._held:                # it ended before any words: play what came
            self._go_play()
        self._gate, self._held = None, []
        self._turn_no += 1
        return silent

    def _play(self, pcm: bytes):
        a = self.a
        if self._sent_at:
            # How long Gemini took: from the end of his turn (or Enter) to the first sound of the answer.
            log.info("reply latency: %.2fs from the end of your %s turn to the first sound", time.monotonic() - self._sent_at, self._sent_kind)
            import analytics
            analytics.record("reply", "gemini", True, (time.monotonic() - self._sent_at) * 1000, self._sent_kind)
            self._sent_at = 0.0
        a.awaiting = False
        if a.mute_output or a.muted:
            return
        a.last_audio = time.monotonic()
        if a.speaker:
            a.speaker.write(pcm)

    async def _turn_complete(self, session):
        a = self.a
        silent = self._end_model_turn()
        if silent:
            self.turn_said = ""                              # a "<no speech>" marker is not something ROSE said
        if self._better is not None:
            await self._better_words()
        if a.user_utt and self._logged_utt != a.user_utt:
            log.info("heard: %r -> said: %r", a.user_utt.strip()[:200],
                     "(stayed silent)" if silent else MARKUP.sub("", self.turn_said).strip()[:120])
            import words
            a.user_utt = words.apply(a.user_utt)
            self._logged_utt = a.user_utt
            if a.muted:                                        # observation mode: kept for "what did you pick up?"
                import observed
                observed.add(a.user_utt, MARKUP.sub("", self.turn_said).strip())
            a.remember("user", a.user_utt)
            if MARKUP.sub("", self.turn_said).strip():
                a.remember("assistant", MARKUP.sub("", self.turn_said))
        elif self.skip_nudge and self.turn_said.strip():      # a turn it began itself: a message, a job, a reminder
            log.info("told him: %r", self.turn_said.strip()[:200])
        a.awaiting = False
        a.cap_who = None
        a.mute_output = False
        if (not self.tools_since_user and not self.nudged and not self.skip_nudge
                and promised_but_idle(self.turn_said)):
            self.nudged = True
            a.awaiting, a.await_since = True, time.monotonic()
            log.warning("promise without a tool call (%r); nudging", self.turn_said.strip()[:80])
            await session.send_realtime_input(text=NUDGE)
        self.turn_said, self.skip_nudge = "", False

    async def _on_tool_call(self, session, gen: int, tool_call):
        replies = []
        for fc in tool_call.function_calls:
            out = await self.a.run_tool(fc.name, dict(fc.args or {}), fc, gen)
            if isinstance(out, Job):
                await self._respond(session, gen, [types.FunctionResponse(
                    id=fc.id, name=fc.name, will_continue=True,
                    scheduling=types.FunctionResponseScheduling.WHEN_IDLE,
                    response={"result": f"Started {out.id} in the background. Give a very short ack; "
                                        "the result arrives later."})])
            else:
                replies.append(types.FunctionResponse(id=fc.id, name=fc.name, response={"result": out}))
        if replies:
            await self._respond(session, gen, replies)

    async def _respond(self, session, gen: int, replies):
        if gen != self.gen or session is not self.session:
            log.info("dropping tool response for an old session")
            return
        try:
            self._last_input = time.monotonic()
            await session.send_tool_response(function_responses=replies)
        except Exception as e:
            log.warning("send_tool_response failed: %s", e)

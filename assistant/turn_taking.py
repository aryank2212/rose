"""Turn-taking for Rose on calls: when has the other person really finished speaking?

Gemini's own detector ends a turn after a fixed ~0.5 s of silence, so a person who pauses mid-thought ("I think we
should... [2 s] ...move it to Friday") gets talked over. Here the call agent decides instead:

  * a small speech-energy detector (adaptive to the line's noise) tells speech from silence, frame by frame;
  * when the person pauses, a small local Whisper model (on the GPU when there is one, else the CPU) reads the last few
    seconds, and the pause allowed depends on
    how the words end:
        clearly finished (a question, "yes", "okay", "bye"...)      -> answer after ~0.55 s
        an ordinary sentence                                         -> ~1.0 s
        mid-thought ("...and", "so", "to", "um", "because"...)       -> wait up to ~3 s
  * while Rose is talking and the other person starts speaking, Rose PAUSES at once ("duck"); if it was only an
    "mm-hm" he carries on from where he paused ("unduck"), if they keep talking (~0.8 s of speech) he stops and listens
    ("barge"). Speech is counted over a sliding window, so the gaps between words don't reset it.

Whisper adds full stops even to unfinished speech ("...the meeting to" comes back as "...the meeting too."), so the
decision looks at the last words, not at the punctuation."""
import logging
import re
import threading
import time
from collections import deque

import numpy as np

log = logging.getLogger("rose.call.turns")
RATE = 16000
FRAME_MS = 40

# How the last word sounds when someone has NOT finished (English and Hindi, Devanagari and romanised)
INCOMPLETE = set("""and or but so because cause cuz since though although if when while then than that which who whom whose
where what how to too for of with without about from into onto at by on in as like um uh uhh umm er erm hmm the a an my
your our their his her its this these those some any is are was were be been am will would should could can may might must
shall do does did have has had i we you he she they it it's i'm we're you're they're let's just also maybe actually basically
literally really very more most not no-one also plus whether either neither until unless means mean think thought guess wanted
want need going gonna wanna kinda sorta well thinking wondering saying hoping planning trying meaning feeling""".split()) | set("""aur lekin par toh to ki ke ka ko mein se jo agar matlab kyunki
kyonki ya phir fir wala wali bhi hi ek और लेकिन पर तो कि के का को में से जो अगर मतलब क्योंकि या फिर वाला वाली भी ही एक""".split())
# Of those, the words that can end a sentence too ("what came in", "turn it on", "open this", "I love you"): with a full
# stop after them, or alone at the end, the sentence is probably finished, so these get a shorter wait than "and" or "the".
MAYBE_FINAL = set("""in on it that this you too like well me us them him her there here now one do can will is are be not""".split())
# endings of two or three words that leave the thought open ("...so I was thinking.", "...the thing is.")
INCOMPLETE_TAIL = {"you know", "i mean", "the thing", "thing is", "i think", "i guess", "i feel", "i believe", "i was",
                   "what i", "the problem", "problem is", "the point", "point is", "let me", "let's see", "i wanted", "i want",
                   "me see", "as in", "i'd say", "tell him", "tell her", "tell them", "ask him", "ask her", "ask them", "text him", "text her", "message him",
                   "message her", "and tell", "and ask", "saying that", "that he", "that she", "that they", "remind him", "remind her", "i would", "we could", "you could", "we should", "you should", "it's like", "was like",
                   "think that", "guess that", "believe that", "feel that", "hope that", "wish that", "say that", "said that",
                   "mean that", "know that", "told him that", "told her that", "so that"}

# Short replies that are complete on their own
COMPLETE_SHORT = set("""yes yeah yep yup no nope nah ok okay sure fine right correct exactly done thanks thank bye goodbye hello hi
hey alright great perfect absolutely definitely certainly good noted cool haan han nahi nahin theek thik accha acha shukriya dhanyavad
haanji ji bilkul""".split())
FILLER = set("""it that's is sounds very much you see i oh ah hai ho gaya ji so then that works me sir""".split())


def classify(text: str) -> str:
    """'complete' | 'incomplete' | 'neutral' for what the person has said so far."""
    t = text.strip().lower()
    if not t:
        return "neutral"
    words = re.findall(r"[\w'ऀ-ॿ]+", t)
    if not words:
        return "neutral"
    last = words[-1]
    if len(words) >= 3 and all(len(w) == 1 for w in words[-3:]):     # spelling something out ("c-h-u-t-i-y-a"): judge by timing
        return "neutral"
    if t.rstrip().endswith("?"):
        return "complete"
    if t.rstrip().endswith(("...", "…", ",", "-")):
        return "incomplete"
    ended = t.rstrip(" \"'”’)").endswith((".", "!", "।")) and len(words) >= 2
    open_tail = len(words) >= 2 and (" ".join(words[-2:]) in INCOMPLETE_TAIL)
    if last in INCOMPLETE and not (len(words) <= 2 and last in ("too", "so", "well")):   # "me too", "so so", "oh well"
        if last in MAYBE_FINAL and len(words) >= 3 and not open_tail:
            first = words[1] if words[0] in ("rose", "please", "hey", "ok", "okay") else words[0]
            if ended or (first in COMMAND_START and len(words) <= 8):
                return "complete"
            return "unsure"
        return "incomplete"
    if open_tail:
        return "incomplete"
    if len(words) <= 4 and all(w in COMPLETE_SHORT or w in FILLER for w in words) and any(w in COMPLETE_SHORT for w in words):
        return "complete"
    lead = words[1] if words[0] in ("rose", "please", "hey", "ok", "okay") and len(words) > 1 else words[0]
    if lead in COMMAND_START and len(words) <= 8:
        return "complete"
    if ended:                       # the recogniser put a full stop: the sentence sounded finished (and no tail above says it isn't)
        return "complete"
    return "neutral"


# Sounds that acknowledge without taking the turn
BACKCHANNEL = set("""mm hmm mhm mmhmm mm-hm mm-hmm uh-huh uhhuh huh yeah yes yep yup ok okay right sure oh ah i see got it alright
haan han haanji ji accha acha achha hmm-hmm theek thik hai""".split())


def _squash(w: str) -> str:
    """'MMHM' / 'mm-hmm' / 'mhmm' / 'hmmm' -> one spelling each (no hyphens, no repeated letters)."""
    return re.sub(r"(.)\1+", r"\1", w.lower().replace("-", ""))


_BACK = {_squash(w) for w in BACKCHANNEL}


# Words that mean "stop / let me talk" even when said briefly
STOP_WORDS = set("""stop wait no hold sorry excuse hang rose listen actually nahi ruko suno""".split())


def is_interruption(text: str) -> bool:
    """A short sound over Rose counts as an interruption only if it says so: a stop-word, or a few real words."""
    words = re.findall(r"[\w']+", text.lower())
    if not words or is_backchannel(text):
        return False
    return any(w in STOP_WORDS for w in words) or len(words) >= 3


def is_backchannel(text: str) -> bool:
    words = re.findall(r"[\w'-]+", text.lower())
    return 0 < len(words) <= 3 and all(_squash(w) in _BACK for w in words)


# A short instruction that starts with one of these and doesn't end mid-thought is finished ("open YouTube", "pause it")
COMMAND_START = set("""open close play pause stop resume skip call send search google find show go scroll click type turn set
remind mute unmute switch read tell what's whats what where who when how start end hang take join answer add remove delete
mark save remember forget cancel next previous volume""".split())


# Seconds of silence before the turn is over. Patient on purpose: people think between sentences ("I'm having dreams."
# [1 s] "three times a week."), and a reply that starts into that pause gets talked over, then cut off by the rest.
# TURN_PATIENCE=0.7 hurries every wait, 1.5 slows them (environment, default 1.0).
import os as _os
try:
    PATIENCE = min(2.5, max(0.5, float(_os.environ.get("TURN_PATIENCE", "1.0"))))
except ValueError:
    PATIENCE = 1.0
WAIT = {k: round(v * PATIENCE, 2) for k, v in
        {"complete": 0.6, "neutral": 1.3, "unsure": 1.8, "incomplete": 3.0, None: 1.5}.items()}
# A plain statement that only ends in a full stop (not a question, a command or a one-word answer) is the likeliest to
# be followed by the next sentence: it waits this much longer than a question does.
STATEMENT_EXTRA_S = round(0.5 * PATIENCE, 2)
CHECK_AFTER_S = 0.15       # how much silence before the ending is read (it takes ~0.3-0.6 s to read, so earlier is faster)
# While that read is still running, wait for it (up to the mid-thought limit) rather than guess: on a busy CPU a read
# can take 2 s, and guessing at 1.5 s cut "send Mom a message saying… [pause] …I'll be late" in two.
CHECK_PENDING_S = WAIT["incomplete"]


def is_statement(text: str) -> bool:
    """Ends in a full stop, but is not a question, a command or a short answer: more may follow."""
    t = text.strip().lower()
    words = re.findall(r"[\w'ऀ-ॿ]+", t)
    if len(words) < 3 or t.endswith("?") or t.endswith("!"):
        return False
    lead = words[1] if words[0] in ("rose", "please", "hey", "ok", "okay") and len(words) > 1 else words[0]
    return lead not in COMMAND_START


PATIENCE_PREF = {"quick": 0.75, "normal": 1.0, "patient": 1.5}


def pref_scale() -> float:
    """His setting (Preferences > "Waits through pauses"), on top of the TURN_PATIENCE environment value."""
    try:
        import interaction
        return PATIENCE_PREF.get(interaction.get().get("turn_patience", "normal"), 1.0)
    except Exception:                                      # noqa: BLE001
        return 1.0


_vad = {"ok": None}


def has_speech(pcm: bytes, min_s: float = 0.15) -> bool:
    """Is there speech in this audio (16 kHz mono int16)? A small voice detector (Silero, bundled with faster-whisper),
    about 3 ms for a few seconds of audio. Noise, a fan, keyboard clicks and a hissing microphone say no, so they
    never reach the recogniser (which costs a whole CPU core while it runs) or Gemini. If it can't run, everything
    counts as speech (the old behaviour)."""
    if _vad["ok"] is False:
        return True
    try:
        from faster_whisper.vad import VadOptions, get_speech_timestamps
        x = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768
        stamps = get_speech_timestamps(x, VadOptions(threshold=0.5, min_speech_duration_ms=int(min_s * 1000),
                                                     min_silence_duration_ms=100))
        _vad["ok"] = True
        return sum(s["end"] - s["start"] for s in stamps) >= min_s * RATE
    except Exception as e:
        if _vad["ok"] is None:
            log.warning("voice detector unavailable (%s); every sound counts as speech", e)
        _vad["ok"] = False
        return True


class Recogniser:
    """Small Whisper, loaded in the background; returns None until ready (then timing alone decides). On the GPU when
    there is one: a read there takes a few tens of milliseconds and doesn't slow down when the CPU is busy (on the CPU
    it is 0.3-0.6 s, and seconds while something heavy runs). TURNS_DEVICE=cpu keeps it off the GPU."""

    _shared = None
    lock = threading.Lock()          # one read at a time on the model: the turn-taker and the wake/mute spotter share it

    def __init__(self, model: str = "base"):
        self.model = None
        self.name = model
        threading.Thread(target=self._load, daemon=True).start()

    @classmethod
    def shared(cls):
        if cls._shared is None:
            cls._shared = cls()
        return cls._shared

    device = "cpu"

    def _open(self, device: str):
        from faster_whisper import WhisperModel
        if device == "cuda":
            from stt import _preload_cuda_libs                     # pip's CUDA libraries, for CTranslate2
            _preload_cuda_libs()
            return WhisperModel(self.name, device="cuda", compute_type="int8_float16")
        return WhisperModel(self.name, device="cpu", compute_type="int8", cpu_threads=4)

    def _load(self):
        import os
        try:
            t0 = time.monotonic()
            want = os.environ.get("TURNS_DEVICE", "auto").lower()
            model = None
            if want in ("auto", "cuda"):
                try:
                    model, self.device = self._open("cuda"), "cuda"
                except Exception as e:                                # no usable GPU: the CPU, as before
                    log.info("turn-taking recogniser: no GPU (%s); using the CPU", str(e)[:80])
            if model is None:
                model, self.device = self._open("cpu"), "cpu"
            self.model = model
            self.text(np.zeros(RATE, dtype=np.int16).tobytes())       # the first run is slow: do it now, not mid-conversation
            has_speech(np.zeros(RATE, dtype=np.int16).tobytes())      # ...and the voice detector's first load
            log.info("turn-taking recogniser (%s on %s) ready in %.1fs", self.name, self.device, time.monotonic() - t0)
        except Exception as e:
            log.warning("turn-taking recogniser unavailable (%s); using timing only", e)

    def text(self, pcm: bytes, language: str | None = None) -> str | None:
        """language: "hi", "en"... when the call's language is known (faster, and Hindi is never read as Russian);
        None guesses."""
        if self.model is None:
            return None
        pcm = pcm[-RATE * 2 * 3:]                                       # the ending is all that matters; shorter is faster
        x = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768
        kw = dict(beam_size=1, vad_filter=False, without_timestamps=True, condition_on_previous_text=False,
                  language=language, max_new_tokens=30)       # the last words are all that matter; uncapped, Hindi
                                                              # on a quiet line can run on for 10+ s
        try:
            with self.lock:
                segs, _ = self.model.transcribe(x, **kw)
                segs = list(segs)
        except RuntimeError as e:                             # the GPU ran out of memory (another model took it)
            if self.device != "cuda":
                raise
            log.warning("turn-taking recogniser: GPU error (%s); moving to the CPU", str(e)[:80])
            self.model, self.device = self._open("cpu"), "cpu"
            segs, _ = self.model.transcribe(x, **kw)
            segs = list(segs)
        return " ".join(s.text for s in segs).strip()


class TurnTaker:
    """Feed it every 40 ms frame of the caller's audio; it says when their turn starts and ends.

    on_frame(pcm, rose_speaking) returns a list of events: "start" (they began a turn; send the preroll first),
    "audio" (forward this frame), "end" (their turn is over), "duck" (they may be interrupting: pause Rose's voice),
    "unduck" (it was only a short sound: carry on), "barge" (they really interrupted: drop what Rose was saying)."""

    def __init__(self, recogniser: Recogniser | None = None, language: str | None = None, gate=None,
                 gate_in_thread: bool = False):
        self.language = language                       # the call's language for the recogniser (None: it guesses)
        self.rec = recogniser
        # gate(pcm, final) -> "owner" | "wait" | anything else (drop): is this HIS voice (voicegate.py)? Only for
        # ROSE's own microphone; a phone call's other side has no gate.
        self.gate = gate
        # The speaker network takes ~0.1 s, too long for the microphone's own thread (its buffer would overrun and
        # audio would be lost): with gate_in_thread the check runs beside it and the turn waits for its answer.
        self.gate_in_thread = gate_in_thread
        self._gating: float | None = None              # the turn a background voice check is running for
        self._gate_result: str | None = None
        self.rejecting = False                         # someone else is talking over Rose: ignored until quiet
        self.floor = 60.0                        # noise floor of the line (RMS)
        self.in_turn = False
        self.confirmed = True
        self._vad_at = 0.0
        self.voice_streak = 0
        self.window: deque[bool] = deque(maxlen=25)            # the last second, frame by frame: speech or not
        self.ducked = False
        self.duck_audio = bytearray()                          # what they said while Rose was paused
        self.duck_check: str | None = None                     # None, "pending", "backchannel" or "speech"
        self.duck_voiced = 0                                   # frames of speech since Rose was paused
        self.last_voice = 0.0
        self.turn_started = 0.0
        self.preroll: deque[bytes] = deque(maxlen=10)          # ~400 ms kept so the first syllable isn't cut off
        self.utterance = bytearray()
        self.verdict: str | None = None
        self.verdict_text = ""
        self._deciding = False
        self._lock = threading.Lock()

    def threshold(self) -> float:
        return max(220.0, self.floor * 3.2)

    def _confirm(self, now: float, silence: float) -> bool:
        """Is the sound that opened this turn speech? Decided once, when there is enough of it to judge (0.3 s) or the
        sound has stopped. Speech: the turn begins (True). Noise: the turn is dropped (in_turn False)."""
        if self.confirmed:
            return True
        age = now - self.turn_started
        if age < 0.3 and silence < 0.12:
            return False                                          # not enough yet
        if now < self._vad_at:
            return False
        self._vad_at = now + 0.12                                 # looked again at most every 0.12 s
        if has_speech(bytes(self.utterance[-RATE * 2 * 3:])):
            if self.gate is None:
                self.confirmed = True
                return True
            # Speech: is it his? Held back (nothing sent) until there is enough of it to tell, at most ~1.6 s.
            verdict = self._gate_verdict(bytes(self.utterance[-RATE * 2 * 4:]), silence >= 0.12 or age >= 1.6)
            if verdict is None:
                return False                                      # still checking
            if verdict == "owner":
                self.confirmed = True
                return True
            if verdict == "wait":
                return False
            self._drop()                                          # someone else, music, or learning his voice
            return False
        # No speech (yet). While the sound goes on, a voice may still begin (a slow, breathy start; a bump and then
        # words): wait. Dropped once the sound has stopped, or has gone on for 1.5 s without a word (a fan, a hum).
        if silence >= 0.12 or age >= 1.5:
            self._drop()
        return False

    def _gate_verdict(self, pcm: bytes, final: bool) -> str | None:
        if not self.gate_in_thread:
            return self.gate(pcm, final)
        with self._lock:
            if self._gating == self.turn_started:
                if self._gate_result is None:
                    return None
                verdict, self._gating, self._gate_result = self._gate_result, None, None
                return verdict
            self._gating, self._gate_result = self.turn_started, None
        threading.Thread(target=self._run_gate, args=(pcm, final, self.turn_started), daemon=True).start()
        return None

    def _run_gate(self, pcm: bytes, final: bool, started: float):
        try:
            verdict = self.gate(pcm, final)
        except Exception as e:                                    # noqa: BLE001  (never lock him out on a bug)
            log.warning("voice check failed: %s", e)
            verdict = "owner"
        with self._lock:
            if self._gating == started:                           # a newer turn's check is not overwritten
                self._gate_result = verdict

    def _drop(self):
        self.in_turn = False
        self.voice_streak = 0
        self.window.clear()
        tail = bytes(self.utterance[-1280 * 10:])                 # keep the last ~0.4 s as the lead-in of the next
        self.preroll.clear()                                      # turn: a word that starts right now is not clipped
        for i in range(0, len(tail) - 1279, 1280):
            self.preroll.append(tail[i:i + 1280])

    def _decide(self, pcm: bytes, started: float, voice_mark: float):
        try:
            if not has_speech(pcm):
                text = ""                                         # nothing to read: no recogniser run
            else:
                text = self.rec.text(pcm, self.language) if self.rec else None
        except Exception as e:
            log.debug("recogniser failed: %s", e)
            text = None
        with self._lock:
            # Only if nothing was said since the audio it read: a pause that was not the end gives no verdict.
            if self.in_turn and self.turn_started == started and self.last_voice == voice_mark and text is not None:
                self.verdict, self.verdict_text = classify(text), text
            self._deciding = False

    def _check_duck(self, pcm: bytes):
        if self.gate is not None and self.gate(pcm, True) != "owner":
            self.duck_check = "rejected"                          # not him (the TV, someone else): Rose carries on
            log.info("over Rose: not his voice, ignored")
            return
        try:
            text = self.rec.text(pcm, self.language) if (self.rec and has_speech(pcm)) else ""
        except Exception:
            text = ""
        self.duck_check = "speech" if is_interruption(text or "") else "backchannel"
        log.info("over Rose they said %r -> %s", text, self.duck_check)

    def _open(self, now: float, confirmed: bool = False):
        self.in_turn, self.turn_started, self.last_voice = True, now, now
        self.verdict, self.verdict_text = None, ""
        self.utterance = bytearray(b"".join(self.preroll))
        # Loud sound is not yet speech: the turn is held back (nothing sent, nothing read) until the voice detector
        # hears speech in it, or dropped if it doesn't.
        self.confirmed = confirmed
        self._vad_at = 0.0
        with self._lock:
            self._gating, self._gate_result = None, None

    def on_frame(self, pcm: bytes, rose_speaking: bool, now: float | None = None) -> list[str]:
        now = time.monotonic() if now is None else now
        x = np.frombuffer(pcm, dtype=np.int16)
        rms = float(np.sqrt(np.mean(x.astype(np.float32) ** 2))) if x.size else 0.0
        voice = rms > self.threshold()
        if not voice:                                        # follow the line noise; fall fast, rise slowly
            self.floor += (0.08 if rms < self.floor else 0.004) * (rms - self.floor)
        self.voice_streak = self.voice_streak + 1 if voice else 0
        self.window.append(voice)
        w = list(self.window)
        ev: list[str] = []
        if not self.in_turn:
            self.preroll.append(pcm)
            if self.rejecting:                                       # someone else talking over Rose: until it stops
                if not any(w[-10:]):
                    self.rejecting = False
                return ev
            if rose_speaking or self.ducked:
                if not self.ducked and sum(w[-8:]) >= 6:            # ~0.25 s of speech over him: pause his voice
                    self.ducked, self.duck_check, self.duck_voiced = True, None, 0
                    self.duck_audio = bytearray(b"".join(list(self.preroll)[-8:]))
                    ev.append("duck")
                    return ev
                if not self.ducked:
                    return ev
                self.duck_audio.extend(pcm)
                self.duck_voiced += voice
                quiet = not any(w[-6:])
                if self.duck_check == "rejected":                   # not his voice: carry on at once, ignore the rest
                    self.ducked, self.rejecting = False, True
                    return ev + ["unduck"]
                if self.duck_check == "backchannel" and quiet:      # it was an "mm-hm" and they stopped: carry on
                    self.ducked = False
                    return ev + ["unduck"]
                long_talk = self.duck_voiced >= 40                    # ~1.6 s of speech: clearly taking the turn, whatever was heard
                no_rec = (self.rec is None or self.rec.model is None) and sum(w) >= 19   # no recogniser: duration decides
                if self.duck_check == "speech" or long_talk or no_rec:
                    self.ducked = False                             # a real interruption: drop his sentence and listen
                    self._open(now, confirmed=True)                 # already read as words
                    self.utterance = bytearray(self.duck_audio)     # everything they said since he paused, not just the last 0.4 s
                    return ev + ["barge", "start", "audio"]
                if sum(w) >= 19 and self.duck_check is None:        # ~0.8 s of sound: words or just an "mm-hm"? check
                    self.duck_check = "pending"
                    threading.Thread(target=self._check_duck, args=(bytes(self.duck_audio),), daemon=True).start()
                if quiet and self.duck_check is None:               # a short sound that already stopped: carry on
                    self.ducked = False
                    return ev + ["unduck"]
                return ev
            if sum(w[-4:]) >= 3:                                     # he is silent: ~0.12 s of sound may start their turn
                self._open(now)
                if self._confirm(now, silence=0.0):
                    ev += ["start", "audio"]
            return ev
        # in their turn
        self.utterance.extend(pcm)
        if len(self.utterance) > RATE * 2 * 12:
            del self.utterance[: len(self.utterance) - RATE * 2 * 12]
        if not self.confirmed:
            if self._confirm(now, silence=0.0 if voice else now - self.last_voice):
                ev += ["start", "audio"]
            elif not self.in_turn:
                return ev                                           # it was only noise: nothing happened
            if voice:
                self.last_voice = now
            return ev
        ev.append("audio")
        if voice:
            if now - self.last_voice > 0.3:                 # they started again after a pause: reconsider
                with self._lock:
                    self.verdict, self.verdict_text = None, ""
            self.last_voice = now
            return ev
        silence = now - self.last_voice
        if silence >= CHECK_AFTER_S and self.verdict is None and not self._deciding and self.rec is not None:
            self._deciding = True
            tail = bytes(self.utterance[-RATE * 2 * 4:])     # the last ~4 s is enough to judge how it ends (and is fast)
            threading.Thread(target=self._decide, args=(tail, self.turn_started, self.last_voice), daemon=True).start()
        limit = WAIT[self.verdict]
        if self.verdict == "complete" and is_statement(self.verdict_text):
            limit += STATEMENT_EXTRA_S
        scale = pref_scale()
        limit *= scale
        if self.verdict is None and self._deciding:
            limit = CHECK_PENDING_S                          # a check is still running: don't guess, give it a moment
        if silence >= limit or silence >= 3.2 * max(1.0, scale):
            self.in_turn = False
            self.voice_streak = 0
            self.window.clear()
            self.preroll.clear()
            ev.append("end")
            log.info("turn over after %.1fs silence (%s: %r)", silence, self.verdict or "timing only", self.verdict_text[-60:])
        return ev

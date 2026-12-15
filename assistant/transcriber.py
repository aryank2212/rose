"""A better transcript of what he says to the Gemini voice brain.

Gemini Live hears his audio itself, but the words it writes down for him (its input transcription) come from a
separate, weaker recogniser: "exit card", "Let It Be Girl", Hindi in Devanagari. Those written words are what ROSE
keeps: the captions, the notch, the log, memory and chat search. So every finished spoken turn is transcribed again
here, and the better text replaces Gemini's:

- English (most turns): Whisper large-v3-turbo on this PC's GPU, primed with the names he uses (prompt.vocabulary).
- Hindi or Hinglish: Gemini Flash, asked to write it the way he types it, in Roman script. Never in offline mode.
- Anything unclear (noise, another language, nothing recognised): Gemini's own words stay.

TRANSCRIBER=auto (the default) | whisper (this PC only) | gemini (as before: Gemini Live's words only).
Every turn logs both versions ("transcript: …") so the choice can be checked.

The read-aloud test measures it on his own voice instead of guessing:
    .venv/bin/python transcriber.py record     # mutes ROSE, he reads 20 lines (about two minutes)
    .venv/bin/python transcriber.py score      # every engine on those clips, with word error rates
"""
import asyncio
import io
import json
import logging
import os
import re
import sys
import time
import wave
from dataclasses import dataclass

import config

log = logging.getLogger("rose.transcriber")
MODE = (config.TRANSCRIBER or "auto").lower()
RATE = 16000
MIN_S, MAX_S = 0.3, 60.0                   # shorter is a click, longer is not one turn
EN_SURE = 0.4                              # Whisper's own confidence that a turn is English
HINDI = {"hi", "ur", "pa", "mr", "ne"}     # what Whisper calls Hindi or Hinglish speech
DEVANAGARI = re.compile(r"[ऀ-ॿ؀-ۿ]")
TEST_DIR = config.DATA_DIR / "transcriber-test"

HINGLISH_PROMPT = """Transcribe exactly what the speaker says in this audio clip. He speaks English, Hindi or a mix
(Hinglish). Write Hindi words in Roman script the way people text in India ("kya kar raha hai", "nahi", "mujhe",
"bhai"), English words in normal English spelling. Never use Devanagari, never translate, never add anything.
Some names he uses, for spelling only: write one ONLY if you clearly hear that exact name, never because a word
sounds a bit like it: {names}.
Reply with the words only: no quotes, labels or notes. If there is no clear speech, reply with nothing."""


@dataclass
class Result:
    text: str                  # the transcript to keep
    source: str                # "whisper" | "gemini-flash" | "gemini-live"
    whisper: str = ""          # what Whisper heard, for the log
    language: str = ""         # Whisper's guess
    confidence: float = 0.0


def pick(live: str, whisper: str, language: str, confidence: float, hinglish: str = "", mode: str = MODE) -> Result:
    """Which transcript to keep for one turn. Pure, so the rules can be tested."""
    live, whisper, hinglish = (live or "").strip(), (whisper or "").strip(), (hinglish or "").strip()
    keep = Result(live, "gemini-live", whisper, language, confidence)
    if mode == "gemini":
        return keep
    if language in HINDI or DEVANAGARI.search(live):
        if hinglish and not DEVANAGARI.search(hinglish):
            return Result(hinglish, "gemini-flash", whisper, language, confidence)
        if mode == "whisper" and whisper:
            return Result(whisper, "whisper", whisper, language, confidence)
        return keep
    if whisper and (language == "en" and confidence >= EN_SURE or mode == "whisper"):
        return Result(whisper, "whisper", whisper, language, confidence)
    return keep


def wav_bytes(pcm: bytes, rate: int = RATE) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


class Transcriber:
    _shared = None

    @classmethod
    def shared(cls, client) -> "Transcriber":
        if cls._shared is None:
            cls._shared = cls(client)
        return cls._shared

    def __init__(self, client):
        self.client = client
        self.stt = None
        self._loading: asyncio.Future | None = None

    def enabled(self) -> bool:
        return MODE != "gemini"

    async def warm(self):
        """Load Whisper in the background (a few seconds); turns before it is ready keep Gemini's words."""
        if self.stt is not None or not self.enabled():
            return
        if self._loading is None:
            from prompt import vocabulary
            from stt import STT
            self._loading = asyncio.ensure_future(asyncio.to_thread(STT.shared, vocabulary()))
        try:
            self.stt = await self._loading
        except Exception as e:                                  # no Whisper: Gemini's words stay
            log.warning("transcriber: Whisper did not load (%s); keeping Gemini's transcripts", str(e)[:120])

    async def hinglish(self, pcm: bytes) -> str:
        """Gemini Flash's Roman-script transcript, for Hindi and Hinglish turns ('' if it can't)."""
        import privacy
        if MODE == "whisper" or self.client is None or privacy.offline():
            return ""
        from google.genai import types
        from prompt import personal_vocabulary
        import llm
        names = ", ".join(personal_vocabulary()[:30]) or "none"
        contents = [types.Part.from_bytes(data=wav_bytes(pcm), mime_type="audio/wav"),
                    HINGLISH_PROMPT.format(names=names)]
        try:
            _, text = await llm.hedged(self.client, config.HYBRID_MODELS, contents,
                                       types.GenerateContentConfig(temperature=0.0), hedge_s=3.0, timeout=12.0)
        except Exception as e:
            log.info("transcriber: no Hinglish transcript (%s)", str(e)[:100])
            return ""
        return re.sub(r"\s+", " ", text).strip().strip('"')

    async def turn(self, pcm: bytes, live_now) -> Result | None:
        """The transcript to keep for one finished turn, or None to leave Gemini's words. `live_now()` returns
        Gemini's transcript as it is when this runs (it keeps arriving while Whisper works)."""
        secs = len(pcm) / 2 / RATE
        if not self.enabled() or not MIN_S <= secs <= MAX_S:
            return None
        if self.stt is None:
            if self._loading is None:
                asyncio.ensure_future(self.warm())
            return None
        t0 = time.monotonic()
        try:
            text, lang, prob = await asyncio.to_thread(self.stt.transcribe_info, pcm, None)
        except Exception as e:
            log.warning("transcriber: Whisper failed (%s)", str(e)[:120])
            return None
        hinglish = ""
        if lang in HINDI or DEVANAGARI.search(live_now() or ""):
            hinglish = await self.hinglish(pcm)
        r = pick(live_now(), text, lang, prob, hinglish)
        log.info("transcript (%.1fs audio, %.2fs): gemini=%r | whisper=%r [%s %.2f]%s -> %s", secs,
                 time.monotonic() - t0, (live_now() or "").strip()[:160], text[:160], lang, prob,
                 f" | flash={hinglish[:160]!r}" if hinglish else "", r.source)
        return r



# ---- the read-aloud test ----------------------------------------------------------------------------------------------
LINES = [
    ("Open YouTube and play the latest Fireship video.", "en"),
    ("Tell Arjun I'll be late for the RedClove call.", "en"),
    ("What's the disk usage on Anton right now?", "en"),
    ("Set an alarm for six thirty tomorrow morning.", "en"),
    ("Search my chats for what Sara said about the DBMS notes.", "en"),
    ("Mute yourself and open the second tab.", "en"),
    ("Start a focus session for fifty minutes.", "en"),
    ("Read my WhatsApp messages from Dev.", "en"),
    ("Explain runtime polymorphism in C plus plus with an example.", "en"),
    ("Is Hermes still running on Anton, and is the Jellyfin container up?", "en"),
    ("Switch to Qwen, the internet is slow.", "en"),
    ("Add pricing page to the RedClove launch project, due Friday.", "en"),
    ("What did I ask ChatGPT about the Legacy journal?", "en"),
    ("Install btop with pacman on Omarchy.", "en"),
    ("Play Violent Crimes by Kanye on Spotify.", "en"),
    ("Bhai kal ka DSA quiz kitne baje hai?", "hinglish"),
    ("Mujhe subah saat baje utha dena.", "hinglish"),
    ("Arjun ko bol de main das minute mein aa raha hu.", "hinglish"),
    ("Aaj ka plan kya hai, kuch pending hai kya?", "hinglish"),
    ("Yaar ye code chal nahi raha, error dekh le zara.", "hinglish"),
]
# Hinglish has no fixed spelling: these count as the same word.
SPELLINGS = {"nhi": "nahi", "nahin": "nahi", "nai": "nahi", "hoon": "hu", "hun": "hu", "hai": "hai", "he": "hai",
             "h": "hai", "kia": "kya", "mai": "main", "me": "mein", "mai'n": "main", "ye": "yeh", "yah": "yeh",
             "bol": "bol", "boldo": "bol", "dena": "dena", "baje": "baje", "bje": "baje", "saath": "saat",
             "yar": "yaar", "jara": "zara", "jra": "zara", "plz": "please"}
NUMBERS = {"6:30": "six thirty", "50": "fifty", "10": "das", "7": "saat", "c++": "c plus plus"}


def normalise(text: str, hinglish: bool) -> list[str]:
    t = text.lower()
    for k, v in NUMBERS.items():
        t = t.replace(k, v)
    words = re.findall(r"[a-z0-9'ऀ-ॿ]+", t)
    return [SPELLINGS.get(w, w) for w in words] if hinglish else words


def wer(ref: str, hyp: str, hinglish: bool = False) -> float:
    """Word error rate: edits to turn the transcript into the reference, per reference word."""
    r, h = normalise(ref, hinglish), normalise(hyp, hinglish)
    if not r:
        return 0.0 if not h else 1.0
    d = list(range(len(h) + 1))
    for i, rw in enumerate(r, 1):
        prev, d[0] = d[0], i
        for j, hw in enumerate(h, 1):
            prev, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, prev + (rw != hw))
    return d[len(h)] / len(r)


def _ctl(cmd: str) -> str:
    import socket
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(5)
            s.connect(str(config.STATE_DIR / "ctl.sock"))
            s.sendall(cmd.encode() + b"\n")
            return s.recv(4096).decode(errors="replace").strip()
    except OSError:
        return ""


def record():
    """Mute ROSE, record him reading each line (Enter to start, Enter to stop), restore ROSE."""
    import numpy as np
    import sounddevice as sd
    TEST_DIR.mkdir(parents=True, exist_ok=True)
    os.chmod(TEST_DIR, 0o700)
    before = _ctl("mute status")
    if before:
        _ctl("mute on")
        print("ROSE is muted while you read (it won't act on these lines).")
    print(f"Read each line in your normal voice, like you talk to ROSE. {len(LINES)} lines, about two minutes.\n")
    done = []
    try:
        for i, (line, kind) in enumerate(LINES, 1):
            input(f"[{i}/{len(LINES)}] Press Enter, then read:\n    {line}\n")
            chunks = []
            with sd.InputStream(samplerate=RATE, channels=1, dtype="int16",
                                callback=lambda data, *_: chunks.append(bytes(data))):
                input("    recording… press Enter when you've finished the line.")
            pcm = b"".join(chunks)
            if len(pcm) < RATE * 2 * 0.3:
                print("    (too short, skipped)\n")
                continue
            peak = int(np.abs(np.frombuffer(pcm, np.int16)).max())
            (TEST_DIR / f"{i:02d}.wav").write_bytes(wav_bytes(pcm))
            done.append({"file": f"{i:02d}.wav", "text": line, "kind": kind})
            print(f"    saved ({len(pcm) / 2 / RATE:.1f}s{', very quiet' if peak < 1500 else ''})\n")
    finally:
        (TEST_DIR / "lines.json").write_text(json.dumps(done, indent=1))
        if before == "listening":
            _ctl("mute off")
            print("ROSE is listening again.")
    print(f"\n{len(done)} clips in {TEST_DIR}. Now run:  .venv/bin/python transcriber.py score")


async def _live_transcripts(client, clips: list[bytes]) -> list[str]:
    """What Gemini Live's own transcription writes for each clip: the baseline ROSE used until now."""
    from google.genai import types
    cfg = types.LiveConnectConfig(
        response_modalities=["AUDIO"], system_instruction="Reply with the single word: okay.",
        input_audio_transcription=types.AudioTranscriptionConfig(language_codes=["en-IN", "en-US"]),
        realtime_input_config=types.RealtimeInputConfig(
            automatic_activity_detection=types.AutomaticActivityDetection(disabled=True)))
    out = []
    async with client.aio.live.connect(model=config.LIVE_MODEL, config=cfg) as s:
        for pcm in clips:
            await s.send_realtime_input(activity_start=types.ActivityStart())
            for i in range(0, len(pcm), 1280):
                await s.send_realtime_input(audio=types.Blob(data=pcm[i:i + 1280], mime_type=f"audio/pcm;rate={RATE}"))
            await s.send_realtime_input(activity_end=types.ActivityEnd())
            heard = ""
            async for m in s.receive():
                sc = m.server_content
                if sc and sc.input_transcription and sc.input_transcription.text:
                    heard += sc.input_transcription.text
                if sc and sc.turn_complete:
                    break
            out.append(heard.strip())
    return out


def score():
    """Every engine on the recorded clips: word error rate per engine, English and Hinglish lines apart."""
    from google import genai
    from stt import STT
    from prompt import vocabulary
    meta = json.loads((TEST_DIR / "lines.json").read_text())
    clips = []
    for m in meta:
        with wave.open(str(TEST_DIR / m["file"]), "rb") as w:
            clips.append(w.readframes(w.getnframes()))
    client = genai.Client(api_key=config.GEMINI_API_KEY) if config.GEMINI_API_KEY else None
    stt = STT.shared(vocabulary())
    t = Transcriber(client)
    t.stt = stt
    results: dict[str, list[str]] = {"gemini-live (before)": [], "whisper, English only": [],
                                     "whisper, any language": [], "gemini-flash Hinglish": [], "ROSE now (auto)": []}
    live = asyncio.run(_live_transcripts(client, clips)) if client else [""] * len(clips)
    for i, (m, pcm) in enumerate(zip(meta, clips)):
        en = stt.transcribe_info(pcm, "en")[0]
        anyl, lang, prob = stt.transcribe_info(pcm, None)
        flash = asyncio.run(t.hinglish(pcm)) if client else ""
        auto = pick(live[i], anyl, lang, prob, flash if (lang in HINDI or DEVANAGARI.search(live[i])) else "", "auto").text
        for k, v in zip(results, (live[i], en, anyl, flash, auto)):
            results[k].append(v)
    rows = []
    for engine, outs in results.items():
        per = [(wer(m["text"], o, m["kind"] == "hinglish"), m["kind"]) for m, o in zip(meta, outs)]
        en = [w for w, k in per if k == "en"]
        hi = [w for w, k in per if k == "hinglish"]
        avg = lambda xs: f"{100 * sum(xs) / len(xs):5.1f}%" if xs else "   - "
        rows.append((engine, avg(en), avg(hi), avg([w for w, _ in per])))
    report = ["Word error rate (lower is better)", f"{'engine':26} {'English':>8} {'Hinglish':>9} {'all':>7}"]
    report += [f"{e:26} {a:>8} {b:>9} {c:>7}" for e, a, b, c in rows]
    report.append("")
    for i, m in enumerate(meta):
        report.append(f"[{m['file']}] {m['text']}")
        for engine, outs in results.items():
            report.append(f"    {engine:24} {outs[i]}")
    text = "\n".join(report)
    (TEST_DIR / "report.txt").write_text(text)
    print(text)
    print(f"\nSaved to {TEST_DIR / 'report.txt'}")


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    {"record": record, "score": score}.get((sys.argv[1:] or [""])[0], lambda: print(__doc__))()

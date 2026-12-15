"""The better transcript (transcriber.py), the Gemini session keepalive and turn capture (brain_gemini.py), the
promise check that nudges the model, and "sir" in the instructions. No network, no GPU: Whisper and Gemini are faked."""
import asyncio
import io
import json
import os
import sys
import tempfile
import time
import wave
from pathlib import Path

T = tempfile.mkdtemp()
os.environ["XDG_DATA_HOME"] = T
os.environ["ROSE_INTERACTION"] = f"{T}/interaction.json"
os.environ["TRANSCRIBER"] = "auto"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import brain_gemini as BG  # noqa: E402
import interaction  # noqa: E402
import prompt  # noqa: E402
import transcriber as TR  # noqa: E402

fails = 0


def check(name, ok):
    global fails
    print(("PASS " if ok else "FAIL ") + name)
    fails += not ok


# ---- which transcript is kept --------------------------------------------------------------------------------------
r = TR.pick("Tell a Niket I'll be late", "Tell Arjun I'll be late", "en", 0.98)
check("English: Whisper's words replace Gemini's", r.text == "Tell Arjun I'll be late" and r.source == "whisper")
check("…not when Whisper isn't sure it's English", TR.pick("open youtube", "oh pen you tube", "en", 0.2).source == "gemini-live")
check("…nor when Whisper heard nothing", TR.pick("open youtube", "", "en", 0.99).text == "open youtube")
r = TR.pick("भाई कल का क्विज़", "By CalCar quiz", "en", 0.9, "Bhai kal ka quiz")
check("Hindi (Gemini wrote Devanagari): the Roman-script Hinglish is kept", r.text == "Bhai kal ka quiz" and r.source == "gemini-flash")
check("…and when Whisper says Hindi", TR.pick("bhai kal", "भाई कल", "hi", 0.9, "bhai kal ka quiz").source == "gemini-flash")
check("…a Hinglish transcript still in Devanagari is not kept", TR.pick("bhai", "भाई", "hi", 0.9, "भाई कल").source == "gemini-live")
check("…no Hinglish transcript: Gemini's words stay", TR.pick("bhai kal", "भाई कल", "hi", 0.9, "").source == "gemini-live")
check("another language (noise): Gemini's words stay", TR.pick("okay", "はい", "ja", 0.7).source == "gemini-live")
check("TRANSCRIBER=gemini: as before", TR.pick("a", "b", "en", 1.0, mode="gemini").text == "a")
check("TRANSCRIBER=whisper: Whisper always, even for Hindi", TR.pick("a", "भाई", "hi", 0.9, "", mode="whisper").text == "भाई")

# ---- word error rate for the read-aloud test ------------------------------------------------------------------------
check("same words, different punctuation: no errors", TR.wer("Open YouTube, now!", "open youtube now") == 0)
check("one wrong word in four", abs(TR.wer("open the second tab", "open the secant tab") - 0.25) < 1e-9)
check("Hinglish spellings count as the same word", TR.wer("Yaar ye code chal nahi raha", "yar ye code chal nhi raha", True) == 0)
check("Devanagari for a Hinglish line counts as wrong", TR.wer("Bhai kal ka quiz", "भाई कल का क्विज़", True) == 1)
check("numbers are words", TR.wer("Set an alarm for six thirty", "set an alarm for 6:30") == 0)
w = wave.open(io.BytesIO(TR.wav_bytes(b"\x00\x01" * 1600)))
check("a turn becomes a valid 16 kHz WAV for Gemini", w.getframerate() == 16000 and w.getnframes() == 1600 and w.getnchannels() == 1)


# ---- one turn through the transcriber (Whisper and Gemini faked) ----------------------------------------------------
class FakeSTT:
    def __init__(self, out):
        self.out, self.calls = out, 0

    def transcribe_info(self, pcm, language=None):
        self.calls += 1
        return self.out


async def turns():
    t = TR.Transcriber(None)
    t.stt = FakeSTT(("Tell Arjun I'll be late", "en", 0.97))
    pcm = bytes(16000 * 2 * 2)                              # 2 s
    r = await t.turn(pcm, lambda: "Tell a Niket I'll be late")
    check("a finished turn gets Whisper's transcript", r and r.text == "Tell Arjun I'll be late")
    check("a click (too short) is left alone", await t.turn(bytes(3200), lambda: "x") is None and t.stt.calls == 1)

    asked = []

    async def fake_hinglish(pcm):
        asked.append(len(pcm))
        return "Mujhe subah saat baje utha dena"
    t.hinglish = fake_hinglish
    t.stt = FakeSTT(("मुझे सुबह सात बजे उठा देना", "hi", 0.95))
    r = await t.turn(pcm, lambda: "मुझे सुबह सात बजे")
    check("a Hindi turn is written in Roman script", r.text == "Mujhe subah saat baje utha dena" and asked)

    t2 = TR.Transcriber(None)
    started = []

    async def fake_warm():
        started.append(1)
    t2.warm = fake_warm
    check("before Whisper has loaded: Gemini's words stay, and it starts loading", await t2.turn(pcm, lambda: "x") is None)
    await asyncio.sleep(0)
    check("…loading was started", started == [1])

asyncio.run(turns())


# ---- the Gemini session: keepalive between turns, the turn's audio captured, the better words swapped in -----------
class FakeSession:
    def __init__(self):
        self.sent = []

    async def send_realtime_input(self, **kw):
        self.sent.append(next(iter(kw)) if "audio" not in kw else ("audio", len(kw["audio"].data)))


class FakeUI:
    def __init__(self):
        self.msgs = []

    def send(self, **m):
        self.msgs.append(m)


class FakeA:
    def __init__(self):
        self.user_utt = "Tell a Niket I'll be late"
        self.ui = FakeUI()

    def replace_user_words(self, text):
        self.user_utt = text
        self.ui.send(type="caption", who="you", text=text, new=False, replace=True)


async def session_flow():
    b = BG.GeminiBrain.__new__(BG.GeminiBrain)
    b.a = FakeA()
    b.mic_q = asyncio.Queue(maxsize=60)
    b._reconnect, b._last_input, b._turn_pcm, b._better = False, time.monotonic(), None, None
    b._sent_at, b._sent_kind = 0.0, ""

    class T:
        def enabled(self):
            return True

        async def turn(self, pcm, live_now):
            self.pcm = pcm
            return TR.Result("Tell Arjun I'll be late", "whisper")
    b.transcriber = T()
    s = FakeSession()
    task = asyncio.ensure_future(b._send_mic(s))
    b._enqueue(("keepalive", b""))
    await asyncio.sleep(0.01)
    check("between turns a keepalive sends 100 ms of silence", s.sent == [("audio", len(BG.SILENCE))] and len(BG.SILENCE) == 3200)
    b._enqueue(("start", b"\x01\x00" * 800))
    b._enqueue(b"\x02\x00" * 640)
    b._enqueue(("keepalive", b""))                          # mid-turn: must not be sent
    b._enqueue(b"\x03\x00" * 640)
    b._enqueue(("end", b""))
    await asyncio.sleep(0.01)
    check("…but never inside his turn", s.sent.count(("audio", len(BG.SILENCE))) == 1 and s.sent[-1] == "activity_end")
    check("the whole turn's audio (pre-roll and frames) goes to the transcriber",
          b._better is not None and await b._better and len(b.transcriber.pcm) == 1600 + 1280 + 1280)
    b._better = asyncio.ensure_future(b.transcriber.turn(b"", lambda: ""))
    await b._better_words()
    check("the better transcript replaces Gemini's (notch and memory read it)", b.a.user_utt == "Tell Arjun I'll be late")
    check("…and the window's caption is replaced, not appended to", b.a.ui.msgs[-1].get("replace") is True)
    task.cancel()

    b._last_input = time.monotonic() - BG.KEEPALIVE_S - 1
    ka = asyncio.ensure_future(b._keepalive())
    await asyncio.sleep(5.2)
    check("after a quiet minute a keepalive is queued", not b.mic_q.empty() and b.mic_q.get_nowait() == ("keepalive", b""))
    ka.cancel()
    b.a.speaking = lambda: True
    b._last_input = time.monotonic() - BG.KEEPALIVE_S - 1
    ka = asyncio.ensure_future(b._keepalive())
    await asyncio.sleep(5.2)
    check("…but not while ROSE is answering", b.mic_q.empty())
    ka.cancel()

asyncio.run(session_flow())

# ---- Rose Notch says "Reconnecting" when the voice connection stays down ---------------------------------------------
import base  # noqa: E402
fake = type("A", (), {"_offline_at": 0.0, "offline_long": base.Assistant.offline_long})()
check("a dropped connection isn't shown at once (a quick resume shows nothing)", not fake.offline_long("offline", 100.0)
      and not fake.offline_long("offline", 102.5))
check("…but after 3 s the notch says Reconnecting", fake.offline_long("offline", 103.5))
check("…and stops the moment ROSE is back", not fake.offline_long("idle", 104.0) and fake._offline_at == 0.0)
check("…a new drop starts the wait again", not fake.offline_long("offline", 200.0) and fake.offline_long("offline", 203.1))

# ---- "<no speech>": Gemini's way of staying silent is never played, shown or remembered ---------------------------
class Speaker:
    def __init__(self):
        self.played, self.cleared = [], 0

    def write(self, pcm):
        self.played.append(pcm)

    def clear(self):
        self.cleared += 1


async def silences():
    def brain():
        b = BG.GeminiBrain.__new__(BG.GeminiBrain)
        b.a = SimpleA()
        b._gate, b._held, b._turn_no, b.turn_said, b._sent_at = None, [], 0, "", 0.0
        return b

    class SimpleA:
        def __init__(self):
            self.loop = asyncio.get_running_loop()
            self.speaker, self.captions = Speaker(), []
            self.mute_output = self.muted = self.awaiting = False

        def caption(self, who, text):
            self.captions.append(text)

    b = brain()
    b._on_words("<no speech>{pause}")
    b._on_audio(b"\x01" * 960)
    check("a '<no speech>' turn plays nothing and shows nothing", b.a.speaker.played == [] and b.a.captions == []
          and b._end_model_turn() is True)
    b = brain()
    b._on_audio(b"\x01" * 960)                              # audio first, then the marker in two pieces
    b._on_words("<no spe")
    b._on_audio(b"\x02" * 960)
    b._on_words("ech detected>")
    check("…also when the audio comes first and the marker in pieces", b.a.speaker.played == [] and b._gate == "silent")
    b = brain()
    b._on_audio(b"\x01" * 960)
    b._on_words("Opening ")
    b._on_audio(b"\x02" * 960)
    b._on_words("YouTube.{pause}")
    check("an answer plays at once, in order, its caption without markup",
          b.a.speaker.played == [b"\x01" * 960, b"\x02" * 960] and "".join(b.a.captions) == "Opening YouTube.")
    b = brain()
    b._on_audio(b"\x01" * 960)
    await asyncio.sleep(BG.HOLD_S + 0.1)
    check("audio whose words never come still plays (after a quarter second)", b.a.speaker.played == [b"\x01" * 960])

asyncio.run(silences())

# ---- the promise check (nudges the model when it says it'll act but doesn't) ------------------------------------------
false_alarms = ["Encapsulation is the bundling of data and the methods that operate on it into a single unit.",
                "Everything is running smoothly on your PC. Have a great time, and see you later!",
                "Got it. I'll keep things casual and mirror your style.",
                "Understood, sir. I'll remain on standby for your next command.",
                "Understood, I'll send the corrected list of birthdays tomorrow.",
                "Creating a neural network in C allows for precise control over memory and execution.",
                "Fair enough, tell me what you need done and I'll handle it straight up.",
                "Got it. If you're away and I send any messages, I'll make sure you get updated on them.",
                "I will let you know as soon as any new messages arrive."]
check("explanations, manners and later plans are not promises", not any(BG.promised_but_idle(x) for x in false_alarms))
real = ["Opening YouTube now.", "I'll open YouTube for you.", "Let me check your calendar.", "On it, searching for flights.",
        "Got it. I'll send the message to Sara.", "Sure, let me look that up.", "Handing this to Claude now."]
check("…while real promises to act now still are", all(BG.promised_but_idle(x) for x in real))

# ---- "sir" in the instructions follows what he asked to be called ---------------------------------------------------
text = 'say "Pardon me, sir?" or confirm ("The DSA sheet, sir?"). "Done, sir." Don\'t call him sir.'
check("with the default address, the butler's lines stay", interaction.address_examples(text) == text)
d = dict(interaction.DEFAULTS, persona="friend", address="")
Path(f"{T}/interaction.json").write_text(json.dumps(d))
interaction._cache = None
out = interaction.address_examples(text)
check("a friend's instructions have no ', sir' lines", out == 'say "Pardon me?" or confirm ("The DSA sheet?"). "Done." Don\'t call him sir.')
d.update(address="Aryan")
Path(f"{T}/interaction.json").write_text(json.dumps(d))
interaction._cache = None
check("…or his name, if that's what he asked for", '"Done, Aryan."' in interaction.address_examples(text))

# ---- his vocabulary for Whisper ---------------------------------------------------------------------------------------
vocab = Path(T) / "rose" / "vocabulary.txt"
vocab.parent.mkdir(parents=True, exist_ok=True)
prompt.VOCAB_FILE = vocab
vocab.write_text("# people\nArjun, Sara\nAnton\nArjun\n")
check("his names are read (notes skipped, no repeats)", prompt.personal_vocabulary() == ["Arjun", "Sara", "Anton"])
v = prompt.vocabulary()
check("…and come last, where Whisper keeps them", v.endswith("Names: Arjun, Sara, Anton.") and len(v) <= 650)

print("ALL PASSED" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)

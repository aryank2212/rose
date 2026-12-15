"""The scam guard, searching his chats, the phone handoff, PC heat and battery, the voice lock that keeps learning,
voice notes written out, and his own WhatsApp messages learned from. Throw-away files; nothing real is sent."""
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

import numpy as np

T = tempfile.mkdtemp()
for k, v in {"ROSE_CHATS_DB": "chats.db", "ROSE_MYSTYLE": "mystyle.json", "ROSE_PROMISES": "promises.json",
             "ROSE_VOICEPRINT": "vp.npz", "ROSE_SPEAKER_MODEL": "none.onnx", "ROSE_INTERACTION": "i.json",
             "ROSE_MEMORY_DB": "memory.db"}.items():
    os.environ[k] = f"{T}/{v}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import chatsearch  # noqa: E402
import config  # noqa: E402
import handoff  # noqa: E402
import health  # noqa: E402
import mystyle  # noqa: E402
import notifications as N  # noqa: E402
import promises  # noqa: E402
import scamguard  # noqa: E402

fails = 0


def check(name, ok):
    global fails
    print(("PASS " if ok else "FAIL ") + name)
    fails += not ok


# ---- scam guard -------------------------------------------------------------------------------------------------------
for t in ("bhai jo otp aaya hai wo bhej de jaldi", "Congratulations! You have won an iPhone, claim your prize at http://amaz0n-gift.xyz",
          "Your SBI account will be blocked today, update KYC http://sbi-kyc-update.in", "Earn 5000 daily from home, part time job",
          "free reels followers https://bit.ly/3xYz", "Pay ₹99 processing fee to release your refund"):
    check(f"a scam: {t[:40]!r}", scamguard.check(t))
for t in ("Your OTP is 482913. Do not share it with anyone.", "check this out https://github.com/aryan/redclove", "kal milte hai",
          "https://www.instagram.com/p/abc", "notes bhej de DBMS ke"):
    check(f"not a scam: {t[:40]!r}", not scamguard.check(t))
n = N.Note(app="WhatsApp", title="Unknown", body="You have won a lottery! claim your prize now", platform="WhatsApp")
n.scam = scamguard.check(n.body)
text = N.announcement([n], "Aryan")
check("the announcement warns him plainly", "SCAM CHECK" in text and "don't open its links" in text)


async def seen():
    from types import SimpleNamespace
    handled = []

    async def notify(text):
        pass
    a = SimpleNamespace(loop=asyncio.get_running_loop(), client=object(),
                        dashboard=SimpleNamespace(prefs={"announce": True, "forward": True, "autoreply": True}),
                        dictation=SimpleNamespace(on=False), focus=SimpleNamespace(active=False),
                        calls=SimpleNamespace(audible=lambda: False), wake=SimpleNamespace(wake=lambda why: None), notify=notify)

    a.autoreply = SimpleNamespace(eligible=lambda note: True, take=lambda note, owner: handled.append(note.title))
    w = N.Notifications(a)
    N.BATCH_S = 0.05
    w.seen_note(N.Note(app="Google Chrome", title="Scammer", body="share the OTP you got, urgent", platform="WhatsApp"))
    w.seen_note(N.Note(app="Google Chrome", title="Anish", body="game khelega?", platform="WhatsApp"))
    await asyncio.sleep(0.2)
    return handled
check("a scam never gets an automatic reply", asyncio.run(seen()) == ["Anish"])

# ---- searching his chats ---------------------------------------------------------------------------------------------------
chatsearch.add("Arjun Rathour", [("Arjun Rathour", "Equity: 25 each for founders, 20 for the new member", 1794000000),
                                  ("Aryan Rajput", "theek hai, equity pe kal baat karte", 1794000100)], "test")
chatsearch.add("Sara", [("Sara", "DBMS notes bhej diye check kar", 1795000000)], "test")
r = chatsearch.search("equity split")
check("what someone said, with the chat and when", "Equity: 25 each" in r and "Arjun Rathour wrote" in r and "2026" in r)
config.USER_NAME = "Aryan"
r = chatsearch.search("equity")
check("his own lines are marked as his, not the other person's", "HE (the user) wrote: theek hai, equity" in r
      and "chat with Arjun Rathour" in r)
check("…by person", "DBMS" in chatsearch.search("notes", "Sara") and "Nothing" in chatsearch.search("notes", "Arjun"))
check("a repeat is stored once", chatsearch.add("Sara", [("Sara", "DBMS notes bhej diye check kar", 1)]) == 0)
check("the index is private", oct(os.stat(chatsearch.PATH).st_mode & 0o777) == "0o600")
check("nothing to look for", chatsearch.search("?").startswith("error"))
gpt = Path(T) / "chatgpt"
gpt.mkdir()
(gpt / "conversations-000.json").write_text(json.dumps([{"title": "Anton Media Stack", "create_time": 1781000000, "mapping": {
    "a": {"message": {"author": {"role": "system"}, "content": {"parts": ["You are ChatGPT"]}}},
    "b": {"message": {"author": {"role": "user"}, "create_time": 1781000001, "content": {"parts": ["how do I add jellyfin to anton"]}}},
    "c": {"message": {"author": {"role": "assistant"}, "create_time": 1781000002,
                      "content": {"parts": ["Use docker compose for jellyfin. " + "x" * 5000]}}},
    "d": {"message": None}}}]))
check("a ChatGPT export is indexed (his line and the answer, not the system prompt)", chatsearch.import_chatgpt(str(gpt)) == 2)
r = chatsearch.search("jellyfin")
check("…found as his own question, in a chat named after the conversation", "chat with ChatGPT: Anton Media Stack] HE (the user) wrote: how do I add jellyfin" in r
      and "ChatGPT wrote: Use docker compose" in r)
with chatsearch._lock:
    _d = chatsearch._db()
    _longest = _d.execute("SELECT max(length(text)) FROM msgs WHERE src='chatgpt'").fetchone()[0]
    _d.close()
check("…a long answer is kept short", _longest <= chatsearch.ANSWER_MAX)
check("…importing again adds nothing", chatsearch.import_chatgpt(str(gpt)) == 0)
(Path(T) / "grok-chat-item.js").write_text("window.YTD.grok_chat_item.part0 = " + json.dumps([
    {"grokChatItem": {"createdAt": "2026-04-12T10:00:00.000Z", "sender": {"name": "User"}, "message": "debate me on free will"}},
    {"grokChatItem": {"createdAt": "2026-04-12T10:00:05.000Z", "sender": {"name": "Agent"}, "message": "Free will is a useful fiction."}}]))
check("Grok chats from the X export", chatsearch.import_grok(T) == 2 and "HE (the user) wrote: debate me on free will" in chatsearch.search("free will", "Grok"))
chatsearch.add("ChatGPT: Equity offer", [("me", "draft an equity split message for arjun", 1796000000)], "chatgpt")
r = chatsearch.search("equity split")
check("people's chats come before his ChatGPT drafts", r.index("Arjun Rathour wrote") < r.index("ChatGPT: Equity offer"))
r = chatsearch.search("equity split", "ChatGPT")
check("…unless he asks about ChatGPT", "ChatGPT: Equity offer" in r and "Arjun Rathour wrote" not in r)
check("no Grok file: nothing", chatsearch.import_grok(str(gpt)) == 0)
import toolpick  # noqa: E402

def _picks_search(text):
    return any("search_chats" in names and pat.search(text) for pat, names in toolpick.GROUPS)


check("asking about ChatGPT or Grok chats reaches chat search", all(_picks_search(x) for x in (
    "what did I ask ChatGPT about anton", "maine chatgpt se kya pucha tha", "that debate with grok")))
check("…but not every mention of ChatGPT", not _picks_search("open chatgpt") and not _picks_search("is gpt-5 out"))

# ---- the phone handoff --------------------------------------------------------------------------------------------------------
sent = []
handoff._kde_device = lambda: ""
config.TELEGRAM_BOT_TOKEN, config.TELEGRAM_CHAT_ID = "x", "1"
import phone  # noqa: E402
phone.send = lambda text, token="": sent.append(("text", text))
handoff._telegram_file = lambda p, caption="": sent.append(("file", p.name)) or True
check("a link goes to Telegram without KDE Connect", "Telegram" in handoff.send("https://example.com/x") and sent[-1] == ("text", "https://example.com/x"))
f = Path(T) / "notes.pdf"
f.write_bytes(b"%PDF-1.4 test")
check("a file goes as a file", "notes.pdf" in handoff.send(str(f)) and sent[-1] == ("file", "notes.pdf"))
handoff._kde_device = lambda: "dev1"
handoff._kde = lambda dev, *args: sent.append(("kde", args)) or True
check("KDE Connect first when the phone is there", "KDE Connect" in handoff.send("https://example.com/y") and sent[-1][0] == "kde")
check("nothing to send", handoff.send(" ").startswith("error"))

# ---- PC heat and battery ---------------------------------------------------------------------------------------------------------
health.disks = lambda: []
health.memory_pct = lambda: 50
health.battery_health = lambda: 72
health.top_cpu = lambda: "chrome (180%)"
health.temps = lambda: {"cpu": 96.0, "gpu": 60.0}
first = [k for k, _ in health.problems()]
check("one hot reading is not a warning", "hot:cpu" not in first and "battery" in first)
second = dict(health.problems())
check("hot twice in a row is, with the busiest program", "hot:cpu" in second and "chrome (180%)" in second["hot:cpu"])
check("a worn battery is mentioned", "72%" in second["battery"])
health.temps = lambda: {"cpu": 60.0}
check("cooled down: no warning", "hot:cpu" not in dict(health.problems()))

# ---- the voice lock keeps learning -------------------------------------------------------------------------------------------------
import voicegate as V  # noqa: E402
g = V.Gate()
rng = np.random.default_rng(1)
base = rng.normal(size=64).astype(np.float32)
g.samples = [(base + 0.05 * rng.normal(size=64)).astype(np.float32) for _ in range(25)]
g.samples = [s / np.linalg.norm(s) for s in g.samples]
g.kind = "model"
g._fit()
vec = (base / np.linalg.norm(base)).astype(np.float32)
V.embed = lambda pcm, kind="": vec
long = np.zeros(int(2.5 * V.RATE), np.float32)
first_samples = [s.copy() for s in g.samples[:V.KEEP_ENROLLED]]
check("a clear turn of his, long enough, is learned", g._maybe_reinforce(long, g.threshold + 0.2, now=1000.0))
check("…but not again within ten minutes", not g._maybe_reinforce(long, g.threshold + 0.2, now=1200.0))
check("…nor a borderline one", not g._maybe_reinforce(long, g.threshold + 0.01, now=5000.0))
check("…nor a short one", not g._maybe_reinforce(long[:V.RATE], g.threshold + 0.2, now=6000.0))
for i in range(60):
    g._maybe_reinforce(long, g.threshold + 0.2, now=10000.0 + i * 700)
check("it never grows past the cap", len(g.samples) == V.MAX_SAMPLES)
check("his enrolment samples always stay", all(np.allclose(a, b) for a, b in zip(first_samples, g.samples[:V.KEEP_ENROLLED])))

# ---- voice notes written out -----------------------------------------------------------------------------------------------------------
import voicenotes  # noqa: E402
wav = Path(T) / "note.wav"
with wave.open(str(wav), "wb") as w:
    w.setnchannels(1)
    w.setsampwidth(2)
    w.setframerate(48000)
    w.writeframes((np.sin(np.arange(48000) / 10) * 8000).astype("<i2").tobytes())
ogg = Path(T) / "note.ogg"
subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-i", str(wav), str(ogg)], check=True)
pcm = voicenotes.decode(str(ogg))
check("a voice note is decoded to 16 kHz mono", abs(len(pcm) / 2 - voicenotes.RATE) < voicenotes.RATE * 0.1)


class FakeModel:
    def transcribe(self, x, **kw):
        return [type("S", (), {"text": " kal aata hu "})()], None
voicenotes._model = lambda: FakeModel()
check("…and written out", voicenotes.transcribe(str(ogg)) == "kal aata hu")
check("a missing file is just not written out", voicenotes.transcribe(str(Path(T) / "gone.ogg")) == "")

import ctl  # noqa: E402
got = []


async def voice():
    a = type("A", (), {})()
    a.messages = type("M", (), {"seen_note": lambda self, note: got.append(note)})()
    out = ctl.incoming_message(a, json.dumps({"app": "WhatsApp", "sender": "Rahul", "text": "sent a voice message",
                                              "audio": str(ogg)}))
    await asyncio.sleep(0.5)
    return out
check("a voice note from the notch is handled as a message", asyncio.run(voice()) == "ok"
      and got and got[0].body == "(voice message) kal aata hu")

# ---- his own WhatsApp messages ------------------------------------------------------------------------------------------------------------
check("a message he sent is learned", ctl.sent_message(json.dumps({"app": "WhatsApp", "chat": "Rahul", "text": "kal notes bhejta hu"})) == "ok"
      and "kal notes bhejta hu" in mystyle.examples("Rahul")[0])
check("…its promise is kept", any(r["who"] == "Rahul" for r in promises.open_rows()))
check("…and it's searchable", "kal notes bhejta hu" in chatsearch.search("notes", "Rahul"))
check("an empty one is refused", ctl.sent_message(json.dumps({"chat": "", "text": ""})).startswith("error"))

print("ALL PASSED" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)

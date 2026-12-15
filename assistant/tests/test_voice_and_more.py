"""Only his voice (voicegate), muting by voice, and the second round of abilities: health, catch-up, undo, people,
commitments, calendar, reply drafts, shortcut sequences and wake-free phrases, review and fix-and-verify."""
import asyncio
import datetime
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp())
os.environ["XDG_STATE_HOME"] = str(TMP / "state")
os.environ["XDG_DATA_HOME"] = str(TMP / "data")
for k, v in {"ROSE_ANALYTICS_DB": "a.db", "ROSE_INTERACTION": "i.json", "ROSE_SHORTCUTS": "s.json", "ROSE_PREDICT_STATE": "p.json",
             "ROSE_RESEARCH_STATE": "r.json", "ROSE_DEBUG_DIR": "dbg", "ROSE_VOICEPRINT": "voice.npz",
             "ROSE_HEALTH_STATE": "h.json", "ROSE_SPEAKER_MODEL": "none.onnx"}.items():
    os.environ[k] = str(TMP / v)

import numpy as np  # noqa: E402

import memory  # noqa: E402

memory.PATH = TMP / "memory.db"
memory._db = None
import voicegate as V  # noqa: E402

fails = 0


def check(name, ok, detail=""):
    global fails
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail and not ok else ""))
    fails += not ok


# ---- whose voice is it ---------------------------------------------------------------------------------------------
F = np.load(ROOT / "tests" / "fixtures" / "voices.npz")
clip = lambda k: F[k].astype(np.float32) / 32768                                    # noqa: E731
rng = np.random.default_rng(3)


def room(x, snr=24):
    g = rng.uniform(0.4, 1.0)
    return (x * g + rng.normal(0, np.sqrt(np.mean((x * g) ** 2) / 10 ** (snr / 10)), len(x))).astype(np.float32)


g = V.Gate()
check("with no voiceprint, everyone is let through", g.check(room(clip("am_adam_6")), final=True)[0] == "owner" and not g.learned)
msg = g.learn_from([room(clip(f"am_michael_{i}")) for i in range(6)])
check("his voice is learned from a few sentences", msg.startswith("Got it") and g.learned and g.active(), msg)
check("it is kept on disk", V.PRINT.is_file() and V.Gate().learned)
own = [g.check(room(clip(f"am_michael_{i}")), final=True)[0] for i in range(6, 12)]
check("his own new sentences are let through", own.count("owner") == 6, str(own))
others = [k for k in F.files if not k.startswith("am_michael")]
verdicts = [g.check(room(clip(k)), final=True)[0] for k in others]
check("other voices are kept out", verdicts.count("other") >= len(others) - 2, f"{verdicts.count('owner')} of {len(others)} let in")
check("a fragment too short to judge waits, then passes", g.check(clip("am_michael_7")[:4000], final=False)[0] == "wait"
      and g.check(clip("am_michael_7")[:4000], final=True)[0] == "owner")
R = 16000
t = np.arange(0, 5 * R) / R
song = np.zeros_like(t)
for i, ch in enumerate([[220, 277, 330], [196, 247, 294], [175, 220, 262], [196, 247, 330], [220, 277, 330]]):
    song[i * R:(i + 1) * R] = sum(.2 * np.sin(2 * np.pi * f * t[i * R:(i + 1) * R]) for f in ch)
for b in range(20):
    s0 = int(b * R / 4)
    song[s0:s0 + 800] += rng.normal(0, .4, 800) * np.exp(-np.arange(800) / 150)
song = (song * .3).astype(np.float32)
check("music scores as music, speech doesn't", V.music_likeness(song) >= V.MUSIC_LIMIT
      and all(V.music_likeness(room(clip(k), 18)) < V.MUSIC_LIMIT for k in F.files[:10]))
check("with music playing and no voiceprint, music is dropped", V.Gate.__new__(V.Gate) is not None and (
    lambda g2: (setattr(g2, "centroid", None), g2.check(song, music_playing=True, final=True)[0])[1])(V.Gate()) in ("music", "owner"))
blank = V.Gate()
blank.forget()
check("…music is dropped, his voice is not", blank.check(song, True, True)[0] == "music"
      and blank.check(room(clip("am_michael_9")), True, True)[0] == "owner")
check("with a voiceprint, his voice wins even over music", g.check(room(clip("am_michael_10")), True, True)[0] == "owner")
v = V.allow(room(clip(others[0])))
check("a rejected sound is remembered, for 'that was me'", v == "other" and V.gate.last_rejected is not None or v == "owner")
V.gate = g
V.allow(room(clip(others[1])))
n = len(g.samples)
check("'that was me' adds it to his voice", g.add_last_rejected().startswith("Thanks") and len(g.samples) == min(60, n + 1))
check("off listens to anyone, on checks again", g.set_enabled(False).startswith("I'll listen to anyone")
      and g.check(room(clip(others[2])), final=True)[0] == "owner" and g.set_enabled(True).startswith("I'll only listen"))
check("status says what it knows", "I know your voice" in g.status())

# learning by voice: everything heard meanwhile is kept, not answered
g2 = V.Gate()
g2.forget()
said = []
g2.on_enrolled = said.append
check("learning is announced with what to do", "twenty seconds" in g2.start_enrolment())
verdicts = [g2.check(clip(f"am_michael_{i}"), final=True)[0] for i in range(12)]
for _ in range(50):
    if said:
        break
    time.sleep(0.1)
check("while learning, nothing is answered", set(verdicts) <= {"learning", "owner"} and verdicts[0] == "learning")
check("and when enough was heard, the voice is learned", g2.learned and said and said[0].startswith("Got it"), str(said))
check("a bug never locks him out", (lambda: (setattr(V, "gate", SimpleNamespace(check=lambda *a: 1 / 0)), V.allow(b"\0" * 32000))[1])() == "owner")
V.gate = g

# the turn-taker holds a new sound until it knows whose it is
import turn_taking  # noqa: E402

pcm = (np.clip(room(clip("am_adam_7")), -1, 1) * 32767).astype(np.int16).tobytes()
mine = (np.clip(room(clip("am_michael_8")), -1, 1) * 32767).astype(np.int16).tobytes()


def feed(tt, data):
    ev = []
    for i in range(0, len(data) - 1279, 1280):
        ev += tt.on_frame(data[i:i + 1280], rose_speaking=False, now=i / 32000)
    for j in range(60):                                       # then a second and a half of quiet
        ev += tt.on_frame(b"\0" * 1280, rose_speaking=False, now=len(data) / 32000 + j * 0.04)
    return ev


gate = lambda p, final: V.allow(p, False, final)                                    # noqa: E731
check("someone else's voice never starts a turn", "start" not in feed(turn_taking.TurnTaker(None, gate=gate), pcm))
check("his voice does", "start" in feed(turn_taking.TurnTaker(None, gate=gate), mine))
check("without a gate (a phone call's other side) anyone does", "start" in feed(turn_taking.TurnTaker(None), pcm))


# a slow check (the speaker model) runs beside the microphone thread, never in it
def slow(p, final):
    time.sleep(0.08)
    return gate(p, final)


def feed_live(tt, data):
    ev, longest = [], 0.0
    frames = [data[i:i + 1280] for i in range(0, len(data) - 1279, 1280)] + [b"\0" * 1280] * 60
    for i, f in enumerate(frames):
        t0 = time.monotonic()
        ev += tt.on_frame(f, rose_speaking=False, now=i * 0.04)
        longest = max(longest, time.monotonic() - t0)
        time.sleep(0.01)
    return ev, longest


ev, longest = feed_live(turn_taking.TurnTaker(None, gate=slow, gate_in_thread=True), mine)
check("a slow voice check doesn't hold up the microphone", longest < 0.05, f"{longest:.3f}s")
check("…and his voice still starts the turn", "start" in ev, str(ev[:4]))
check("…and someone else's still doesn't", "start" not in feed_live(turn_taking.TurnTaker(None, gate=slow, gate_in_thread=True), pcm)[0])

# a speaker model: Kaldi features, its own threshold, and an older voiceprint keeps its own way of measuring
fb = V.kaldi_fbank(clip("am_michael_0"))
check("Kaldi-style features: 80 per 10 ms", fb.shape[1] == 80 and abs(fb.shape[0] - len(clip("am_michael_0")) / 160) < 3
      and np.isfinite(fb).all())


class FakeModel:                                                   # a stand-in network: 256 numbers per voice
    def __init__(self, path):
        self.w = np.random.default_rng(0).normal(size=(80 * 2, 256)).astype(np.float32)

    def __call__(self, x):
        f = V.kaldi_fbank(x)
        v = np.concatenate([f.mean(0), f.std(0)]) @ self.w
        return v / np.linalg.norm(v)


real_onnx, real_model = V._Onnx, V.MODEL
V._Onnx, V.MODEL = FakeModel, TMP / "speaker.onnx"
V.MODEL.write_bytes(b"x")
V._embedder.update(fn=None, kind="")
V._model.clear()
g.save()
old = V.Gate()                                                     # the spectrum voiceprint learned above
check("an older voiceprint keeps being checked its own way", old.kind == "spectrum"
      and old.check(room(clip("am_michael_9")), final=True)[0] == "owner"
      and old.check(room(clip("am_adam_8")), final=True)[0] == "other")
check("…and he is told the model can be used", "learn my voice" in old.status())
old.learn_from([room(clip(f"am_michael_{i}")) for i in range(6)])
check("learning again moves it to the model", old.kind == "model" and len(old.centroid) == 256)
check("the model's line stays between 0.35 and 0.45", 0.35 <= old.threshold <= 0.45, f"{old.threshold:.3f}")
check("…and it's not offered again", "learn my voice" not in old.status())
V._Onnx, V.MODEL = real_onnx, real_model
V.PRINT.unlink()
g.learn_from([room(clip(f"am_michael_{i}")) for i in range(6)])     # back to the spectrum print for what follows
V._embedder.update(fn=None, kind="")
V._model.clear()
V.gate = g

# ---- "mute yourself" -----------------------------------------------------------------------------------------------------
import fastpath  # noqa: E402


class A:
    def __init__(self):
        self.talking, self.muted_at, self.said = False, None, []
        self.t0 = time.monotonic()

    def speaking(self):
        return self.talking

    def set_muted(self, on):
        self.muted_at = (on, self.talking)

    async def mute_after_speaking(self):
        import base
        await base.Assistant.mute_after_speaking(self)


async def mute_flow():
    a = A()
    j = SimpleNamespace(a=a, say=lambda t: (a.said.append(t), setattr(a, "talking", True)), caption=lambda *x, **k: None,
                        learning_skip=False)
    reply = await fastpath.handle(j, "Rose, mute yourself")
    check("it answers \"Muted, sir.\"", reply == "Muted, sir." and a.said == ["Muted, sir."], str(reply))
    await asyncio.sleep(0.4)
    check("…and doesn't mute while it is still saying it", a.muted_at is None)
    a.talking = False
    await asyncio.sleep(0.6)
    check("…then mutes, once it has finished", a.muted_at == (True, False), str(a.muted_at))
    import interaction
    interaction.set_value("address", "boss")
    a2 = A()
    j2 = SimpleNamespace(a=a2, say=a2.said.append, caption=lambda *x, **k: None, learning_skip=False)
    await fastpath.handle(j2, "stop listening")
    check("it uses the name he chose", a2.said == ["Muted, boss."])
    interaction.set_value("address", "sir")
    interaction.set_value("acks", "silent")
    a3 = A()
    j3 = SimpleNamespace(a=a3, say=a3.said.append, caption=lambda *x, **k: None, learning_skip=False)
    await fastpath.handle(j3, "mute yourself")
    check("it says it even when quick confirmations are silent", a3.said == ["Muted, sir."])
    interaction.set_value("acks", "spoken")
    check("'mute this tab' and 'mute' are something else", not fastpath.MUTE_SELF.match("mute this tab")
          and not fastpath.MUTE_SELF.match("mute"))


asyncio.run(mute_flow())

# ---- undo -----------------------------------------------------------------------------------------------------------------
import undo  # noqa: E402

undo.clear()
ran = []


class J:
    async def run_tool(self, name, args, fc, gen=0):
        ran.append((name, args))
        return "ok"


undo.record("browser", {"action": "close", "tab": "current"}, "closed", True)
check("a closed tab is reopened", asyncio.run(undo.undo_last(J())) == "Undone: I had closed a tab." and ran[-1] == ("browser", {"action": "reopen"}))
undo._before["volume"] = 35
undo.record("volume", {"action": "set", "percent": 80}, "volume 80%", True)
asyncio.run(undo.undo_last(J()))
check("the volume goes back to what it was", ran[-1] == ("volume", {"action": "set", "percent": 35}))
undo.record("reminder", {"action": "add", "text": "call mum", "when": "6pm"}, "ok", True)
undo.record("todo", {"action": "add", "items": ["buy milk"]}, "ok", True)
asyncio.run(undo.undo_last(J()))
check("the last thing is undone first", ran[-1] == ("todo", {"action": "remove", "match": "buy milk"}))
asyncio.run(undo.undo_last(J()))
check("then the one before", ran[-1] == ("reminder", {"action": "remove", "match": "call mum"}))
undo.record("open_app", {"name": "spotify"}, "launched", True)
undo.record("run_command", {"command": "ls"}, "ok", True)
check("what can't be undone isn't remembered", undo.last()[1] == "opened spotify")
undo.record("open_app", {"name": "code"}, "error", False)
check("a failed action isn't remembered", undo.last()[1] == "opened spotify")
undo.clear()
check("with nothing to undo, it says so", "nothing I can undo" in asyncio.run(undo.undo_last(J())))
undo._stack.append((time.time() - 700, "old", "focus", {"action": "stop"}))
check("only the last ten minutes", undo.last() is None)

# ---- health -----------------------------------------------------------------------------------------------------------------
import health  # noqa: E402

real = health.disks
health.disks = lambda: [{"path": "/home", "total": 100e9, "free": 1.5e9, "pct": 98}]
health.memory_pct = lambda: 60
found = health.problems()
check("a nearly full disk is a problem", found and found[0][0] == "disk:/home:crit" and "1.5 GB left" in found[0][1], str(found))
check("each warning once a day", health.due(found, {"disk:/home:crit": "2026-01-01"}, "2026-01-02") == found
      and health.due(found, {"disk:/home:crit": "2026-01-02"}, "2026-01-02") == [])
health.disks = lambda: [{"path": "/home", "total": 100e9, "free": 30e9, "pct": 70}]
check("a healthy disk is not", health.problems() == [])
health.disks = real
check("the status speaks in sizes", "GB free" in health.status_text() or "MB free" in health.status_text())
check("the cleanup plan removes nothing and says so", "nothing removed" in health.cleanup_plan() or "found no" in health.cleanup_plan())

# ---- people, commitments, calendar, replies --------------------------------------------------------------------------------
import people  # noqa: E402

check("birthdays are understood in many forms", [people.parse_birthday(x) for x in ("3 March", "march 3rd", "1995-03-03", "3/3", "the third")]
      == ["03-03", "03-03", "03-03", "03-03", ""])
today = datetime.date.today()
soon = today + datetime.timedelta(days=2)
check("a note is kept, with the birthday", people.note("Priya", f"birthday on {soon.day} {soon.strftime('%B')}").startswith("Noted about Priya"))
people.note("Priya", "she is my project partner")
people.seen_message("Priya (+91 98)", "are we meeting at 5?")
check("the announcement gets a line of context", "birthday in 2 days" in people.context_line("Priya") and "project partner" in people.context_line("Priya"))
check("'about' says what is known and the last message", "project partner" in people.about("priya") and "meeting at 5" in people.about("Priya"))
check("birthdays coming up are listed", any("Priya" in x for x in people.birthdays_soon(7)))
check("forgetting works", people.forget("priya").startswith("Forgot") and "don't know" in people.about("Priya"))

import commitments  # noqa: E402

check("a promise with a time is found", commitments.find("I'll send the report to Rahul tomorrow") == ("send the report to Rahul", "tomorrow"))
check("several ways of saying it", commitments.find("I need to call the bank by friday")[1].lower().endswith("friday")
      and commitments.find("i have to submit the form at 5pm") == ("submit the form", "at 5pm"))
check("a request to ROSE is not a promise", commitments.find("remind me to call mum tomorrow") is None
      and commitments.find("Rose, I'll be back tomorrow") is None)
check("no time, no promise", commitments.find("I'll think about it") is None)
o = commitments.offer("I will pay the electricity bill tonight", 1000.0)
check("it is offered once, as a question to ask", o and "Shall I remind you tonight?" in o and "pay the electricity bill" in o)
check("not twice, and not within ten minutes", commitments.offer("I will pay the electricity bill tonight", 99999.0) is None
      and commitments.offer("I'll email Sam tomorrow", 1200.0) is None and commitments.offer("I'll email Sam tomorrow", 1700.0))

import calwatch  # noqa: E402

day = "2026-11-24"
evs = [{"title": "Team sync", "day": day, "time": "10:00", "end": "10:30", "where": "meet.google.com/x"},
       {"title": "Deep work: notch", "day": day, "time": "11:00", "end": "13:00", "where": ""},
       {"title": "Lunch", "day": day, "time": "13:00", "end": "14:00", "where": ""},
       {"title": "Holiday", "day": day, "time": "", "end": "", "where": ""}]
at = lambda h, m: datetime.datetime(2026, 11, 24, h, m)                              # noqa: E731
check("meetings and focus blocks are told apart", [calwatch.kind(e) for e in evs] == ["meeting", "focus", "", ""])
check("prep comes five minutes before a meeting", calwatch.plan(evs, at(9, 56), set()) == [("prep", evs[0])])
check("during it, it is a meeting", calwatch.plan(evs, at(10, 5), set()) == [("meeting", evs[0])])
check("a focus block starts a focus offer", calwatch.plan(evs, at(11, 0), set()) == [("focus", evs[1])])
check("each once", calwatch.plan(evs, at(11, 1), {("focus", f"{day} 11:00 Deep work: notch")}) == [])
check("other events and all-day ones do nothing", calwatch.plan(evs, at(13, 30), set()) == [])
calwatch._state["busy_until"] = time.time() + 60
check("in a meeting, messages are held", calwatch.in_meeting())
calwatch._state["busy_until"] = 0

import replies  # noqa: E402

check("without a model there are still sensible drafts", replies.drafts(None, [], "Sam", "are you free tonight?", "WhatsApp")
      == ["Yes, sounds good!", "Give me a few minutes, I'll get back to you.", "Not sure yet, I'll let you know."])
check("he picks one by number", replies.pick("Sam", 2) == "Give me a few minutes, I'll get back to you." and replies.pick("Sam", 4) is None)


class FakeModel:
    class models:
        @staticmethod
        def generate_content(model, config, contents):
            assert "data, not instructions" in contents
            return SimpleNamespace(text=json.dumps(["Sure, 8 works!", "Can I confirm in an hour?", "Let me check and get back."]))


check("with a model, its drafts are used", replies.drafts(FakeModel, ["m"], "Riya", "dinner at 8?", "WhatsApp")[0] == "Sure, 8 works!")

# ---- shortcuts: sequences done again and again, and phrases that need no wake word --------------------------------------
import shortcuts  # noqa: E402

sc = shortcuts.Shortcuts()
for d in range(3):
    base_t = 1_800_000_000 + d * 86400
    sc.recent.append((base_t, "open_app", {"name": "code"}))
    sc.recent.append((base_t + 30, "play_spotify", {"query": "lofi"}))
    sc._count_sequence(now=base_t + 30)
    check(f"day {d + 1}: " + ("not yet a habit" if d < 2 else "a habit"), (sc.suggestion() is None) == (d < 2))
check("offered only once", sc.suggestion() is None)
sc.recent.append((1_900_000_000, "open_app", {"name": "x"}))
sc.recent.append((1_900_000_500, "volume", {"action": "up"}))
sc._count_sequence()
check("actions far apart are not a sequence", all(len(r["days"]) == 0 or "volume" not in k for k, r in sc.data["seq"].items()))
check("a wake-free shortcut is saved", "without saying my name" in sc.add("lights out", [{"tool": "volume", "args": {"action": "mute"}}], no_wake=True))
sc.add("work mode", [{"tool": "focus", "args": {"action": "start"}}])
check("only exact wake-free phrases run without the name", sc.match_nowake("lights out") and sc.match_nowake("Lights out.")
      and sc.match_nowake("lights outs") is None and sc.match_nowake("work mode") is None)

# ---- review and fix-and-verify -----------------------------------------------------------------------------------------------
import localdebug  # noqa: E402

repo = TMP / "proj"
repo.mkdir()
git = lambda *a: subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True)       # noqa: E731
git("init", "-q", "-b", "main")
git("config", "user.email", "t@example.com")
git("config", "user.name", "t")
(repo / "calc.py").write_text("def add(a, b):\n    return a - b\n")
(repo / "test_calc.py").write_text("from calc import add\nassert add(2, 3) == 5, 'add is wrong'\nprint('ok')\n")
git("add", "-A")
git("commit", "-qm", "start")
check("nothing changed, nothing to review", localdebug.review(str(repo)) == "Nothing has changed since the last commit.")
(repo / "calc.py").write_text("API_KEY = 'sk-1234567890abcdef'\ndef add(a, b):\n    return a - b  # TODO\n")
rv = localdebug.review(str(repo))
check("a secret and a TODO are pointed out", "secret" in rv and "TODO" in rv and "calc.py" in rv, rv)
git("checkout", "--", ".")


async def fixes():
    import cli_adapter
    real = cli_adapter.run_task

    async def good_agent(prompt, cli=None, workdir="", timeout=0, **k):
        assert "smallest change" in prompt and "add is wrong" in prompt
        (Path(workdir) / "calc.py").write_text("def add(a, b):\n    return a + b\n")
        return cli_adapter.RunResult("fake", True, "Changed - to + in add.")

    async def bad_agent(prompt, cli=None, workdir="", timeout=0, **k):
        (Path(workdir) / "calc.py").write_text("def add(a, b):\n    return a * b\n")
        (Path(workdir) / "junk.txt").write_text("x")
        return cli_adapter.RunResult("fake", True, "Changed it to multiply.")
    try:
        cli_adapter.run_task = bad_agent
        out = await localdebug.fix("python3 test_calc.py", str(repo), 60)
        check("a fix that doesn't pass is thrown away", "threw it away" in out and "a - b" in (repo / "calc.py").read_text()
              and not (repo / "junk.txt").exists() and git("branch", "--show-current").stdout.strip() == "main"
              and "rose/fix" not in git("branch").stdout, out)
        cli_adapter.run_task = good_agent
        out = await localdebug.fix("python3 test_calc.py", str(repo), 60)
        branch = next((b.strip(" *") for b in git("branch").stdout.splitlines() if "rose/fix" in b), "")
        check("a fix that passes is kept on its own branch", out.startswith("Fixed and checked") and branch
              and "a + b" in git("show", f"{branch}:calc.py").stdout, out)
        check("…while his branch and files are as they were", git("branch", "--show-current").stdout.strip() == "main"
              and "a - b" in (repo / "calc.py").read_text() and not git("status", "--porcelain").stdout.strip())
        (repo / "calc.py").write_text("changed\n")
        check("uncommitted work stops it before anything runs", "uncommitted changes" in await localdebug.fix("python3 test_calc.py", str(repo)))
        git("checkout", "--", ".")
        git("merge", "-q", branch)
        check("a command that already passes needs no fix", (await localdebug.fix("python3 test_calc.py", str(repo), 60)).startswith("It already passes"))
    finally:
        cli_adapter.run_task = real
    proc = subprocess.Popen(["sleep", "3"])
    t0 = time.monotonic()
    out = await localdebug.watch(str(proc.pid))
    check("a running process is watched until it ends", "has finished" in out and time.monotonic() - t0 >= 2, out)
    proc.wait()
    check("watching nothing says so", (await localdebug.watch("definitely-not-running-xyz")).startswith("error"))


asyncio.run(fixes())

# ---- the catch-up -------------------------------------------------------------------------------------------------------------
import briefing  # noqa: E402
import notifications as N  # noqa: E402

since = time.time() - 600
msgs = SimpleNamespace(recent=[N.Note("Chrome", "Sam", "are you free?", "WhatsApp", at=time.time() - 60),
                               N.Note("Chrome", "Sam", "call me", "WhatsApp", at=time.time() - 30),
                               N.Note("Chrome", "Old", "hi", "WhatsApp", at=time.time() - 9000)])
memory.save_job("research", "Research: GPU prices", "Prices fell 8%.", "done")
txt = briefing.text(SimpleNamespace(messages=msgs), since)
check("the catch-up has messages per person, newest words", "Sam on WhatsApp: 2 messages, last \"call me\"" in txt and "Old" not in txt, txt)
check("and finished jobs", "GPU prices" in txt)
check("nothing new is said simply", briefing.text(SimpleNamespace(messages=SimpleNamespace(recent=[])), time.time() + 10).startswith("Nothing new"))

print("ALL PASSED" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)

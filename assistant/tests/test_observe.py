"""Muted is observation mode: it looks and sounds muted, ROSE still hears and learns, does no tasks. "Wake up" in any
sentence wakes her; "mute" on its own mutes her. Run: .venv/bin/python tests/test_observe.py"""
import asyncio
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("ROSE_INTERACTION", tempfile.mkdtemp() + "/interaction.json")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import base  # noqa: E402
import interaction  # noqa: E402
import unmute  # noqa: E402

fails = 0


def check(name, ok):
    global fails
    print(("PASS " if ok else "FAIL ") + name)
    fails += not ok


for h in ["wake up", "Wake up, Rose.", "Hey, I think you should wake up and open YouTube", "okay wake-up now", "Rose, unmute",
          "start listening"]:
    check(f"wakes on {h!r}", unmute.is_unmute(h))
for h in ["mute", "Mute.", "Rose, mute", "mute yourself", "please mute", "Hey Rose mute your mic"]:
    check(f"mutes on {h!r}", unmute.is_mute(h))
for h in ["don't mute yourself", "mute the tab", "mute the volume", "I muted it", "can you mute the video please"]:
    check(f"does not mute on {h!r}", not unmute.is_mute(h))
check("a sentence without the words does not wake her", not unmute.is_unmute("what's the weather like"))

ui = []
a = SimpleNamespace(muted=False, ui=SimpleNamespace(send=lambda **k: ui.append(k)), cap_who="", seq=0)
a.observing = False
base.Assistant.caption(a, "rose", "hello")
check("awake: captions show", ui and ui[-1]["type"] == "caption")
ui.clear()
a.muted = True
base.Assistant.caption(a, "rose", "hello")
base.Assistant.caption(a, "you", "hello")
check("muted: nothing is shown", ui == [])

check("observing is on by default when muted", base.Assistant.observing.fget(SimpleNamespace(muted=True)))
check("and never when awake", not base.Assistant.observing.fget(SimpleNamespace(muted=False)))
interaction.set_value("observe_muted", "off")
check("observe_muted off: mute is deaf again", not base.Assistant.observing.fget(SimpleNamespace(muted=True)))
interaction.set_value("observe_muted", "on")


async def tasks():
    j = SimpleNamespace(muted=True, seq=0)
    out = await base.Assistant.run_tool(j, "browser", {"action": "open"}, None)
    check("muted: a task is refused", isinstance(out, str) and out.startswith("error: he has muted you"))
    check("muted: memory is still allowed", "remember" in base.OBSERVING_TOOLS and "browser" not in base.OBSERVING_TOOLS)


asyncio.run(tasks())
import time  # noqa: E402
import brain_gemini  # noqa: E402

Brain = brain_gemini.GeminiBrain
def rot(age, **kw):
    a = SimpleNamespace(awaiting=False, speaking=lambda: False, jobs=SimpleNamespace(running=lambda: []), last_voice=time.monotonic() - 60,
                        tools=SimpleNamespace(plan=None), dictation=SimpleNamespace(on=False), recent=[("user", "hi")])
    for k, v in kw.items():
        setattr(a, k, v)
    b = SimpleNamespace(a=a, ROTATE_AFTER_S=Brain.ROTATE_AFTER_S, _born=time.monotonic() - age, resume_handle="h", _reconnect=False,
                        adopt=lambda h: None)
    return Brain._rotate_due(b), b
check("a young session is left alone", rot(60)[0] is False)
due, b = rot(9 * 60)
check("an old, quiet session rotates itself, without a resume handle", due and b._reconnect and b.resume_handle is None)
check("not while she is answering", rot(9 * 60, awaiting=True)[0] is False)
check("not while he is talking", rot(9 * 60, last_voice=time.monotonic())[0] is False)
# ---- she must not wake herself from noise, music or a hallucination ---------------------------------------------------------
import threading  # noqa: E402
import turn_taking  # noqa: E402
import voicegate  # noqa: E402


def spot(text, no_speech=0.01, logprob=-0.3, playing=False, since_mute=60.0):
    seg = SimpleNamespace(text=text, no_speech_prob=no_speech, avg_logprob=logprob)
    rec = SimpleNamespace(model=SimpleNamespace(transcribe=lambda x, **kw: ([seg], None)), lock=threading.Lock())
    woke = []
    a = SimpleNamespace(muted=True, media=SimpleNamespace(playing=playing), loop=SimpleNamespace(call_soon_threadsafe=lambda f, *x: woke.append(x)))
    u = unmute.UnmuteListener(a)
    u.muted_since = time.monotonic() - since_mute
    saved = (turn_taking.has_speech, voicegate.allow, turn_taking.Recogniser.shared)
    turn_taking.has_speech, voicegate.allow, turn_taking.Recogniser.shared = (lambda p: True), (lambda *k: "owner"), (lambda: rec)
    try:
        u._check(b"\x10\x10" * 8000, True)
    finally:
        turn_taking.has_speech, voicegate.allow, turn_taking.Recogniser.shared = saved
    return bool(woke)


check("a clear 'wake up' wakes her", spot("I think you should wake up now."))
check("a sentence Whisper is unsure of does not", not spot("Rose, wake up.", no_speech=0.9))
check("nor words it has little confidence in", not spot("Rose, wake up.", logprob=-2.0))
check("with sound playing, only when called by name", not spot("wake up now", playing=True) and spot("Rose, wake up", playing=True))
check("not in the first seconds after muting", not spot("Rose, wake up.", since_mute=1.0))
print("ALL PASSED" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)

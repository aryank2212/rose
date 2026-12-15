"""Round-2 fixes (fixer R): phone polling, spoken approvals, backup voice
quoting, the "away" signal and the webcam turning really off."""

from __future__ import annotations

import asyncio

import pytest

from conftest import AUDIO, FakeBrain, FakeDesktop, FakeSpeech, FakeSTT
from rosekit.brain.base import Conversation
from rosekit.core.context import Context
from rosekit.core.guard import Action
from rosekit.core.settings import OwnerPass, Settings
from rosekit.core.state import Mode
from rosekit.voice.loop import VoiceLoop
from rosekit.voice.notices import NoticeBoard


@pytest.fixture
def ctx():
    c = Context(settings=Settings.load())
    c.desktop = FakeDesktop()
    c.platform = "linux"
    return c


# -- 1. phone: a text that needs approval doesn't block the Allow tap -----------------------
async def test_phone_allow_tap_arrives_while_a_text_waits_for_it(ctx):
    from rosekit.skills.phone import Phone

    ctx.settings.set("phone", "telegram_owner_chat_id", "42")
    phone = Phone(ctx)
    phone.client = object()
    ctx.guard.timeout = 5
    asked: list[str] = []
    sent: list[str] = []

    async def ask(text, source="phone"):  # the brain runs a risky tool for this text
        ok = await ctx.guard.approve(Action("delete", "Delete notes.txt"))
        return "Deleted." if ok else "Not done."

    async def approver(action):
        asked.append(action.id)

    ctx.extras["ask_text"] = ask
    ctx.guard.add_approver(approver)
    batches = [[{"update_id": 1, "message": {"chat": {"id": 42}, "text": "delete notes"}}]]

    async def call(method, **params):
        if method == "getUpdates":
            if batches:
                return batches.pop(0)
            for _ in range(50):  # the tap comes once the question has been sent
                if asked:
                    break
                await asyncio.sleep(0.01)
            if asked and not getattr(call, "tapped", False):
                call.tapped = True
                return [{"update_id": 2, "callback_query": {
                    "id": "q", "from": {"id": 42}, "data": f"allow:{asked[0]}"}}]
            await asyncio.sleep(0.05)
            return []
        if method == "sendMessage":
            sent.append(params["text"])
        return {}

    phone.call = call
    poll = asyncio.ensure_future(phone._poll())
    try:
        for _ in range(200):
            if sent:
                break
            await asyncio.sleep(0.01)
    finally:
        poll.cancel()
        phone.client = None
        await phone.stop()
    assert sent == ["Deleted."]  # allowed well before the 5 s timeout


async def test_phone_message_failure_is_logged_not_lost(ctx, caplog):
    from rosekit.skills.phone import Phone

    phone = Phone(ctx)

    async def boom():
        raise RuntimeError("bad")

    phone._spawn(boom())
    await asyncio.sleep(0.01)
    assert not phone._jobs and "Phone message failed" in caplog.text


# -- 2. voice: the spoken answer to "Say allow or deny" reaches the guard --------------------
def _rig(ctx, barge_in: bool):
    ctx.settings.set("voice", "barge_in", barge_in)
    brain = FakeBrain()
    ctx.brain = brain
    quick, main, speech = FakeSTT(), FakeSTT(), FakeSpeech()
    loop = VoiceLoop(ctx, asyncio.Queue(), quick, main, speech, Conversation(brain, ctx.tools, "s"),
                     NoticeBoard([]))
    return brain, quick, main, speech, loop


@pytest.mark.parametrize("barge_in", [True, False])
async def test_spoken_allow_after_question_goes_to_the_approval(ctx, barge_in):
    brain, quick, main, speech, loop = _rig(ctx, barge_in)
    ctx.guard.add_approver(loop.ask_aloud)

    async def request():  # stands in for command(): a task that hits the guard mid-answer
        async with loop._lock:
            loop._task = asyncio.current_task()
            ctx.state.to(Mode.THINKING, "test")
            await loop._speak_sentence("Let me tidy that up.")  # leaves Rose in SPEAKING
            ok = await ctx.guard.approve(Action("delete", "Delete notes.txt\nfull path: /home/a/notes.txt"))
            loop._task = None
            return ok

    ctx.state.to(Mode.LISTENING, "test")
    task = asyncio.ensure_future(request())
    for _ in range(20):
        await asyncio.sleep(0)
    assert speech.said[-1] == ("Before I do it: Delete notes.txt. The details are on the screen. "
                               "Say allow or deny.")
    assert ctx.state.mode is Mode.LISTENING  # the mic is live for the answer
    main.queue = ["Allow."]
    await loop.handle(AUDIO)
    assert await asyncio.wait_for(task, 2) is True
    assert not brain.seen  # "allow" never went to the brain as a new request
    assert speech.stopped == 0


async def test_talking_over_the_question_does_not_cancel_the_task(ctx):
    brain, quick, main, speech, loop = _rig(ctx, True)
    ctx.state.to(Mode.LISTENING, "test")
    action = Action("delete", "Delete notes.txt")
    approval = asyncio.ensure_future(ctx.guard.approve(action))
    worker = asyncio.ensure_future(asyncio.sleep(10))
    loop._task = worker
    await asyncio.sleep(0)
    loop._asking.add(action.id)
    ctx.state.to(Mode.SPEAKING, "asking")
    loud = AUDIO[:512] + 0.5
    for _ in range(8):
        await loop.on_frame(loud)
    assert ctx.state.mode is Mode.LISTENING and speech.stopped == 1
    assert not worker.cancelled() and not approval.done()
    ctx.guard.answer(action.id, False)
    assert await approval is False
    await asyncio.sleep(0)
    assert ctx.state.mode is Mode.THINKING  # back to work once the question closed
    worker.cancel()


# -- 3. backup voice: the text never becomes part of a command ---------------------------------
def test_windows_backup_voice_reads_text_from_the_environment(monkeypatch):
    from rosekit.voice import tts

    monkeypatch.setattr(tts.SystemVoice, "available", staticmethod(lambda: "windows-speech"))
    v = tts.SystemVoice()
    evil = "hi\u2019); Remove-Item C:\\x; (\u2018"
    cmd = v.command(evil)
    assert evil not in " ".join(cmd) and "Remove-Item" not in " ".join(cmd)
    assert v.environment(evil)[tts.SAY_VAR] == evil


@pytest.mark.parametrize("engine", ["espeak-ng", "espeak", "spd-say"])
def test_linux_backup_voice_ends_options_before_text(monkeypatch, engine):
    from rosekit.voice import tts

    monkeypatch.setattr(tts.SystemVoice, "available", staticmethod(lambda: engine))
    cmd = tts.SystemVoice().command("--help me")
    assert cmd[-2:] == ["--", "--help me"]
    assert tts.SystemVoice().environment("x") is None


# -- 4. "away" is set and cleared --------------------------------------------------------------
async def test_away_follows_the_phone_and_the_screen_lock(ctx, monkeypatch):
    from rosekit.skills import walkaway as mod

    locked = {"now": False}

    async def fake_lock(c):
        return locked["now"]

    monkeypatch.setattr(mod, "screen_locked", fake_lock)
    skill = mod.Walkaway(ctx)
    skill._put(phone_mac="11:22:33:44:55:66", on=True)
    assert await skill.refresh_away() is False and ctx.extras["away"] is False
    skill.tracker.update(True, 0)
    skill.tracker.update(False, 1)
    skill.tracker.update(False, 100)  # gone past the grace period: locked
    assert await skill.refresh_away() is True
    skill.tracker.update(True, 101)  # phone back
    assert await skill.refresh_away() is False
    # the screen lock counts only when phone forwarding is on
    locked["now"] = True
    assert await skill.refresh_away() is False
    ctx.settings.set("phone", "telegram_enabled", True)
    assert await skill.refresh_away() is True and ctx.extras["away"] is True
    locked["now"] = False
    assert await skill.refresh_away() is False


async def test_phone_forwards_high_notices_only_while_away(ctx):
    from rosekit.skills.phone import Phone

    phone = Phone(ctx)
    sent = []

    async def send(text, buttons=None):
        sent.append(text)

    phone.send = send
    ctx.bus.on("notice", phone._forward_notice)
    await ctx.bus.emit("notice", text="Door open", priority="high")
    ctx.extras["away"] = True
    await ctx.bus.emit("notice", text="Door open again", priority="high")
    assert sent == ["Door open again"]


# -- 5. webcam: a stuck ffmpeg is killed before "camera off" -----------------------------------
class StuckProc:
    def __init__(self):
        self.returncode = None
        self.killed = False

    async def communicate(self):
        await asyncio.sleep(60)

    def kill(self):
        self.killed = True

    async def wait(self):
        self.returncode = -9
        return -9


async def test_webcam_timeout_kills_ffmpeg_before_saying_off(ctx, monkeypatch):
    from rosekit.skills import webcam as mod

    ctx.settings.set("owner_only", "webcam", True, owner=OwnerPass("settings-window"))
    ctx.brain = FakeBrain()
    proc = StuckProc()
    shown = []

    async def fake_exec(*cmd, **kw):
        return proc

    def show(kind, text):
        if kind == "camera":
            shown.append((text, proc.killed, proc.returncode))

    monkeypatch.setattr(mod, "capture_command", lambda out: ["ffmpeg"])
    monkeypatch.setattr(mod.asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(mod, "CAPTURE_TIMEOUT", 0.01)
    monkeypatch.setattr(ctx, "show", show)
    out = await mod.Webcam(ctx).look_through_camera("what's here?")
    assert "took too long" in out
    assert shown == [("on", False, None), ("off", True, -9)]


async def test_webcam_cancel_kills_ffmpeg(ctx, monkeypatch):
    from rosekit.skills import webcam as mod

    ctx.settings.set("owner_only", "webcam", True, owner=OwnerPass("settings-window"))
    ctx.brain = FakeBrain()
    proc = StuckProc()

    async def fake_exec(*cmd, **kw):
        return proc

    monkeypatch.setattr(mod, "capture_command", lambda out: ["ffmpeg"])
    monkeypatch.setattr(mod.asyncio, "create_subprocess_exec", fake_exec)
    task = asyncio.ensure_future(mod.Webcam(ctx).look_through_camera("what's here?"))
    await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert proc.killed and proc.returncode == -9

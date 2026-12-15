"""kit_voice: the kit's voice features inside Rose's own audio, tested with a fake Rose and fake audio frames."""

from __future__ import annotations

import asyncio
import sys
import time
import types

import numpy as np
import pytest

import kit_voice
from kit_voice import KIT_HIDDEN_TOOLS, KitVoice, RoseVoiceLoop, hidden_reply, voice_on
from rosekit.core.context import Context
from rosekit.core.settings import Settings

R = 16000
RNG = np.random.default_rng(11)


# ---- a fake Rose -------------------------------------------------------------------------------------------------
class FakeSpeaker:
    def __init__(self) -> None:
        self.until = 0.0
        self.cleared = 0

    def clear(self) -> None:
        self.cleared += 1
        self.until = 0.0

    @property
    def playing(self) -> bool:
        return time.monotonic() < self.until


class FakeWake:
    def __init__(self) -> None:
        self.enabled = True
        self.is_awake = False
        self.woken: list[str] = []

    def awake(self, now=None) -> bool:  # noqa: ANN001
        return self.is_awake

    def wake(self, why: str) -> None:
        self.woken.append(why)
        self.is_awake = True


class FakeUI:
    def __init__(self) -> None:
        self.sent: list[dict] = []

    def send(self, **m) -> None:  # noqa: ANN003
        self.sent.append(m)


class FakeBrain:
    def __init__(self) -> None:
        self.context_notes: list[str] = []

    async def context(self, note: str) -> None:
        self.context_notes.append(note)


class FakeTools:
    plan = None
    approved_until = 0
    utterance = 1

    def _push_plan(self) -> None:
        pass


class FakeNotch:
    def notice(self, *a) -> None:  # noqa: ANN002
        pass

    def ask_approval(self, plan) -> None:  # noqa: ANN001
        pass

    def event(self, *a, **k) -> None:  # noqa: ANN002, ANN003
        pass


class FakeRose:
    client = None

    def __init__(self, speak_for: float = 0.15) -> None:
        self.mic = object()
        self.speaker = FakeSpeaker()
        self.wake = FakeWake()
        self.ui = FakeUI()
        self.brain = FakeBrain()
        self.brains = {"gemini": self.brain}
        self.tools = FakeTools()
        self.notch = FakeNotch()
        self.muted = self.silent = False
        self.mode = "off"
        self.connected = True
        self.active, self.switching = "gemini", ""
        self.user_utt = ""
        self.notes: list[str] = []
        self.speak_for = speak_for

    async def notify(self, note: str) -> None:
        self.notes.append(note)
        self.speaker.until = time.monotonic() + self.speak_for       # she says it

    async def send_text(self, text: str) -> None:
        self.notes.append(text)

    def speaking(self) -> bool:
        return self.speaker.playing

    def stop_speaking(self) -> None:
        self.speaker.clear()


@pytest.fixture(autouse=True)
def quick(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(kit_voice, "QUIET_HOLD_S", 0.05)
    monkeypatch.setattr(kit_voice, "SAID_SETTLE_S", 0.05)
    played: list[str] = []
    monkeypatch.setitem(sys.modules, "sounds", types.SimpleNamespace(play=lambda a, name: played.append(name)))
    return played


def attached(a: FakeRose | None = None) -> tuple[KitVoice, Context, FakeRose]:
    a = a or FakeRose()
    ctx = Context(settings=Settings.load())
    kv = KitVoice(a)
    kv.attach(ctx)
    return kv, ctx, a


def pcm(x: np.ndarray) -> bytes:
    return (np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes()


def room(sec: float, amp: float = 0.002) -> np.ndarray:
    return (amp * RNG.standard_normal(int(sec * R))).astype(np.float32)


def clap(amp: float = 0.5) -> np.ndarray:
    n = int(0.02 * R)
    return (amp * RNG.standard_normal(n) * np.exp(-np.arange(n) / (0.004 * R))).astype(np.float32)


def claps(gap: float = 0.35) -> np.ndarray:
    x = room(1.0 + gap * 2 + 1.0)
    for i in range(2):
        s = int((1.0 + i * gap) * R)
        c = clap()
        x[s:s + c.size] += c
    return x


async def play(kv: KitVoice, signal: np.ndarray, skip: bool = False) -> None:
    data = pcm(signal)
    for i in range(0, len(data), 1024):                     # Rose's mic chunks: 512 samples of int16
        kv.feed(data[i:i + 1024], skip)
        if i % (1024 * 16) == 0:
            await asyncio.sleep(0)
    await asyncio.sleep(0.02)


# ---- the audio tap ---------------------------------------------------------------------------------------------
async def test_feed_is_a_no_op_when_the_kit_is_off_or_nobody_listens():
    kv = KitVoice(FakeRose())                               # the kit never started
    kv.feed(b"\0" * 1024)
    assert kv.frames.qsize() == 0
    kv, ctx, _a = attached()
    kv.upkeep()
    assert kv.listening is False                            # no sound listener registered
    kv.feed(b"\0" * 1024)
    assert kv.frames.qsize() == 0


async def test_listeners_get_rose_frames_as_float_and_not_while_deaf():
    kv, ctx, _a = attached()
    got: list[np.ndarray] = []
    ctx.extras["audio_taps"].append(got.append)
    kv.upkeep()
    assert kv.listening
    x = (0.25 * np.sin(2 * np.pi * 440 * np.arange(512) / R)).astype(np.float32)
    await play(kv, x)
    assert len(got) == 1 and got[0].dtype == np.float32 and got[0].size == 512
    assert np.allclose(got[0], x, atol=1e-4)
    await play(kv, x, skip=True)                            # muted (deaf) or Rose's own voice on the speakers
    assert len(got) == 1


async def test_feed_never_blocks_and_drops_when_full():
    kv, ctx, _a = attached()
    seen: list[int] = []
    ctx.extras["audio_taps"].append(lambda f: seen.append(f.size))
    kv.upkeep()
    t0 = time.perf_counter()
    for _ in range(kit_voice.QUEUE_FRAMES + 50):            # the loop is busy: nothing is drained meanwhile
        kv.feed(b"\1\0" * 512)
    assert time.perf_counter() - t0 < 0.5
    assert kv.dropped == 50
    await asyncio.sleep(0.02)
    assert len(seen) == kit_voice.QUEUE_FRAMES
    assert kv.frames.qsize() == 0


async def test_a_failing_listener_does_not_stop_the_others():
    kv, ctx, _a = attached()
    seen: list[int] = []

    def broken(_f):  # noqa: ANN001, ANN202
        raise ValueError("boom")
    ctx.extras["audio_taps"] += [broken, lambda f: seen.append(1)]
    kv.upkeep()
    await play(kv, np.zeros(512, dtype=np.float32))
    assert seen == [1]


# ---- clap wake -------------------------------------------------------------------------------------------------
async def test_double_clap_wakes_rose_like_her_wake_word(quick):
    from rosekit.skills.clap_wake import ClapWake
    kv, ctx, a = attached()
    assert isinstance(ctx.extras["voice_loop"], RoseVoiceLoop)
    skill = ClapWake(ctx)
    await skill.start()
    kv.upkeep()
    assert kv.listening is False                            # clap wake is off until he turns it on
    await play(kv, claps())
    assert a.wake.woken == []
    assert "Clap twice" in await skill.clap_wake_on()
    kv.upkeep()
    assert kv.listening
    await play(kv, claps())
    await asyncio.sleep(0.02)
    assert a.wake.woken == ["clap"] and quick == ["wake"]  # the wake window opened, with Rose's wake sound
    await skill.stop()


async def test_clap_never_unmutes_and_does_nothing_when_awake():
    kv, _ctx, a = attached()
    loop = RoseVoiceLoop(kv)
    a.muted = True
    assert await loop.wake_by_signal("clap") is False
    a.muted, a.wake.is_awake = False, True
    assert await loop.wake_by_signal("clap") is False
    a.wake.is_awake, a.wake.enabled = False, False         # no wake word in use: she is always listening
    assert await loop.wake_by_signal("clap") is False
    a.wake.enabled = True
    assert await loop.wake_by_signal("clap") is True
    assert a.wake.woken == ["clap"]


async def test_no_microphone_means_no_voice_loop():
    a = FakeRose()
    a.mic = None
    _kv, ctx, _ = attached(a)
    assert ctx.extras.get("voice_loop") is None


# ---- sound sense -----------------------------------------------------------------------------------------------
async def test_sound_sense_is_off_until_he_turns_it_on():
    from rosekit.skills.sound_sense import SoundSense
    kv, ctx, _a = attached()
    skill = SoundSense(ctx)
    await skill.start()
    assert skill.on is False
    kv.upkeep()
    assert kv.listening is False
    assert "off" in await skill.sound_sense_status()
    assert "on" in await skill.sound_sense_on()
    assert SoundSense(ctx).on is True                       # kept for next time
    kv.upkeep()
    assert kv.listening
    tone = (0.3 * np.sin(2 * np.pi * 3000 * np.arange(int(2.5 * R)) / R)).astype(np.float32)
    signal = np.concatenate([room(0.5), tone, room(0.5)])
    for i in range(0, signal.size, 512 * 48):
        await play(kv, signal[i:i + 512 * 48])
    assert skill.whistles == 1
    assert await skill.sound_sense_off() == "Sound sense is off."
    assert SoundSense(ctx).on is False
    await skill.stop()


# ---- Rose's real voice state ----------------------------------------------------------------------------------
async def test_boot_says_voice_is_off_when_rose_cannot_hear_or_speak():
    from rosekit.skills.boot import Boot
    kv, ctx, a = attached()
    assert voice_on(a)
    assert "Voice ready." in await Boot(ctx).roll_call()
    a.muted = True
    assert "Voice is off." in await Boot(ctx).roll_call()
    a.muted, a.silent = False, True
    assert "Voice is off." in await Boot(ctx).roll_call()
    a.silent, a.speaker = False, None                      # typed only
    assert voice_on(a) is False


# ---- read aloud ------------------------------------------------------------------------------------------------
async def test_read_aloud_uses_roses_voice_word_for_word():
    from rosekit.skills.read_aloud import ReadAloud
    kv, ctx, a = attached()
    skill = ReadAloud(ctx)
    await skill.start()
    skill.lines = ["The first sentence is here.", "And a second one follows it.", "Yeh Hindi mein hai, bhai log."]
    skill.pos, skill.title = 0, "a note"
    skill.task = ctx.task(skill._reader())
    await asyncio.wait_for(skill.task, 5)
    reads = [n for n in a.notes if "reading aloud" in n]
    assert len(reads) == 1                                 # short sentences go as one part
    assert reads[0].endswith("The first sentence is here. And a second one follows it.")
    assert "exactly" in reads[0]
    assert skill.pos == len(skill.lines)
    await skill.stop()


async def test_read_aloud_stops_when_he_talks_over_her():
    from rosekit.skills.read_aloud import ReadAloud
    a = FakeRose(speak_for=5.0)
    kv, ctx, _ = attached(a)
    stopped: list[str] = []
    ctx.bus.on("speech.stopped", lambda e: stopped.append(e.source))
    skill = ReadAloud(ctx)
    await skill.start()
    skill.lines = ["A long sentence that she is reading aloud right now."] * 3
    skill.pos = 0
    skill.task = ctx.task(skill._reader())
    await asyncio.sleep(0.2)
    assert a.speaking() and kv.reading == 1
    a.stop_speaking()                                      # CLOVE's turn-taking heard him talk over her
    await asyncio.sleep(0.1)
    assert stopped == ["rose"]
    assert skill.task.done()
    assert skill.pos == 0                                  # "continue reading" starts the interrupted part again
    assert kv.reading == 0
    await skill.stop()


async def test_read_aloud_waits_when_rose_may_not_speak():
    kv, _ctx, a = attached()
    a.mode = "dnd"
    assert await kv.say_exact("Something to read.") is False
    a.mode = "off"
    assert await kv.say_exact("यह हिंदी है") is True        # not English: skipped, never spoken
    assert a.notes == []


# ---- what he says ----------------------------------------------------------------------------------------------
async def test_his_settled_words_become_a_voice_command():
    kv, ctx, a = attached()
    events: list[dict] = []
    ctx.bus.on("voice.command", lambda e: events.append(dict(e.data)))
    a.user_utt = "red alert"
    kv.heard(a.user_utt)
    a.user_utt = "red alert protocol"
    kv.heard(a.user_utt)
    await asyncio.sleep(0.15)
    assert events == [{"text": "red alert protocol", "guest": False}]
    kv.heard("typed words", typed=True)                    # typed in the window: not a spoken command
    await asyncio.sleep(0.1)
    assert len(events) == 1


async def test_emergency_phrase_reaches_the_emergency_skill(monkeypatch):
    from rosekit.skills.emergency import Emergency
    kv, ctx, a = attached()
    skill = Emergency(ctx)
    asked: list[bool] = []

    async def fake_emergency() -> str:
        asked.append(True)
        return "asked"
    monkeypatch.setattr(skill, "emergency", fake_emergency)
    monkeypatch.setattr(ctx, "say", lambda text: asyncio.sleep(0))
    await skill.start()
    a.user_utt = str(ctx.settings.get("emergency", "phrase"))
    kv.heard(a.user_utt)
    await asyncio.sleep(0.2)
    assert asked == [True]
    await skill.stop()


async def test_easter_egg_line_goes_to_the_brain_before_it_answers():
    from rosekit.skills.easter_eggs import EasterEggs
    kv, ctx, a = attached()
    skill = EasterEggs(ctx)
    await skill.start()
    kv.heard("I am Iron Man")
    kv.heard("I am Iron Man")                              # the same words again: told once
    await asyncio.sleep(0.02)
    assert len(a.brain.context_notes) == 1
    assert "And I'm Rose." in a.brain.context_notes[0]
    kv.heard("open the browser please")
    await asyncio.sleep(0.02)
    assert len(a.brain.context_notes) == 1
    await skill.stop()


# ---- guest mode ------------------------------------------------------------------------------------------------
async def test_guest_mode_lets_a_guest_in_with_safe_tools_only():
    kv, ctx, a = attached()
    assert kv.guest_verdict("other") == "other"            # guest mode off: other voices stay out
    ctx.extras["guest_mode"] = True
    assert kv.guest_verdict("music") == "music"
    assert kv.guest_verdict("other") == "owner"            # let in, as a guest
    assert kv.guest_now()
    await asyncio.sleep(0.02)
    assert "guest" in a.brain.context_notes[-1]
    assert kv.heard("yes go ahead") is True                # base won't take a guest's "yes" as his approval
    assert kv.guest_refusal("volume", {}) == ""
    assert "guest" in kv.guest_refusal("send_to_phone", {"text": "hi"})
    assert "guest" in kv.guest_refusal("record_approval", {"approved": True})
    allowed = ctx.settings.get("voice", "guest_tools")[0]
    assert kv.guest_refusal("kit_run", {"tool": allowed}) == ""
    assert "guest" in kv.guest_refusal("kit_run", {"tool": "emergency"})
    assert kv.guest_verdict("owner") == "owner"            # his voice: the guest's turn is over
    assert not kv.guest_now() and kv.guest_refusal("send_to_phone", {}) == ""
    kv.guest_verdict("other")
    kv.heard("typed by him", typed=True)
    assert not kv.guest_now()


async def test_guest_mode_hooks_the_brains_voice_check():
    kv, ctx, a = attached()
    turns = types.SimpleNamespace(gate=lambda pcm, final: "other")
    a.brain.turns = turns
    kv.upkeep()
    kv.upkeep()                                            # hooked once
    assert turns.gate(b"", True) == "other"
    ctx.extras["guest_mode"] = True
    assert turns.gate(b"", True) == "owner" and kv.guest_now()


async def test_guest_mode_tool_uses_roses_voiceprint(monkeypatch):
    from rosekit.skills.guests import Guests
    fake = types.SimpleNamespace(gate=types.SimpleNamespace(active=lambda: False))
    monkeypatch.setitem(sys.modules, "voicegate", fake)
    _kv, ctx, _a = attached()
    skill = Guests(ctx)
    assert "voiceprint" in await skill.guest_mode(True)
    fake.gate.active = lambda: True
    assert "Guest mode on" in await skill.guest_mode(True)
    assert ctx.extras["guest_mode"] is True
    assert await skill.guest_mode(False) == "Guest mode off."


# ---- captions ----------------------------------------------------------------------------------------------------
async def test_captions_show_in_roses_window_english_only():
    kv, ctx, a = attached()
    shown: list[tuple[str, str]] = []
    ctx.set_screen(lambda k, t: shown.append((k, t)))
    kv.attach(ctx)                                         # wraps whatever screen the kit had
    ctx.show("captions", "Hello   there")
    ctx.show("weather", "Sunny")
    assert a.ui.sent[-1] == {"type": "notice", "text": "Captions: Hello there"}
    assert shown == [("weather", "Sunny")]
    ctx.show("captions", "")
    assert a.ui.sent[-1] == {"type": "notice", "text": ""}
    cap = types.SimpleNamespace(make_stt=None)
    await kv.loaded(types.SimpleNamespace(skills={"captions": cap}))
    assert ctx.settings.get("captions", "translate") is False
    assert callable(cap.make_stt)
    kv.detach()


# ---- the kit host ------------------------------------------------------------------------------------------------
async def test_hidden_tools_point_to_roses_own():
    assert set(KIT_HIDDEN_TOOLS) >= {"start_dictation", "known_voices", "forget_voice"}
    assert "dictate" in hidden_reply("start_dictation")
    assert "voice_lock" in hidden_reply("known_voices")


async def test_kit_host_wires_the_voice_and_hides_duplicates(monkeypatch):
    import kit_host
    monkeypatch.setattr(kit_host, "ENABLED", True)
    a = FakeRose()
    host = kit_host.KitHost(a)
    a.kit = host
    await host.run()
    try:
        assert host.ctx is not None, host.error
        assert host.voice.ctx is host.ctx
        assert isinstance(host.ctx.extras["voice_loop"], RoseVoiceLoop)
        names = {t.name for t in host._tools()}
        assert "start_dictation" not in names and "clap_wake_on" in names and "sound_sense_on" in names
        found = await host.find("start dictation type what I say")
        assert "start_dictation" not in found
        assert "dictate" in await host.run_tool("start_dictation", {})
        assert "Voice ready." in await host.run_tool("boot_sequence", {})
        a.muted = True
        assert "Voice is off." in await host.run_tool("boot_sequence", {})
    finally:
        await host.stop()

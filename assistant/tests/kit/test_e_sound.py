"""Sound sense and clap wake, tested with synthetic numpy signals."""

from __future__ import annotations

import asyncio

import numpy as np

from rosekit.core.context import Context
from rosekit.core.settings import Settings
from rosekit.skills._sound_detect import ClapDetector, Cooldown, SoundDetector, beeps_look_like_alarm
from rosekit.skills.clap_wake import ClapWake, clamp_sensitivity
from rosekit.skills.sound_sense import SoundSense, notice_text, wanted_kinds

R = 16000
RNG = np.random.default_rng(7)


def tone(freq: float, sec: float, amp: float = 0.3) -> np.ndarray:
    t = np.arange(int(sec * R)) / R
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def room(sec: float, amp: float = 0.002) -> np.ndarray:
    return (amp * RNG.standard_normal(int(sec * R))).astype(np.float32)


def chime(freq: float, sec: float = 1.5) -> np.ndarray:
    t = np.arange(int(sec * R)) / R
    return (0.4 * np.exp(-t / 0.5) * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def speech(sec: float) -> np.ndarray:
    """Speech-like sound: a wandering voice pitch with many harmonics and syllable bursts."""
    t = np.arange(int(sec * R)) / R
    f0 = 130 + 20 * np.sin(2 * np.pi * 0.7 * t)
    phase = 2 * np.pi * np.cumsum(f0) / R
    voice = sum(np.sin(h * phase) / h for h in range(1, 25))
    envelope = (0.5 * (1 + np.sin(2 * np.pi * 4 * t))) ** 2
    return (0.2 * voice * envelope).astype(np.float32) + room(sec)


def clap(amp: float = 0.5) -> np.ndarray:
    n = int(0.06 * R)
    t = np.arange(n) / R
    return (amp * RNG.standard_normal(n) * np.exp(-t / 0.008)).astype(np.float32)


def claps(gap: float, count: int = 2, lead: float = 1.0, tail: float = 1.0, amp: float = 0.5) -> np.ndarray:
    x = room(lead + gap * count + tail)
    for i in range(count):
        s = int((lead + i * gap) * R)
        c = clap(amp)
        x[s:s + c.size] += c
    return x


def feed(det, signal: np.ndarray, step: int = 480) -> list:  # noqa: ANN001
    out = []
    for i in range(0, signal.size, step):
        got = det.feed(signal[i:i + step])
        if got:
            out.append(got)
    return out


def flat(results: list) -> list:
    return [k for r in results for k in (r if isinstance(r, list) else [r])]


# -- sound sense detector ------------------------------------------------------------
def test_whistle_detected_once_when_held():
    hiss = 0.03 * RNG.standard_normal(3 * R).astype(np.float32)
    sig = np.concatenate([room(1), tone(2800, 3) + hiss, room(1)])
    assert flat(feed(SoundDetector(), sig)) == ["whistle"]


def test_short_whistle_is_ignored():
    sig = np.concatenate([room(1), tone(2800, 1.0), room(1)])
    assert flat(feed(SoundDetector(), sig)) == []


def test_two_whistles_counted_separately():
    sig = np.concatenate([room(0.5), tone(2500, 2.5), room(1.5), tone(2500, 2.5), room(0.5)])
    assert flat(feed(SoundDetector(), sig)) == ["whistle", "whistle"]


def test_alarm_three_beeps():
    parts = [room(0.5)]
    for _ in range(3):
        parts += [tone(3100, 0.5), room(0.5)]
    sig = np.concatenate(parts + [room(1)])
    assert flat(feed(SoundDetector(), sig)) == ["alarm"]


def test_two_beeps_are_not_an_alarm():
    parts = [room(0.5)]
    for _ in range(2):
        parts += [tone(3100, 0.5), room(0.5)]
    assert flat(feed(SoundDetector(), np.concatenate(parts + [room(2)]))) == []


def test_beep_spacing_rule():
    assert beeps_look_like_alarm([(0.0, 0.5), (1.0, 0.5), (2.0, 0.5)])
    assert not beeps_look_like_alarm([(0.0, 0.5), (0.3, 0.5), (2.4, 0.5)])
    assert not beeps_look_like_alarm([(0.0, 0.5), (1.0, 0.5)])


def test_doorbell_ding_dong():
    sig = np.concatenate([room(0.5), np.zeros(2 * R, np.float32), room(0.5)])
    a, b = chime(660), chime(550)
    s = int(0.5 * R)
    sig[s:s + a.size] += a
    s2 = s + int(0.5 * R)
    sig[s2:s2 + b.size] += b
    assert flat(feed(SoundDetector(), sig)) == ["doorbell"]


def test_tune_is_not_a_doorbell():
    notes = [523, 587, 659, 698, 784, 880, 988, 1047]
    sig = np.concatenate([room(0.5)] + [tone(f, 0.3) for f in notes] + [room(1)])
    assert flat(feed(SoundDetector(), sig)) == []


def test_speech_and_noise_trigger_nothing():
    assert flat(feed(SoundDetector(), speech(5))) == []
    assert flat(feed(SoundDetector(), (0.1 * RNG.standard_normal(5 * R)).astype(np.float32))) == []


def test_cooldown_per_kind():
    now = [0.0]
    cd = Cooldown(120, lambda: now[0])
    assert cd.ready("whistle")
    assert not cd.ready("whistle")
    assert cd.ready("alarm")
    now[0] = 121
    assert cd.ready("whistle")


def test_notice_texts_and_kinds():
    assert notice_text("whistle", 3) == "I hear the cooker whistle. That's whistle 3."
    assert "alarm" in notice_text("alarm")
    assert wanted_kinds(["cooker", "Doorbell", "junk"]) == {"whistle", "doorbell"}
    assert wanted_kinds("whistle") == set()


# -- sound sense skill -------------------------------------------------------------
async def test_sound_sense_counts_and_notices():
    ctx = Context(settings=Settings.load())
    ctx.settings.set("sound_sense", "on", True)  # off unless he switches it on
    seen = []
    ctx.bus.on("notice", lambda e: seen.append((e["text"], e["priority"])))
    now = [0.0]
    skill = SoundSense(ctx, clock=lambda: now[0])
    await skill.start()
    assert skill.tap in ctx.extras["audio_taps"]
    assert skill.heard("whistle") == "I hear the cooker whistle. That's whistle 1."
    assert skill.heard("whistle") == ""  # cooldown, but still counted
    now[0] = 500
    assert skill.heard("whistle").endswith("That's whistle 3.")
    await asyncio.sleep(0.01)
    assert seen[0] == ("I hear the cooker whistle. That's whistle 1.", "high")
    assert "3 cooker whistles" in await skill.cooker_count()
    assert "reset" in await skill.cooker_reset()
    assert "haven't" in await skill.cooker_count()
    assert "cooker whistle" in await skill.sound_sense_status()
    await skill.stop()
    assert skill.tap not in ctx.extras["audio_taps"]


async def test_sound_sense_tap_end_to_end_and_off_switch():
    ctx = Context(settings=Settings.load())
    ctx.settings.set("sound_sense", "on", True)  # off unless he switches it on
    skill = SoundSense(ctx)
    sig = np.concatenate([room(0.5), tone(3000, 2.5), room(0.5)])
    for i in range(0, sig.size, 480):
        skill.tap(sig[i:i + 480])
    assert skill.whistles == 1
    ctx.settings.set("sound_sense", "on", False)
    for i in range(0, sig.size, 480):
        skill.tap(sig[i:i + 480])
    assert skill.whistles == 1
    assert "off" in await skill.sound_sense_status()


async def test_sound_sense_respects_kinds():
    ctx = Context(settings=Settings.load())
    ctx.settings.set("sound_sense", "kinds", ["doorbell"])
    skill = SoundSense(ctx)
    assert skill.heard("alarm") == ""
    assert skill.heard("doorbell")


# -- clap detector ------------------------------------------------------------------
def test_double_clap_detected():
    assert feed(ClapDetector(), claps(0.35)) == [True]
    assert feed(ClapDetector(), claps(0.2)) == [True]
    assert feed(ClapDetector(), claps(0.6)) == [True]


def test_single_slow_and_triple_claps_do_not_trigger():
    assert feed(ClapDetector(), claps(0.35, count=1)) == []
    assert feed(ClapDetector(), claps(1.0)) == []
    assert feed(ClapDetector(), claps(0.35, count=3)) == []


def test_speech_like_sound_does_not_trigger():
    assert feed(ClapDetector(), speech(6)) == []
    talk = speech(6)
    for k in range(6):  # clicks and plosives inside speech
        s = int((0.5 + k * 0.9) * R)
        c = clap(0.2)
        talk[s:s + c.size] += c
    assert feed(ClapDetector(), talk) == []
    assert feed(ClapDetector(), (0.05 * RNG.standard_normal(5 * R)).astype(np.float32)) == []


def test_long_noise_bursts_are_not_claps():
    x = room(3)
    for start in (1.0, 1.4):
        s = int(start * R)
        x[s:s + int(0.2 * R)] += (0.4 * RNG.standard_normal(int(0.2 * R))).astype(np.float32)
    assert feed(ClapDetector(), x) == []


def test_sensitivity_changes_threshold():
    quiet = claps(0.35, amp=0.02)
    assert feed(ClapDetector(sensitivity=1), quiet) == []
    assert feed(ClapDetector(sensitivity=10), quiet) == [True]
    assert clamp_sensitivity(42) == 10 and clamp_sensitivity("x") == 5


# -- clap wake skill -------------------------------------------------------------
class FakeLoop:
    def __init__(self) -> None:
        self.woken: list[str] = []

    async def wake_by_signal(self, why: str = "signal") -> bool:
        self.woken.append(why)
        return True


async def test_clap_wake_is_opt_in_and_wakes_the_loop():
    ctx = Context(settings=Settings.load())
    loop = FakeLoop()
    ctx.extras["voice_loop"] = loop
    skill = ClapWake(ctx)
    await skill.start()
    assert skill.on is False
    sig = claps(0.35)

    async def play() -> None:
        for tap in ctx.extras["audio_taps"]:
            for i in range(0, sig.size, 480):
                tap(sig[i:i + 480])

    await play()
    await asyncio.sleep(0.01)
    assert loop.woken == []
    assert "on" in await skill.clap_wake_on()
    await play()
    await asyncio.sleep(0.01)
    assert loop.woken == ["clap"]
    # The choice is kept for next time.
    again = ClapWake(ctx)
    assert again.on is True
    assert await skill.clap_wake_off() == "Clap wake is off."
    assert ClapWake(ctx).on is False
    await skill.stop()
    assert skill.tap not in ctx.extras["audio_taps"]


async def test_clap_wake_without_voice_loop():
    ctx = Context(settings=Settings.load())
    skill = ClapWake(ctx)
    assert "isn't running" in await skill.clap_wake_on()
    assert skill.clapped() is False

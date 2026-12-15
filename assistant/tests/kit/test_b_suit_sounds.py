"""Team b: suit sounds (synthesis, event wiring, the on/off tool). No audio is played."""

from __future__ import annotations

import asyncio

import numpy as np

from rosekit.core.context import Context
from rosekit.core.jobs import get_jobs
from rosekit.core.settings import Settings
from rosekit.core.state import Change, Mode
from rosekit.core.tools import Tool
from rosekit.skills import suit_sounds as ss
from rosekit.skills.suit_sounds import SuitSounds, Throttle, chime_for_state, finished_jobs, make_chime


def test_make_chime_shapes_and_volume():
    for kind in ss.CHIMES:
        data = make_chime(kind, 0.5)
        assert data.dtype == np.float32
        assert 0.1 < len(data) / ss.RATE < 0.6
        assert abs(float(np.max(np.abs(data))) - 0.45) < 0.01
    assert float(np.max(np.abs(make_chime("done", 0)))) == 0
    assert float(np.max(np.abs(make_chime("done", 5)))) <= 0.91  # clamped
    try:
        make_chime("kazoo")
    except ValueError:
        pass
    else:
        raise AssertionError


def test_throttle():
    now = [0.0]
    t = Throttle(0.5, clock=lambda: now[0])
    assert t.ready()
    now[0] = 0.2
    assert not t.ready()
    now[0] = 0.8
    assert t.ready()


def test_state_mapping():
    assert chime_for_state(Change(Mode.ASLEEP, Mode.LISTENING, "", 0)) == "listening"
    assert chime_for_state(Change(Mode.MUTED, Mode.LISTENING, "", 0)) == "listening"
    assert chime_for_state(Change(Mode.SPEAKING, Mode.LISTENING, "", 0)) is None
    assert chime_for_state(Change(Mode.LISTENING, Mode.THINKING, "", 0)) is None


def test_finished_jobs():
    class J:
        def __init__(self, s):
            self.status = s

    chimes, now = finished_jobs({}, {1: J("running")})
    assert chimes == [] and now == {1: "running"}
    chimes, now = finished_jobs(now, {1: J("done"), 2: J("failed")})
    assert chimes == ["done", "error"]
    chimes, _ = finished_jobs(now, {1: J("done"), 2: J("failed")})
    assert chimes == []


async def _skill(monkeypatch):
    ctx = Context(settings=Settings.load())
    played = []
    monkeypatch.setattr(ss, "_default_player", lambda: (lambda data, rate: played.append((len(data), rate))))
    skill = SuitSounds(ctx)
    skill.throttle = Throttle(0.0)
    await skill.start()
    return ctx, skill, played


async def test_events_play_chimes(monkeypatch):
    ctx, skill, played = await _skill(monkeypatch)
    ctx.state.to(Mode.LISTENING)
    await ctx.notice("Server down", priority="high")
    await ctx.notice("fyi", priority="normal")

    async def boom():
        raise RuntimeError("nope")

    ctx.tools.add(Tool("boom", "fails", boom))
    await ctx.tools.call("boom", {})
    board = get_jobs(ctx)
    job = board.add("thing")
    board.finish(job.id, "done")
    await asyncio.sleep(0.05)
    assert sorted(skill.played) == sorted(["listening", "warning", "error", "done"])
    assert len(played) == 4
    await skill.stop()
    ctx.state.to(Mode.ASLEEP)
    ctx.state.to(Mode.LISTENING)
    await ctx.notice("again", priority="high")
    assert sorted(skill.played) == sorted(["listening", "warning", "error", "done"])


async def test_off_setting_and_tool(monkeypatch):
    ctx, skill, played = await _skill(monkeypatch)
    assert await skill.suit_sounds(False) == "Suit sounds off."
    await ctx.notice("x", priority="high")
    assert skill.played == []
    assert await skill.suit_sounds(True) == "Suit sounds on."
    assert ctx.settings.get("suit_sounds", "on") is True
    # Remembered across a restart, without touching the settings file.
    await skill.suit_sounds(False)
    ctx2 = Context(settings=Settings.load())
    again = SuitSounds(ctx2)
    await again.start()
    assert ctx2.settings.get("suit_sounds", "on") is False
    await again.stop()


async def test_no_sounddevice_is_silent(monkeypatch):
    ctx = Context(settings=Settings.load())
    monkeypatch.setattr(ss, "_default_player", lambda: None)
    skill = SuitSounds(ctx)
    await skill.start()
    assert skill.chime("done") is False
    assert "pip install sounddevice" in await skill.suit_sounds(True)
    await skill.stop()


async def test_volume_zero_plays_nothing(monkeypatch):
    ctx, skill, played = await _skill(monkeypatch)
    ctx.settings.set("suit_sounds", "volume", 0.0)
    assert skill.chime("done") is False

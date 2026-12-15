"""Body breaks: the scheduler on a fake clock, quiet hours, and the skill's checks."""

from __future__ import annotations

from datetime import time as dtime

import pytest

from rosekit.core.context import Context
from rosekit.core.settings import Settings
from rosekit.core.state import Mode
from rosekit.skills.body_breaks import BodyBreaks, BreakScheduler, in_window, parse_window


def run(s: BreakScheduler, start: float, end: float, idle: float = 0.0, step: float = 30.0):
    out, t = [], start
    while t <= end:
        kind = s.tick(t, idle)
        if kind:
            out.append((t, kind))
        t += step
    return out


def test_schedule_while_working():
    events = run(BreakScheduler(), 0, 3700)
    assert events == [(1200, "eyes"), (2400, "eyes"), (2700, "posture"), (3600, "water"), (3630, "eyes")]



def test_gap_restarts_eye_clock():
    s = BreakScheduler()
    run(s, 0, 1000)
    s.tick(1400, idle_for=400)
    s.tick(1500, idle_for=0)
    assert s.last["eyes"] == 1500 and s.last["water"] == 0  # a short gap doesn't reset water
    events = run(s, 1530, 2700)
    assert events[0] == (2700, "eyes")


def test_long_gap_resets_water_and_drinking_resets_it():
    s = BreakScheduler()
    run(s, 0, 100)
    s.tick(100 + 2000, idle_for=2000)
    s.tick(2200, idle_for=0)
    assert s.last["water"] == 2200
    s.drank(3000)
    assert s.last["water"] == 3000


def test_blocked_waits_then_fires():
    s = BreakScheduler()
    run(s, 0, 1170)
    assert s.tick(1200, blocked=True) is None
    assert s.tick(1230) == "eyes"


def test_ticks_far_apart_look_like_a_gap():
    s = BreakScheduler()
    s.tick(0)
    assert s.tick(1200) is None  # no ticks in between (laptop asleep): treated as a break
    assert s.last["eyes"] == 1200


def test_quiet_window():
    assert parse_window("23:00-08:00") == (dtime(23), dtime(8))
    assert parse_window("25:00-08:00") is None and parse_window("") is None
    assert in_window(dtime(23, 30), "23:00-08:00") and in_window(dtime(7, 59), "23:00-08:00")
    assert not in_window(dtime(8, 0), "23:00-08:00") and not in_window(dtime(12), "23:00-08:00")
    assert in_window(dtime(13), "12:00-14:00") and not in_window(dtime(14), "12:00-14:00")
    assert not in_window(dtime(13), "nonsense")


@pytest.fixture
def skill(monkeypatch):
    ctx = Context(settings=Settings.load())
    ctx.settings.values["breaks"]["quiet"] = ""
    b = BodyBreaks(ctx)
    b._configure()

    async def idle():
        return 0.0

    monkeypatch.setattr(b, "idle_for", idle)
    notices = []
    ctx.bus.on("notice", lambda e: notices.append(e.data))
    return b, ctx, notices


async def walk(b, start, end):
    """Step the skill every 30 seconds like its loop does; returns what it reminded."""
    out, t = [], start
    while t <= end:
        kind = await b.step(t)
        if kind:
            out.append((t, kind))
        t += 30
    return out


async def test_step_reminds_and_respects_meetings_and_speech(skill):
    b, ctx, notices = skill
    assert await walk(b, 0, 1170) == []
    ctx.extras["in_meeting"] = True
    assert await b.step(1200) is None
    ctx.extras.pop("in_meeting")
    ctx.state.to(Mode.SPEAKING)
    assert await b.step(1230) is None
    ctx.state.to(Mode.ASLEEP)
    assert await b.step(1260) == "eyes"
    assert notices[-1]["priority"] == "high" and "20 feet" in notices[-1]["text"]
    assert "1 eye breaks" in await b.breaks_today()


async def test_quiet_hours_and_off(skill):
    b, ctx, _ = skill
    ctx.settings.values["breaks"]["quiet"] = "00:00-23:59"
    assert await walk(b, 0, 1290) == []
    ctx.settings.values["breaks"]["quiet"] = ""
    assert "off" in await b.breaks_off()
    assert await b.step(1320) is None
    assert "on" in await b.breaks_on()
    assert await b.step(1350) == "eyes"


async def test_unknown_idle_and_no_focus_means_no_reminder():
    ctx = Context(settings=Settings.load())
    b = BodyBreaks(ctx)

    async def unknown():
        return None

    b.idle_for = unknown
    assert await b.step(5000) is None


async def test_water_log_and_focus_stretch(skill):
    b, _, _ = skill
    assert "1 glass of water" in await b.drank_water()
    assert "2 glasses" in await b.drank_water()
    assert "2 glasses of water" in await b.breaks_today()
    await walk(b, 0, 1800)
    b.focus_started = 0.0 + 1
    b.focus_ended(1830.0)
    assert await b.step(1830) == "posture"

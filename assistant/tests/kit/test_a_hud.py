"""Team a: HUD, boot sequence, welcome back, mission clock and phone HUD link."""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta

import pytest

from rosekit.core.context import Context
from rosekit.core.pages import get_pages
from rosekit.core.settings import Settings
from rosekit.core.state import Mode
from rosekit.skills import _hud_core as core
from rosekit.skills import boot as boot_mod
from rosekit.skills import hud as hud_mod
from rosekit.skills import mission_clock as mc
from rosekit.skills.boot import Boot
from rosekit.skills.hud import Hud, draw_hud
from rosekit.skills.mission_clock import MissionClock, parse_deadline
from rosekit.skills.welcome_back import WelcomeBack

NOW = datetime(2026, 12, 13, 15, 0)  # a Sunday


def make_ctx():
    ctx = Context(settings=Settings.load())
    ctx.shown = []  # type: ignore[attr-defined]
    ctx.said = []  # type: ignore[attr-defined]
    ctx.set_screen(lambda kind, text: ctx.shown.append((kind, text)))

    async def speak(text):
        ctx.said.append(text)

    ctx.set_voice(speak)
    return ctx


# -- pure helpers ------------------------------------------------------------------------
def test_countdown_and_durations():
    assert core.countdown(2 * 86400 + 4 * 3600 + 59) == "T-2d 4h"
    assert core.countdown(5 * 3600 + 12 * 60) == "T-5h 12m"
    assert core.countdown(30) == "T-1m"
    assert core.countdown(-5) == "T-0"
    assert core.duration_words(3600 + 300) == "1 hour and 5 minutes"
    assert core.duration_words(50 * 60) == "50 minutes"
    assert core.duration_words(86400 + 3 * 3600) == "1 day and 3 hours"
    assert core.clock_text(datetime(2026, 1, 1, 18, 5)) == "6:05 PM"


def test_hud_state_from_readings():
    jobs = [{"title": "old", "progress": 1, "status": "done"}, {"title": "build", "progress": 0.4, "status": "running"}]
    missions = [{"name": "Later", "at": (NOW + timedelta(days=9)).timestamp()},
                {"name": "GSoC", "at": (NOW + timedelta(days=2, hours=4)).timestamp()}]
    s = core.build_hud_state(NOW, cpu=42.4, gpu={"util": 35, "temp": 61}, battery={"percent": 80, "plugged": True},
                             weather={"temp": 21, "desc": "cloudy"}, jobs=jobs, missions=missions)
    rings = {r["key"]: r for r in s["rings"]}
    assert list(rings) == ["cpu", "gpu", "battery", "weather", "time"]
    assert rings["cpu"]["text"] == "42%" and rings["cpu"]["value"] == pytest.approx(0.424)
    assert rings["gpu"]["text"] == "35% 61°C"
    assert rings["battery"]["text"].startswith("80%")
    assert rings["weather"]["text"] == "21° cloudy"
    assert rings["time"]["text"] == "3:00 PM"
    assert s["jobs"][0]["title"] == "build"  # running first
    assert s["missions"][0] == {"name": "GSoC", "countdown": "T-2d 4h", "at": missions[1]["at"], "passed": False}
    assert s["on"] is True


def test_hud_state_with_nothing_available():
    s = core.build_hud_state(NOW)
    rings = {r["key"]: r for r in s["rings"]}
    assert rings["cpu"]["value"] is None and rings["cpu"]["text"] == "n/a"
    assert rings["gpu"]["value"] is None
    assert rings["battery"]["text"] == "AC"
    assert rings["weather"]["text"] == "--"
    assert s["jobs"] == [] and s["missions"] == []


def test_readers_parse():
    a = core.parse_proc_stat("cpu  100 0 100 800 0 0 0 0 0 0\ncpu0 1 2 3 4")
    b = core.parse_proc_stat("cpu  150 0 150 900 0 0 0 0 0 0\n")
    assert core.cpu_percent_between(a, b) == pytest.approx(50.0)
    assert core.cpu_percent_between(None, b) is None
    assert core.parse_nvidia_smi("35, 61\n") == {"util": 35.0, "temp": 61.0}
    assert core.parse_nvidia_smi("[N/A], 40") is None
    assert core.parse_weather({"current": {"temperature_2m": 19.6, "weather_code": 3}}) == {"temp": 19.6,
                                                                                           "desc": "cloudy"}
    assert core.parse_weather({}) is None


def test_cpu_reader_uses_proc_stat(tmp_path, monkeypatch):
    monkeypatch.setitem(__import__("sys").modules, "psutil", None)  # as if it weren't installed
    stat = tmp_path / "stat"
    stat.write_text("cpu  100 0 100 800 0 0 0 0\n")
    r = core.CpuReader(str(stat))
    assert r.read() is None
    stat.write_text("cpu  200 0 100 900 0 0 0 0\n")
    assert r.read() == pytest.approx(50.0)


def test_roll_call_lines():
    line = core.build_roll_call("Sam", True, failed=0, homelab=True, host="anton", reminders_today=3)
    assert line == "All systems online, Sam. Voice ready. Homelab reachable. 3 reminders today."
    line = core.build_roll_call("Sam", False, failed=2, homelab=False, host="anton", reminders_today=1,
                                mission={"name": "Launch", "at": 1000 + 7200}, now=1000)
    assert "2 skills didn't load" in line and "Voice is off" in line
    assert "Homelab anton isn't answering" in line and "1 reminder today" in line
    assert "Launch in 2 hours" in line
    items = [{"at": (NOW + timedelta(hours=2)).timestamp()}, {"at": (NOW + timedelta(days=1)).timestamp()},
             {"at": (NOW - timedelta(hours=1)).timestamp()}]
    assert core.reminders_today(items, NOW) == 1


def test_welcome_line():
    assert core.build_welcome_line("Sam", 2 * 3600, []) == \
        "Welcome back, Sam. You were away 2 hours and nothing came in."
    line = core.build_welcome_line("Sam", 3600, [{"kind": "message"}, {"kind": "message"}, {"kind": "reminder"}])
    assert line == "Welcome back, Sam. You were away 1 hour; 2 messages and 1 reminder came in."


def test_missed_details_hides_message_text():
    lines = core.missed_details([
        {"ts": 1, "kind": "message", "sender": "Priya", "app": "telegram", "text": "secret plans"},
        {"ts": 2, "kind": "reminder", "text": "Reminder: stand up"},
    ])
    assert lines == ["Reminder: stand up", "A message from Priya on telegram."]
    assert not any("secret" in x for x in lines)


def test_phone_link_and_lan_ip(monkeypatch):
    assert core.phone_link("192.168.1.5", 8767, "k") == "http://192.168.1.5:8767/p/hud?key=k"

    class FakeSock:
        def __init__(self, *a):
            self.addr = None

        def connect(self, addr):
            self.addr = addr

        def getsockname(self):
            assert self.addr == ("192.0.2.1", 80)
            return ("192.168.1.5", 5555)

        def close(self):
            pass

    monkeypatch.setattr(core.socket, "socket", FakeSock)
    assert core.lan_ip() == "192.168.1.5"


# -- mission clock -------------------------------------------------------------------------
@pytest.mark.parametrize("text,expected", [
    ("Dec 20 6pm", datetime(2026, 12, 20, 18, 0)),
    ("december 20th at 18:30", datetime(2026, 12, 20, 18, 30)),
    ("20 Dec", datetime(2026, 12, 20, 23, 59)),
    ("by dec 20, 6 pm", datetime(2026, 12, 20, 18, 0)),
    ("6pm dec 20", datetime(2026, 12, 20, 18, 0)),
    ("jan 3", datetime(2027, 1, 3, 23, 59)),
    ("2027-01-05", datetime(2027, 1, 5, 23, 59)),
    ("in 3 days", datetime(2026, 12, 16, 15, 0)),
    ("in 3 days at 6pm", datetime(2026, 12, 16, 18, 0)),
    ("in a week", datetime(2026, 12, 20, 15, 0)),
    ("in 5 hours", datetime(2026, 12, 13, 20, 0)),
    ("tomorrow 9am", datetime(2026, 12, 14, 9, 0)),
    ("friday", datetime(2026, 12, 18, 23, 59)),
    ("next sunday 5pm", datetime(2026, 12, 20, 17, 0)),
    ("tonight", datetime(2026, 12, 13, 21, 0)),
    ("9pm", datetime(2026, 12, 13, 21, 0)),
    ("feb 30", None),
    ("whenever", None),
])
def test_parse_deadline(text, expected):
    assert parse_deadline(text, NOW) == expected


def test_mission_helpers():
    ms = [{"name": "GSoC proposal", "at": 100.0}, {"name": "Launch", "at": 200.0}]
    assert mc.find_mission(ms, "gsoc")["name"] == "GSoC proposal"
    assert mc.find_mission(ms, "nothing") is None
    assert mc.badge_text({"name": "Launch", "at": 3 * 3600 + 100}, 100) == "T-3h 0m Launch"
    assert mc.list_line([], 0) == "No missions on the clock."
    assert mc.list_line(ms, 0).startswith("2 missions: GSoC proposal in")


async def test_mission_add_list_remove_and_badge():
    ctx = make_ctx()
    sk = MissionClock(ctx)
    await sk.start()
    try:
        assert "couldn't understand" in await sk.mission_add("Launch", "whenever")
        reply = await sk.mission_add("Launch", "in 3 days")
        assert reply.startswith("Mission Launch is on the clock for") and "3 days" in reply
        assert ("badge", "T-3d 0h Launch") in ctx.shown or any(k == "badge" and v.endswith("Launch")
                                                               for k, v in ctx.shown)
        assert "1 mission: Launch in" in await sk.mission_list()
        assert ctx.extras["missions"]()[0]["name"] == "Launch"
        # Saved to disk
        again = MissionClock(ctx)
        await again.start()
        assert [m["name"] for m in again.missions] == ["Launch"]
        await again.stop()
        assert "didn't find" in await sk.mission_remove("nope")
        assert await sk.mission_remove("launch") == "Removed Launch from the mission clock."
        assert ("badge", "") in ctx.shown
        assert await ctx.undo.undo() == "Undone: removing mission Launch."
        assert [m["name"] for m in sk.missions] == ["Launch"]
    finally:
        await sk.stop()


async def test_mission_due_makes_one_notice():
    ctx = make_ctx()
    seen = []
    ctx.bus.on("notice", lambda e: seen.append(e["text"]))
    sk = MissionClock(ctx)
    sk.missions = [{"name": "Demo", "at": time.time() - 5}]
    await sk.tick()
    await sk.tick()
    assert seen == ["Mission time: Demo is due now."]
    await sk.tick(now=time.time() + mc.KEEP_PASSED + 10)
    assert sk.missions == []


# -- HUD --------------------------------------------------------------------------------
class FakeCanvas:
    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        return lambda *a, **k: self.calls.append((name, a, k))


def test_draw_hud_draws_arcs_for_known_values():
    s = core.build_hud_state(NOW.replace(minute=30), cpu=90, battery={"percent": 10, "plugged": False},
                             jobs=[{"title": "x", "progress": 0.5, "status": "running"}],
                             missions=[{"name": "M", "at": NOW.replace(minute=30).timestamp() + 600}])
    c = FakeCanvas()
    draw_hud(c, s)
    arcs = [k for n, _, k in c.calls if n == "create_arc"]
    assert len(arcs) == 3  # cpu, battery, time (gpu and weather unknown)
    assert arcs[0]["outline"] == hud_mod.AMBER and arcs[1]["outline"] == hud_mod.RED
    texts = [k.get("text") for n, _, k in c.calls if n == "create_text"]
    assert "T-10m" in texts and "x" in texts


async def quiet_hud(ctx):
    sk = Hud(ctx)
    sk.weather.at = time.monotonic()  # no network in tests

    async def no_gpu():
        return None

    sk.gpu.read = no_gpu
    await sk.start()
    return sk


async def test_hud_show_hide_with_tk_window():
    ctx = make_ctx()
    calls = []
    ctx.extras["tk_call"] = calls.append
    sk = await quiet_hud(ctx)
    try:
        assert get_pages(ctx).pages["hud"].phone_ok is True
        assert await sk.hud_show() == "HUD is on."
        assert calls, "the overlay should be drawn in the Tk thread"
        st = get_pages(ctx).state("hud")
        assert st["on"] is True and [r["key"] for r in st["rings"]][-1] == "time"
        assert await sk.hud_show() == "The HUD is already on."
        assert await sk.hud_toggle() == "HUD is off."
        assert get_pages(ctx).state("hud") == {"on": False}
        assert await sk.hud_hide() == "The HUD wasn't on."
    finally:
        await sk.stop()


async def test_hud_falls_back_to_page(monkeypatch):
    ctx = make_ctx()
    sk = await quiet_hud(ctx)
    try:
        assert "aren't running" in await sk.hud_show()
        opened = []
        monkeypatch.setattr("rosekit.desktop.extras.open_path", opened.append)
        get_pages(ctx).runners.append(object())
        assert await sk.hud_show() == "The HUD is open in your browser."
        assert opened == ["http://127.0.0.1:8770/p/hud"]
        assert get_pages(ctx).state("hud")["on"] is True
        await sk.hud_hide()
    finally:
        get_pages(ctx).runners.clear()
        await sk.stop()


async def test_phone_hud_link_respects_owner_switch(monkeypatch):
    ctx = make_ctx()
    sk = await quiet_hud(ctx)
    try:
        reply = await sk.phone_hud_link()
        assert "owner-only switch" in reply and "restart" in reply
        assert ctx.settings.get("owner_only", "phone_hud") is False  # never switched on by Rose
        ctx.settings.values["owner_only"]["phone_hud"] = True  # as if the owner did it
        assert "Restart Rose" in await sk.phone_hud_link()
        pages = get_pages(ctx)
        pages.phone_on = True
        monkeypatch.setattr(hud_mod, "lan_ip", lambda: "192.168.1.5")
        reply = await sk.phone_hud_link()
        key = pages.phone_key()
        assert reply == "The link is on your screen. Open it on your phone while it's on the same Wi-Fi."
        assert key not in reply
        assert any(k == "phone_hud" and f"http://192.168.1.5:8771/p/hud?key={key}" in v for k, v in ctx.shown)
        assert key not in str(pages.state("hud"))
    finally:
        await sk.hide_hud()
        await sk.stop()


# -- boot sequence ---------------------------------------------------------------------------
class FakeHomelab:
    def __init__(self, code=0, delay=0.0):
        self.code, self.delay, self.cmds = code, delay, []

    async def ssh(self, command, timeout=20):
        self.cmds.append(command)
        await asyncio.sleep(self.delay)
        return self.code, ""


class FakeSM:
    def __init__(self, skills, failed=None):
        self.skills, self.failed = skills, failed or {}


class FakeBasics:
    def __init__(self, items):
        self.items = items


async def test_boot_roll_call_and_event():
    ctx = make_ctx()
    ctx.extras["voice_loop"] = object()
    hl = FakeHomelab()
    soon = (datetime.now() + timedelta(minutes=1)).timestamp()
    ctx.extras["skill_manager"] = FakeSM({"homelab": hl, "basics": FakeBasics([{"at": soon}])}, {"x": "err"})
    sk = Boot(ctx)
    await sk.start()
    try:
        line = await sk.boot_sequence()
        assert line.startswith("Systems online")
        assert "Voice ready." in line and "1 skill didn't load." in line and "Homelab reachable." in line
        assert hl.cmds == ["true"]
        await ctx.bus.emit("rose.started", source="app")
        for _ in range(50):
            await asyncio.sleep(0.01)
            if ctx.said:
                break
        assert ctx.said and ctx.said[0].startswith("Systems online")
        ctx.said.clear()
        ctx.settings.values["hud"]["boot_sequence"] = False
        await ctx.bus.emit("rose.started", source="app")
        await asyncio.sleep(0.05)
        assert ctx.said == []
    finally:
        await sk.stop()


async def test_boot_slow_homelab_is_capped(monkeypatch):
    monkeypatch.setattr(boot_mod, "BUDGET", 0.5)
    ctx = make_ctx()
    ctx.extras["skill_manager"] = FakeSM({"homelab": FakeHomelab(delay=10)})
    started = time.monotonic()
    line = await Boot(ctx).roll_call()
    assert time.monotonic() - started < 2
    assert line.startswith("All systems online") and "isn't answering" in line and "Voice is off." in line


# -- welcome back ------------------------------------------------------------------------------
async def test_welcome_back_after_time_away():
    ctx = make_ctx()
    sk = WelcomeBack(ctx)
    await sk.start()
    try:
        sk.last_command = time.time() - 2 * 3600
        await ctx.bus.emit("notice", text="hi", sender="Priya", kind="message")
        await ctx.bus.emit("notice", text="Reminder: call the bank", kind="reminder", priority="high")
        ctx.state.to(Mode.LISTENING, "wake word")
        ctx.state.to(Mode.THINKING, "question")
        assert sk.pending == f"Welcome back, {ctx.owner}. You were away 2 hours; 1 message and 1 reminder came in." \
            or sk.pending.startswith(f"Welcome back, {ctx.owner}. You were away 2 hours")
        ctx.state.to(Mode.SPEAKING, "answer")
        ctx.state.to(Mode.LISTENING, "follow-up")
        for _ in range(50):
            await asyncio.sleep(0.01)
            if ctx.said:
                break
        assert ctx.said and ctx.said[0].startswith("Welcome back")
        assert sk.pending is None
        # A quick second command doesn't welcome again.
        ctx.state.to(Mode.THINKING, "question")
        assert sk.pending is None
        report = await sk.what_did_i_miss()
        assert report.startswith("While you were away for 2 hours, 2 notices came in.")
        assert "Reminder: call the bank" in report and "A message from Priya" in report and "hi" not in report.split()
    finally:
        await sk.stop()


async def test_welcome_back_ignores_guests_and_short_gaps():
    ctx = make_ctx()
    sk = WelcomeBack(ctx)
    await sk.start()
    try:
        sk.last_command = time.time() - 2 * 3600
        ctx.state.to(Mode.LISTENING, "guest wake word")
        ctx.state.to(Mode.THINKING, "guest question")
        assert sk.pending is None
        sk.last_command = time.time() - 60
        ctx.state.to(Mode.LISTENING, "follow-up")
        ctx.state.to(Mode.THINKING, "question")
        assert sk.pending is None
        assert (await sk.what_did_i_miss()).endswith("nothing came in.")
    finally:
        await sk.stop()


async def test_speak_aside_puts_state_back():
    ctx = make_ctx()

    async def speak(text):
        ctx.state.to(Mode.SPEAKING, "speak")
        ctx.said.append(text)

    ctx.set_voice(speak)
    assert await core.speak_aside(ctx, "Hello.")
    assert ctx.state.mode is Mode.ASLEEP and ctx.said == ["Hello."]
    ctx.state.mute()
    assert not await core.speak_aside(ctx, "Quiet.", wait=0)
    assert ctx.said == ["Hello."]

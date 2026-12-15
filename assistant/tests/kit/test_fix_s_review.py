"""Fixer S: time parsing, calendar move, plugin checks, skill name clashes, phone HUD stop."""

from __future__ import annotations

import socket
from datetime import date, datetime

import pytest

from rosekit.core.context import Context
from rosekit.core.pages import Pages
from rosekit.core.settings import Settings
from rosekit.core.skills import Skill, SkillManager
from rosekit.core.tools import tool
from rosekit.skills.calendar_voice import CalendarVoice, parse_start, time_near
from rosekit.skills.messages import parse_when
from rosekit.skills.plugin_store import PluginStore, check_source

NOW = datetime(2026, 12, 13, 15, 0)  # a Sunday, 3 PM


# -- 1. parse_when keeps decimals ------------------------------------------------------
@pytest.mark.parametrize(("text", "want"), [
    ("in 1.5 hours", datetime(2026, 12, 13, 16, 30)),
    ("in 2.5 minutes", datetime(2026, 12, 13, 15, 2, 30)),
    ("9 p.m.", datetime(2026, 12, 13, 21, 0)),
    ("9p.m.", datetime(2026, 12, 13, 21, 0)),
    ("tomorrow 8 a.m.", datetime(2026, 12, 14, 8, 0)),
    ("9.30 pm", datetime(2026, 12, 13, 21, 30)),
    ("6pm.", datetime(2026, 12, 13, 18, 0)),
])
def test_parse_when_decimals_and_dotted_ampm(text, want):
    assert parse_when(text, NOW) == want


@pytest.mark.parametrize("text", ["in nan hours", "in 1e30 hours", "in -2 hours", "in many hours"])
def test_parse_when_rejects_bad_amounts(text):
    assert parse_when(text, NOW) is None


async def test_remind_me_uses_decimal_hours(private_dirs, monkeypatch):
    from rosekit.skills import basics

    monkeypatch.setattr(basics, "parse_when", lambda w: parse_when(w, NOW))
    ctx = Context(settings=Settings.load())
    sk = next(c for c in vars(basics).values() if isinstance(c, type) and issubclass(c, Skill)
              and c is not Skill and hasattr(c, "remind_me"))(ctx)
    sk.items = []
    sk._save = lambda: None
    assert "4:30 PM" in await sk.remind_me("tea", "in 1.5 hours")


# -- 2. relative calendar times count from now ------------------------------------------
def test_parse_start_relative_uses_now():
    assert parse_start("in 2 hours", now=NOW) == datetime(2026, 12, 13, 17, 0)
    assert parse_start("in 1.5 hours", now=NOW) == datetime(2026, 12, 13, 16, 30)
    assert parse_start("tomorrow in 2 hours", now=NOW) == datetime(2026, 12, 14, 17, 0)
    # Clock times still land on the day said.
    assert parse_start("friday at 6pm", now=NOW) == datetime(2026, 12, 18, 18, 0)
    assert parse_start("9am", now=NOW) == datetime(2026, 12, 13, 9, 0)
    assert parse_start("friday at 6pm", date(2026, 12, 13)) == datetime(2026, 12, 18, 18, 0)


# -- 3. move keeps the event's day; bare hour picks the nearer half ---------------------
@pytest.mark.parametrize(("old", "to", "want"), [
    (datetime(2026, 12, 13, 15, 0), "5", datetime(2026, 12, 13, 17, 0)),
    (datetime(2026, 12, 13, 15, 0), "to 5", datetime(2026, 12, 13, 17, 0)),
    (datetime(2026, 12, 13, 15, 0), "5:30", datetime(2026, 12, 13, 17, 30)),
    (datetime(2026, 12, 13, 15, 0), "5 am", datetime(2026, 12, 13, 5, 0)),
    (datetime(2026, 12, 13, 15, 0), "17:30", datetime(2026, 12, 13, 17, 30)),
    (datetime(2026, 12, 13, 9, 0), "11", datetime(2026, 12, 13, 11, 0)),
    (datetime(2026, 12, 13, 11, 0), "1", datetime(2026, 12, 13, 13, 0)),
    (datetime(2026, 12, 15, 15, 0), "4 p.m.", datetime(2026, 12, 15, 16, 0)),
])
def test_time_near(old, to, want):
    assert time_near(old, to) == want


async def test_calendar_move_today_bare_hour(private_dirs, monkeypatch):
    ctx = Context(settings=Settings.load())
    cal = CalendarVoice(ctx)
    today = date.today()
    start = datetime.combine(today, datetime.min.time()).replace(hour=15)
    ev = {"id": "e1", "summary": "call",
          "start": {"dateTime": start.astimezone().isoformat()},
          "end": {"dateTime": start.replace(hour=16).astimezone().isoformat()}}
    calls = []

    async def find(words, day=None):
        return [ev]

    async def request(method, url, **kw):
        calls.append((method, kw))
        return {}

    cal.find = find
    monkeypatch.setattr(cal.google, "request", request)
    reply = await cal.calendar_move("call", "5")
    assert "5 PM" in reply
    patch = calls[0][1]["json"]
    new = datetime.fromisoformat(patch["start"]["dateTime"]).astimezone().replace(tzinfo=None)
    assert new == start.replace(hour=17)
    # Still a guarded calendar change.
    from rosekit.core.tools import collect
    assert {t.name: t.action_kind for t in collect(cal, owner_skill="calendar")}["calendar_move"] == "calendar_change"


# -- 4. plugin checks and plugin names --------------------------------------------------
SKILL = "from rosekit.core.skills import Skill\nclass P(Skill):\n    name = 'p'\n"


@pytest.mark.parametrize(("extra", "word"), [
    ("def f(self):\n    return self.ctx.settings.secrets\n", "secrets"),
    ("def f(s):\n    return vars(s)['secrets']\n", "secrets"),
    ("def f(s):\n    return s.__dict__\n", "__dict__"),
    ("async def f(hub, c):\n    await hub.send(c, 'hi', approved=True)\n", "Allow"),
    ("async def f(hub, c, x):\n    await hub.send(c, 'hi', approved=x)\n", "Allow"),
    ("async def f(hub, c):\n    await hub.send(c, 'hi', **{'approved': True})\n", "approved"),
    ("def f(o):\n    return getattr(o, 'secrets')\n", "secrets"),
])
def test_strict_check_blocks_secrets_and_preapproved_sends(extra, word):
    problems = check_source(SKILL + extra, strict=True)
    assert problems and any(word in p for p in problems), problems


def test_strict_check_still_allows_ordinary_send():
    assert check_source(SKILL + "async def f(hub, c):\n    await hub.send(c, 'hi', approved=False)\n") == []


@pytest.mark.parametrize("bad", ["../x", "../../etc/passwd", "a/b", "/abs", "x.py", "", ".."])
async def test_remove_plugin_rejects_paths(private_dirs, bad):
    from rosekit.core.paths import skills_dir

    victim = skills_dir() / "x.py"
    victim.write_text("keep me")
    ctx = Context(settings=Settings.load())
    reply = await PluginStore(ctx).remove_plugin(bad)
    assert victim.exists() and "Removed" not in reply


async def test_remove_plugin_removes_a_real_plugin(private_dirs):
    from rosekit.core.paths import skills_dir

    folder = skills_dir() / "plugins"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "pomodoro.py").write_text("x")
    (folder / "pomodoro.json").write_text("{}")
    reply = await PluginStore(Context(settings=Settings.load())).remove_plugin(" Pomodoro ")
    assert reply == "Removed pomodoro."
    assert not (folder / "pomodoro.py").exists() and not (folder / "pomodoro.json").exists()


# -- 5. a user skill can't take a loaded skill's name or tool ---------------------------
class Builtin(Skill):
    name = "clock"
    stopped = False

    @tool("what_time", "Time.")
    async def what_time(self) -> str:
        return "builtin"

    async def stop(self) -> None:
        type(self).stopped = True


async def test_user_skill_cannot_replace_loaded_skill(private_dirs, caplog):
    ctx = Context(settings=Settings.load())
    user_dir = private_dirs / "config" / "skills"
    mgr = SkillManager(ctx, user_dir)
    assert await mgr.add(Builtin(ctx))
    (user_dir / "clash.py").write_text(
        "from rosekit.core.skills import Skill\nfrom rose.core.tools import tool\n"
        "class Mine(Skill):\n    name = 'clock'\n"
        "    @tool('other_tool', 'x')\n    async def t(self):\n        return 'mine'\n")
    (user_dir / "toolclash.py").write_text(
        "from rosekit.core.skills import Skill\nfrom rose.core.tools import tool\n"
        "class Mine2(Skill):\n    name = 'mine2'\n"
        "    @tool('what_time', 'x')\n    async def t(self):\n        return 'mine'\n")
    with caplog.at_level("WARNING", logger="rosekit.skills"):
        await mgr.scan_user_dir()
    assert isinstance(mgr.skills["clock"], Builtin) and not Builtin.stopped
    assert "mine2" not in mgr.skills
    assert await ctx.tools.call("what_time", {}) == "builtin"
    assert "other_tool" not in ctx.tools.names
    assert "already loaded" in caplog.text and "already belongs" in caplog.text
    # Reloading a user's own file still works (its old copy is removed first).
    (user_dir / "own.py").write_text(
        "from rosekit.core.skills import Skill\nfrom rose.core.tools import tool\n"
        "class Own(Skill):\n    name = 'own'\n"
        "    @tool('own_tool', 'x')\n    async def t(self):\n        return 'v1'\n")
    await mgr.scan_user_dir()
    assert await ctx.tools.call("own_tool", {}) == "v1"
    await mgr._load_file(user_dir / "own.py")
    assert "own" in mgr.skills


# -- 6. phone HUD stops when the switch goes off ----------------------------------------
def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def test_stop_phone_leaves_local_pages(private_dirs):
    pages = Pages(_free_port(), _free_port())
    await pages.start(phone=True)
    try:
        assert pages.phone_on and len(pages.runners) == 2
        await pages.stop_phone()
        assert not pages.phone_on and len(pages.runners) == 1
        await pages.stop_phone()  # twice is fine
    finally:
        await pages.stop()


async def test_hud_stops_phone_server_when_switch_off(private_dirs):
    from rosekit.skills.hud import Hud

    ctx = Context(settings=Settings.load())
    pages = ctx.extras["pages"] = Pages(_free_port(), _free_port())
    ctx.settings.values["owner_only"]["phone_hud"] = True
    await pages.start(phone=True)
    sk = Hud(ctx)
    try:
        await sk.check_phone_switch()
        assert pages.phone_on  # switch on: left alone
        sk.phone_feed = True
        ctx.settings.values["owner_only"]["phone_hud"] = False  # the owner turned it off
        await sk.check_phone_switch()
        assert not pages.phone_on and not sk.phone_feed and len(pages.runners) == 1
    finally:
        await sk.stop()
        await pages.stop()

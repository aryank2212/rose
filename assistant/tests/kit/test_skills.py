import json
from datetime import datetime

import httpx
import pytest

from conftest import FakeBrain, FakeDesktop
from rosekit.app import NoBrain
from rosekit.brain.base import Conversation
from rosekit.core.context import Context
from rosekit.core.settings import OwnerPass, Settings
from rosekit.core.skills import SkillManager
from rosekit.core.tools import FORBIDDEN_TOOL_WORDS
from rosekit.skills.dictation import spoken_to_text
from rosekit.skills.messages import parse_when


@pytest.fixture
async def rose(private_dirs):
    ctx = Context(settings=Settings.load())
    ctx.brain = FakeBrain()
    ctx.desktop = FakeDesktop()
    mgr = SkillManager(ctx, private_dirs / "config" / "skills")
    await mgr.load_builtin()
    yield ctx, mgr
    for name in list(mgr.skills):
        await mgr.remove(name)


async def test_every_builtin_skill_loads(rose):
    ctx, mgr = rose
    assert mgr.failed == {}
    names = ctx.tools.names
    assert len(names) > 40
    assert not [n for n in names if any(w in n for w in FORBIDDEN_TOOL_WORDS)]
    for expected in ("open_app", "send_message", "draft_message", "look_at_screen", "start_dictation",
                     "hand_to_agent", "homelab_status", "start_teaching", "what_was_i_doing", "start_focus",
                     "space_picture", "daily_brief", "self_check", "look_through_camera", "remind_me"):
        assert expected in names


async def test_desktop_tools(rose):
    ctx, _ = rose
    assert await ctx.tools.call("open_app", {"name": "Firefox"}) == "Opened Firefox."
    await ctx.tools.call("volume", {"level": 30})
    assert ("volume", 30, None) in ctx.desktop.done


async def test_risky_shell_waits_for_allow(rose):
    ctx, _ = rose

    async def deny(action):
        return False

    ctx.guard.add_approver(deny)
    out = await ctx.tools.call("run_command", {"command": "sudo pacman -Syu"})
    assert out.startswith("Not done")
    out = await ctx.tools.call("run_command", {"command": "echo hello"})
    assert "hello" in out


async def test_webcam_off_until_the_owner_switches_it_on(rose):
    ctx, _ = rose
    out = await ctx.tools.call("look_through_camera", {"question": "what am I holding?"})
    assert "camera is off" in out
    ctx.settings.set("owner_only", "webcam", True, owner=OwnerPass("settings-window"))
    out = await ctx.tools.call("look_through_camera", {"question": "what am I holding?"})
    assert "camera is off" not in out  # (fails later only because there's no camera here)


async def test_screen_help(rose):
    ctx, _ = rose
    out = await ctx.tools.call("look_at_screen", {"question": "what's this error?"})
    assert out == "I see a terminal with an error."


async def test_teach_by_doing(rose):
    ctx, _ = rose
    await ctx.tools.call("start_teaching", {"name": "Study mode"})
    await ctx.tools.call("open_app", {"name": "Obsidian"})
    await ctx.tools.call("volume", {"level": 30})
    out = await ctx.tools.call("done_teaching", {})
    assert "2 steps" in out
    ctx.desktop.done.clear()
    out = await ctx.tools.call("run_routine", {"name": "study"})
    assert out == "Ran study mode."
    assert ctx.desktop.done == [("open", "Obsidian"), ("volume", 30, None)]


async def test_rewind(rose):
    ctx, mgr = rose
    rw = mgr.skills["rewind"]
    now = datetime.now().replace(hour=15, minute=0, second=0, microsecond=0).timestamp()
    rw.db.execute("INSERT INTO seen VALUES (?,?,?)", (now, "firefox", "YouTube - lofi"))
    rw.db.execute("INSERT INTO seen VALUES (?,?,?)", (now + 300, "code", "rose - VS Code"))
    if datetime.now().hour >= 15:
        out = await ctx.tools.call("what_was_i_doing", {"when": "3pm"})
        assert "YouTube" in out


async def test_conversation_runs_tools_then_answers():
    ctx = Context(settings=Settings.load())
    ctx.desktop = FakeDesktop()
    mgr = SkillManager(ctx)
    await mgr.load_builtin(only={"system"})
    brain = FakeBrain(turns=[[("tool", "open_app", {"name": "Spotify"})], ["Spotify is open."]])
    conv = Conversation(brain, ctx.tools, "sys")
    spoken = []

    async def on_sentence(s):
        spoken.append(s)

    reply = await conv.ask("open spotify", on_sentence)
    assert reply == "Spotify is open." and ("open", "Spotify") in ctx.desktop.done


async def test_no_brain_explains_itself():
    conv = Conversation(NoBrain("I don't have a Gemini key yet."), Context(settings=Settings.load()).tools, "s")
    from rosekit.brain.base import BrainError

    with pytest.raises(BrainError, match="Gemini key"):
        await conv.ask("hi")
    assert conv.history == []


async def test_user_skill_file_hot_reloads(private_dirs):
    ctx = Context(settings=Settings.load())
    user_dir = private_dirs / "config" / "skills"
    mgr = SkillManager(ctx, user_dir)
    (user_dir / "coffee.py").write_text(
        "from rosekit.core.skills import Skill\nfrom rose.core.tools import tool\n"
        "class Coffee(Skill):\n    name = 'coffee'\n"
        "    @tool('coffee_timer', 'Coffee timer.')\n    async def t(self):\n        return 'Timer set.'\n")
    await mgr.scan_user_dir()
    assert await ctx.tools.call("coffee_timer", {}) == "Timer set."
    (user_dir / "broken.py").write_text("this is not python")
    await mgr.scan_user_dir()
    assert "coffee_timer" in ctx.tools.names


def test_parse_when():
    now = datetime(2026, 12, 13, 18, 0)
    assert parse_when("9pm", now) == datetime(2026, 12, 13, 21, 0)
    assert parse_when("in 20 minutes", now) == datetime(2026, 12, 13, 18, 20)
    assert parse_when("tomorrow 8am", now) == datetime(2026, 12, 14, 8, 0)
    assert parse_when("5pm", now) == datetime(2026, 12, 14, 17, 0)
    assert parse_when("21:30", now) == datetime(2026, 12, 13, 21, 30)
    assert parse_when("whenever", now) is None


def test_dictation_punctuation():
    assert spoken_to_text("hi comma how are you question mark") == "hi, how are you?"
    assert spoken_to_text("line one new line line two") == "line one\nline two"


async def test_homelab_reports_unreachable_host(rose, monkeypatch):
    ctx, mgr = rose
    lab = mgr.skills["homelab"]

    async def fake_ssh(cmd, timeout=20):
        return 124, "anton didn't answer in 20 seconds."

    monkeypatch.setattr(lab, "ssh", fake_ssh)
    out = await ctx.tools.call("homelab_status", {})
    assert "didn't answer" in out

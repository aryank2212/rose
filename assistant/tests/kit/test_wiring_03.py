"""The 0.3 wiring between the shared core and the new skills."""

from __future__ import annotations

import asyncio

from rosekit.core.context import Context
from rosekit.core.guard import Action, Risk, classify
from rosekit.core.settings import SCHEMA, Settings
from rosekit.core.skills import Skill
from rosekit.core.tools import tool


def test_generated_code_always_asks():
    assert classify(Action("shell", "run numbers", {"code": "print(2+2)", "command": "python -c 'print(4)'"})) is Risk.ASK
    assert classify(Action("shell", "ls", {"command": "ls"})) is Risk.SAFE


def test_new_secret_names_allowed():
    from rosekit.core.settings import SECRET_NAMES

    assert "ABUSECH_AUTH_KEY" in SECRET_NAMES and "HOME_ASSISTANT_TOKEN" in SECRET_NAMES


def test_backup_guardian_never_runs_the_backup_command_by_default():
    assert SCHEMA["backup"]["include_immich"][1] is False


def test_owner_only_switches_are_off():
    s = Settings.load()
    assert s.get("owner_only", "phone_hud") is False
    assert s.get("owner_only", "intruder_photo") is False
    assert s.get("owner_only", "emergency_contact") == ""


async def test_failed_tool_emits_event():
    ctx = Context(settings=Settings.load())
    seen = []
    ctx.bus.on("tool.failed", lambda e: seen.append(e.get("name")))

    class Boom(Skill):
        name = "boom"

        @tool("boom_now", "fails")
        async def boom_now(self):
            raise RuntimeError("bang")

    from rosekit.core.skills import SkillManager

    sm = SkillManager(ctx)
    await sm.add(Boom(ctx))
    out = await ctx.tools.call("boom_now", {})
    await asyncio.sleep(0.05)
    assert "failed" in out and seen == ["boom_now"]


async def test_morning_brief_uses_hooks():
    from rosekit.skills.brief import Brief

    ctx = Context(settings=Settings.load())

    async def hook():
        return "Next launch: ISRO in 5 hours."

    ctx.extras["brief_hooks"] = {"launch_control": hook}
    brief = Brief(ctx)

    async def no_weather():
        return ""

    brief.weather = no_weather  # no network in tests
    text = await brief.build("morning")
    assert "ISRO in 5 hours" in text

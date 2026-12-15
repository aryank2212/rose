"""Team b: protocols (pure helpers, validation and a full run with fakes)."""

from __future__ import annotations

import asyncio
import json

from rosekit.core.context import Context
from rosekit.core.jobs import get_jobs
from rosekit.core.settings import Settings
from rosekit.core.tools import Tool
from rosekit.skills._b_toolsteps import (allowed_tool_names, build_catalog, extract_json, is_blocked,
                                      validate_step, validate_steps)
from rosekit.skills.protocols import (BUILTIN, Protocols, countdown_text, describe_protocols, fill_placeholders,
                                   normalize_name, outcome_line)


def catalog():
    return {
        "volume": {"action_kind": None, "properties": {"level": {}, "change": {}}, "required": []},
        "open_app": {"action_kind": None, "properties": {"name": {}}, "required": ["name"]},
        "protocol_run": {"action_kind": None, "properties": {"name": {}}, "required": ["name"]},
        "squad_run": {"action_kind": None, "properties": {"tasks": {}}, "required": ["tasks"]},
        "twin_send": {"action_kind": "auto_send", "properties": {}, "required": []},
        "send_message": {"action_kind": "send_message", "properties": {"to": {}, "text": {}},
                         "required": ["to", "text"]},
        "run_routine": {"action_kind": None, "properties": {"name": {}}, "required": ["name"]},
    }


def test_normalize_name():
    assert normalize_name("The House Party Protocol") == "house party"
    assert normalize_name("night protocol!") == "night"
    assert normalize_name("  Deep   work ") == "deep work"


def test_extract_json_variants():
    assert extract_json('```json\n[{"tool": "volume"}]\n```') == [{"tool": "volume"}]
    assert extract_json('Sure! [1, 2] done') == [1, 2]
    assert extract_json('{"tool": null}') == {"tool": None}
    for bad in ("", "no json here"):
        try:
            extract_json(bad)
        except ValueError:
            pass
        else:
            raise AssertionError("expected ValueError")


def test_blocked_tools():
    cat = catalog()
    assert is_blocked("protocol_run", cat)
    assert is_blocked("squad_run", cat)
    assert is_blocked("run_routine", cat)
    assert "automatically" in is_blocked("twin_send", cat)
    assert "no tool" in is_blocked("made_up", cat)
    assert is_blocked("volume", cat) == ""
    assert is_blocked("send_message", cat) == ""  # allowed, the guard asks
    assert allowed_tool_names(cat) == ["open_app", "send_message", "volume"]


def test_validate_step_filters_args_and_requires():
    cat = catalog()
    step, why = validate_step({"tool": "volume", "args": {"level": 30, "bogus": 1}, "say": " Quiet "}, cat)
    assert step == {"tool": "volume", "args": {"level": 30}, "say": "Quiet"} and why == ""
    step, why = validate_step({"tool": "open_app", "args": {}}, cat)
    assert step is None and "needs name" in why
    step, why = validate_step({"tool": "volume", "args": [1]}, cat)
    assert step is None
    step, why = validate_step("volume", cat)
    assert step is None


def test_validate_steps_refuses_any_bad_step():
    cat = catalog()
    steps, problems = validate_steps([{"tool": "volume", "args": {"level": 5}}, {"tool": "nope"}], cat)
    assert problems and "nope" in problems[0]
    steps, problems = validate_steps({"steps": [{"tool": "volume"}]}, cat)
    assert problems == [] and steps == [{"tool": "volume", "args": {}}]
    assert validate_steps([], cat)[1]
    assert validate_steps([{"tool": "volume"}] * 50, cat)[1]
    assert validate_steps([{"tool": "protocol_run", "args": {"name": "x"}}], cat)[1]


def test_placeholders_and_texts():
    args, ok = fill_placeholders({"name": "${focus_app}", "n": 3}, {"focus_app": "Obsidian"})
    assert args == {"name": "Obsidian", "n": 3} and ok
    args, ok = fill_placeholders({"name": "${focus_app}"}, {"focus_app": ""})
    assert not ok
    assert countdown_text("night", 3) == ["Initiating night protocol in 3, 2, 1."]
    assert countdown_text("night", 0) == ["Initiating night protocol."]
    assert outcome_line("night", [("volume", "Volume 15%.")]) == "Night protocol complete."
    assert "didn't go through: send message" in outcome_line(
        "night", [("volume", "ok"), ("send_message", "Not done: you didn't allow it.")])
    assert describe_protocols({}) == "You have no protocols yet."
    assert "focus (3 steps)" in describe_protocols(BUILTIN)


def _ctx_with_tools(calls):
    ctx = Context(settings=Settings.load())
    said = []

    async def speak(text):
        said.append(text)

    ctx.set_voice(speak)

    async def volume(level=None, change=None):
        calls.append(("volume", level))
        return f"Volume {level}%."

    async def open_app(name):
        calls.append(("open_app", name))
        return f"Opened {name}."

    async def start_focus(minutes=50):
        calls.append(("start_focus", minutes))
        return "Focus on."

    async def risky(to, text):
        calls.append(("send", to))
        return "sent"

    ctx.tools.add(Tool("volume", "Set volume", volume,
                       {"type": "object", "properties": {"level": {}, "change": {}}, "required": []}))
    ctx.tools.add(Tool("open_app", "Open an app", open_app,
                       {"type": "object", "properties": {"name": {}}, "required": ["name"]}))
    ctx.tools.add(Tool("start_focus", "Focus", start_focus,
                       {"type": "object", "properties": {"minutes": {}}, "required": []}))
    ctx.tools.add(Tool("send_message", "Send", risky,
                       {"type": "object", "properties": {"to": {}, "text": {}}, "required": ["to", "text"]},
                       action_kind="send_message"))
    return ctx, said


async def _wait(task):
    await asyncio.wait_for(task, 5)


async def test_run_builtin_focus_skips_empty_app(monkeypatch):
    calls = []
    ctx, said = _ctx_with_tools(calls)
    ctx.settings.set("protocols", "countdown", 0)
    ctx.settings.set("protocols", "step_pause", 0.0)
    p = Protocols(ctx)
    for t in __import__("rosekit.core.tools", fromlist=["collect"]).collect(p, "protocols"):
        ctx.tools.add(t)
    reply = await ctx.tools.call("protocol_run", {"name": "Focus protocol"})
    assert "focus" in reply
    await _wait(p.running)
    assert ("volume", 30) in calls and ("start_focus", 50) in calls
    assert not any(c[0] == "open_app" for c in calls)  # focus_app is empty
    assert said[0] == "Initiating focus protocol."
    assert said[-1] == "Focus protocol complete."
    job = get_jobs(ctx).recent(1)[0]
    assert job.status == "done" and job.progress == 1.0


async def test_run_goes_through_guard_and_reports_denial():
    calls = []
    ctx, said = _ctx_with_tools(calls)
    ctx.settings.set("protocols", "countdown", 0)
    ctx.settings.set("protocols", "step_pause", 0.0)

    async def deny(action):
        return False

    ctx.guard.add_approver(deny)
    p = Protocols(ctx)
    p.file.save({"party": [{"tool": "volume", "args": {"level": 70}},
                           {"tool": "send_message", "args": {"to": "x", "text": "come over"}},
                           {"tool": "protocol_run", "args": {"name": "party"}}]})
    await p.protocol_run("party")
    await _wait(p.running)
    assert ("volume", 70) in calls
    assert not any(c[0] == "send" for c in calls)
    assert "didn't go through" in said[-1]
    assert get_jobs(ctx).recent(1)[0].status == "failed"


async def test_abort_cancels_running_protocol():
    calls = []
    ctx, said = _ctx_with_tools(calls)
    ctx.settings.set("protocols", "countdown", 3)
    p = Protocols(ctx)
    await p.protocol_run("night")
    assert "still running" in await p.protocol_run("night")
    task = p.running
    await asyncio.sleep(0)
    assert "aborted" in await p.protocol_abort()
    try:
        await task
    except asyncio.CancelledError:
        pass
    assert task.cancelled()
    assert calls == []
    assert get_jobs(ctx).recent(1)[0].status == "cancelled"
    assert await p.protocol_abort() == "No protocol is running."


async def test_save_validates_brain_reply(tmp_path):
    from conftest import FakeBrain

    calls = []
    ctx, _ = _ctx_with_tools(calls)
    p = Protocols(ctx)
    assert "brain" in await p.protocol_save("party", "volume 70")
    ctx.brain = FakeBrain(reply='[{"tool": "volume", "args": {"level": 70}, "say": "Loud."}, '
                                '{"tool": "open_app", "args": {"name": "Spotify"}}]')
    out = await p.protocol_save("House Party protocol", "volume 70 and open spotify")
    assert out.startswith("Saved the house party protocol with 2 steps")
    saved = json.loads((p.file.path).read_text())
    assert saved["house party"][0] == {"tool": "volume", "args": {"level": 70}, "say": "Loud."}
    assert "volume" in ctx.brain.prompts[0] or "house party" in ctx.brain.prompts[0]
    ctx.brain = FakeBrain(reply='[{"tool": "hack_the_planet", "args": {}}]')
    assert "didn't save" in await p.protocol_save("evil", "x")
    ctx.brain = FakeBrain(reply='[{"tool": "protocol_run", "args": {"name": "house party"}}]')
    assert "didn't save" in await p.protocol_save("loop", "x")
    ctx.brain = FakeBrain(reply="I can't")
    assert "couldn't" in await p.protocol_save("vague", "x")
    assert "evil" not in p._load()


async def test_list_delete_and_undo():
    ctx = Context(settings=Settings.load())
    p = Protocols(ctx)
    assert "focus" in await p.protocol_list() and "night" in await p.protocol_list()
    assert await p.protocol_delete("night protocol") == "Deleted the night protocol."
    assert "night" not in p._load()
    assert "There's no" in await p.protocol_delete("night")
    await ctx.undo.undo()
    assert "night" in p._load()


def test_build_catalog_from_toolbox():
    ctx, _ = _ctx_with_tools([])
    cat = build_catalog(ctx.tools)
    assert cat["send_message"]["action_kind"] == "send_message"
    assert cat["open_app"]["required"] == ["name"]

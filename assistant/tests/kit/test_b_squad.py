"""Team b: agent squad (splitting, planning, concurrency, cancel) with fakes."""

from __future__ import annotations

import asyncio

from rosekit.core.context import Context
from rosekit.core.jobs import get_jobs
from rosekit.core.settings import Settings
from rosekit.core.tools import Tool
from rosekit.skills import squad as sq
from rosekit.skills.squad import SquadJob, SquadSkill, match_tool_by_name, parse_plan, parse_task_list, split_tasks


def test_split_tasks():
    assert split_tasks("research X, summarize my notes on Y and check anton's disk") == [
        "research X", "summarize my notes on Y", "check anton's disk"]
    assert split_tasks("do A; then do B. ") == ["do A", "do B"]
    assert split_tasks("") == []
    assert len(split_tasks(", ".join(f"task {i}" for i in range(20)))) == sq.MAX_TASKS


def test_parse_task_list():
    assert parse_task_list('["a", "b"]') == ["a", "b"]
    assert parse_task_list('{"tasks": ["a"]}') == ["a"]
    for bad in ("nothing", "[]", '{"x": 1}'):
        try:
            parse_task_list(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(bad)


CAT = {
    "homelab_status": {"action_kind": None, "properties": {}, "required": []},
    "volume": {"action_kind": None, "properties": {"level": {}}, "required": []},
    "send_message": {"action_kind": "send_message", "properties": {"to": {}, "text": {}}, "required": ["to", "text"]},
    "squad_run": {"action_kind": None, "properties": {"tasks": {}}, "required": ["tasks"]},
    "twin_send": {"action_kind": "auto_send", "properties": {}, "required": []},
}


def test_parse_plan_validates():
    assert parse_plan('{"tool": "homelab_status", "args": {}}', CAT) == {"tool": "homelab_status", "args": {}}
    assert parse_plan('{"tool": null}', CAT) is None
    assert parse_plan('{"tool": "made_up"}', CAT) is None
    assert parse_plan('{"tool": "squad_run", "args": {"tasks": "x"}}', CAT) is None
    assert parse_plan('{"tool": "twin_send"}', CAT) is None
    assert parse_plan('{"tool": "send_message", "args": {"to": "x"}}', CAT) is None
    assert parse_plan("garbage", CAT) is None


def test_match_tool_by_name():
    assert match_tool_by_name("give me the homelab status please", CAT) == "homelab_status"
    assert match_tool_by_name("send message to bob", CAT) is None  # needs args
    assert match_tool_by_name("research quantum dots", CAT) is None


def test_final_lines_and_panel():
    jobs = [SquadJob("research X", result="X is a letter. More text.", status="done", via="brain"),
            SquadJob("check disk", result="it took too long.", status="failed")]
    lines = sq.final_lines(jobs).splitlines()
    assert lines[0] == "research X: X is a letter."
    assert lines[1].startswith("check disk: didn't work")
    assert "(via brain) [done]" in sq.panel(jobs)


class PlanBrain:
    """Splits on request, picks a tool for 'anton', answers the rest."""

    def __init__(self, delay=0.0):
        self.delay = delay
        self.running = 0
        self.peak = 0
        self.systems = []

    async def complete(self, prompt, system=""):
        self.systems.append(system)
        if system == sq.SPLIT_SYSTEM:
            return '["research X", "summarize Y", "check anton disk", "send a text to Sam"]'
        if system.startswith("Decide whether"):
            if "anton" in prompt:
                return '{"tool": "homelab_status", "args": {}}'
            if "Sam" in prompt:
                return '{"tool": "send_message", "args": {"to": "Sam", "text": "hi"}}'
            return '{"tool": null}'
        self.running += 1
        self.peak = max(self.peak, self.running)
        await asyncio.sleep(self.delay)
        self.running -= 1
        return f"Answer for {prompt}. Extra."


def _ctx(brain):
    ctx = Context(settings=Settings.load())
    ctx.brain = brain
    said, shown, sent = [], [], []

    async def speak(text):
        said.append(text)

    ctx.set_voice(speak)
    ctx.set_screen(lambda k, t: shown.append((k, t)))

    async def homelab_status():
        return "anton is fine, disk 40 percent."

    async def send_message(to, text):
        sent.append(to)
        return "sent"

    async def deny(action):
        return False

    ctx.guard.add_approver(deny)
    ctx.tools.add(Tool("homelab_status", "anton status", homelab_status))
    ctx.tools.add(Tool("send_message", "send", send_message,
                       {"type": "object", "properties": {"to": {}, "text": {}}, "required": ["to", "text"]},
                       action_kind="send_message"))
    return ctx, said, shown, sent


async def test_squad_run_end_to_end():
    brain = PlanBrain(delay=0.02)
    ctx, said, shown, sent = _ctx(brain)
    ctx.settings.set("squad", "max_jobs", 2)
    s = SquadSkill(ctx)
    out = await s.squad_run("research X, summarize Y, check anton disk and text Sam")
    assert out.startswith("Squad of 4 jobs started")
    assert "already" in await s.squad_run("more")
    await asyncio.wait_for(s.squad.runner, 5)
    by = {j.task: j for j in s.squad.jobs}
    assert by["check anton disk"].via == "homelab_status" and by["check anton disk"].status == "done"
    assert by["research X"].via == "brain" and by["research X"].result.startswith("Answer for research X")
    assert by["send a text to Sam"].status == "failed" and sent == []  # guard denied it
    assert brain.peak <= 2
    assert said[-1].startswith("Squad done: 3 of 4 finished.")
    assert "check anton disk: anton is fine, disk 40 percent." in said[-1]
    assert any(k == "squad" and "(via homelab_status)" in t for k, t in shown)
    board = get_jobs(ctx)
    assert all(board.jobs[j.job_id].status in ("done", "failed") for j in s.squad.jobs)
    assert "finished all 4" in await s.squad_status()


async def test_squad_without_brain_uses_splitter_and_tool_names():
    ctx, said, shown, sent = _ctx(None)
    s = SquadSkill(ctx)
    await s.squad_run("homelab status and research Y")
    await asyncio.wait_for(s.squad.runner, 5)
    by = {j.task: j for j in s.squad.jobs}
    assert by["homelab status"].status == "done"
    assert by["research Y"].status == "failed" and "brain" in by["research Y"].result


async def test_squad_status_and_cancel():
    brain = PlanBrain(delay=10)
    ctx, said, shown, sent = _ctx(brain)
    s = SquadSkill(ctx)
    assert await s.squad_status() == "No squad is running."
    assert await s.squad_cancel() == "No squad jobs are running."
    await s.squad_run("x")
    await asyncio.sleep(0.05)
    status = await s.squad_status()
    assert "done" in status and "Still going" in status
    out = await s.squad_cancel()
    assert out.startswith("Cancelled")
    await asyncio.sleep(0.05)
    assert s.squad.runner.done()
    assert all(get_jobs(ctx).jobs[j.job_id].status in ("cancelled", "done", "failed") for j in s.squad.jobs)
    assert not any(t.startswith("Squad done") for t in said)


async def test_job_timeout(monkeypatch):
    brain = PlanBrain(delay=10)
    ctx, said, shown, sent = _ctx(brain)
    monkeypatch.setattr(sq, "MIN_TIMEOUT", 0.05)
    ctx.settings.set("squad", "job_timeout", 0)
    s = SquadSkill(ctx)
    await s.squad_run("x")
    await asyncio.wait_for(s.squad.runner, 5)
    job = s.squad.jobs[0]
    assert job.status == "failed" and "too long" in job.result
    assert get_jobs(ctx).jobs[job.job_id].status == "failed"

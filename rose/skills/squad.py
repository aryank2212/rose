"""Agent squad: several small jobs at once, each with its own progress bar.

"Research X, summarize my notes on Y and check anton's disk" becomes three
jobs. A job that clearly matches one existing tool calls it through the
normal toolbox (so the guard still asks for anything risky); anything else
is a one-shot question to the brain. When all are done Rose reads one line
per job and shows the full answers in a panel."""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from typing import Any

from ..core.jobs import get_jobs
from ..core.skills import Skill
from ..core.tools import tool
from ._b_toolsteps import build_catalog, extract_json, first_sentence, tool_menu, validate_step

MAX_TASKS = 8
MIN_TIMEOUT = 5.0


# -- pure helpers --------------------------------------------------------------------------
def split_tasks(text: str) -> list[str]:
    """Simple splitter for when there is no brain: commas, semicolons, 'and', 'then'."""
    text = re.sub(r"\s+", " ", str(text or "")).strip().rstrip(".")
    if not text:
        return []
    parts = re.split(r"\s*(?:[;,]|\band then\b|\bthen\b|\balso\b|\band\b)\s*", text, flags=re.IGNORECASE)
    out = []
    for p in parts:
        p = p.strip(" .")
        if len(p) >= 3 and p.lower() not in ("and", "then", "also"):
            out.append(p)
    return out[:MAX_TASKS]


def parse_task_list(reply: str) -> list[str]:
    """A brain reply that should be a JSON list of task strings."""
    value = extract_json(reply)
    if isinstance(value, dict):
        value = value.get("tasks", [])
    if not isinstance(value, list):
        raise ValueError("not a list")
    out = [re.sub(r"\s+", " ", str(v)).strip() for v in value if isinstance(v, (str, int, float))]
    out = [t for t in out if t]
    if not out:
        raise ValueError("empty list")
    return out[:MAX_TASKS]


def parse_plan(reply: str, catalog: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
    """The brain's tool pick: {"tool": name, "args": {...}} or {"tool": null}.
    Returns a checked step, or None to answer with the brain instead."""
    try:
        value = extract_json(reply)
    except ValueError:
        return None
    if not isinstance(value, dict) or not value.get("tool"):
        return None
    step, _why = validate_step({"tool": value.get("tool"), "args": value.get("args") or {}}, catalog)
    return step


def match_tool_by_name(task: str, catalog: dict[str, dict[str, Any]]) -> str | None:
    """No brain: a task that names a no-argument tool ('homelab status') runs it."""
    words = " " + re.sub(r"[^a-z0-9 ]", " ", task.lower()) + " "
    words = re.sub(r"\s+", " ", words)
    best = None
    for name, meta in catalog.items():
        if meta.get("required"):
            continue
        spoken = " " + name.replace("_", " ") + " "
        if spoken in words and (best is None or len(name) > len(best)):
            best = name
    return best


@dataclass
class SquadJob:
    task: str
    job_id: int = 0
    result: str = ""
    status: str = "running"
    via: str = ""  # tool name, or "brain"


@dataclass
class Squad:
    jobs: list[SquadJob] = field(default_factory=list)
    runner: Any = None


def final_lines(jobs: list[SquadJob]) -> str:
    lines = []
    for j in jobs:
        if j.status == "done":
            lines.append(f"{first_sentence(j.task, 50)}: {first_sentence(j.result)}")
        elif j.status == "cancelled":
            lines.append(f"{first_sentence(j.task, 50)}: cancelled.")
        else:
            lines.append(f"{first_sentence(j.task, 50)}: didn't work, {first_sentence(j.result, 90)}")
    return "\n".join(lines)


def panel(jobs: list[SquadJob]) -> str:
    blocks = []
    for i, j in enumerate(jobs, 1):
        via = f" (via {j.via})" if j.via else ""
        blocks.append(f"{i}. {j.task}{via} [{j.status}]\n{j.result.strip()}")
    return "\n\n".join(blocks)


def status_line(jobs: list[SquadJob], board_jobs: dict[int, Any]) -> str:
    if not jobs:
        return "No squad is running."
    done = sum(1 for j in jobs if j.status != "running")
    if done == len(jobs):
        return f"The squad finished all {len(jobs)} jobs."
    running = []
    for j in jobs:
        if j.status == "running":
            bj = board_jobs.get(j.job_id)
            pct = int(round((bj.progress if bj else 0) * 100))
            running.append(f"{first_sentence(j.task, 40)} at {pct} percent")
    return f"{done} of {len(jobs)} done. Still going: " + "; ".join(running[:4]) + "."


SPLIT_SYSTEM = (
    "Split the owner's spoken request into separate, independent tasks. Reply with only a JSON list of "
    "short task strings in English, at most 8. Keep each task's own wording."
)
PLAN_SYSTEM = (
    "Decide whether one task maps clearly to exactly one of these tools:\n{menu}\n\n"
    'Reply with only JSON: {{"tool": "name", "args": {{...}}}} when one tool does the whole task, '
    'otherwise {{"tool": null}}.'
)
ANSWER_SYSTEM = (
    "You are one member of a voice assistant's squad doing a single task for the owner. Answer the task "
    "directly in plain English, in at most five sentences, no markdown. If you can't do it without live "
    "data you don't have, say so briefly."
)


class SquadSkill(Skill):
    name = "squad"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.squad = Squad()

    async def stop(self) -> None:
        await self._cancel_all()

    def _cfg(self, key: str) -> int:
        try:
            return int(self.ctx.settings.get("squad", key))
        except Exception:  # noqa: BLE001
            return {"max_jobs": 4, "job_timeout": 120}[key]

    def _busy(self) -> bool:
        return bool(self.squad.runner and not self.squad.runner.done())

    async def _split(self, tasks: str) -> list[str]:
        brain = self.ctx.brain
        if brain is not None:
            try:
                return parse_task_list(await brain.complete(f"Request: {tasks}", system=SPLIT_SYSTEM))
            except Exception:  # noqa: BLE001 - fall back to the simple splitter
                pass
        return split_tasks(tasks)

    @tool("squad_run", "Run several tasks at once as a squad of jobs, each with a progress bar, e.g. "
          "'research X, summarize my notes on Y and check anton's disk'.",
          {"tasks": {"type": "string", "description": "The spoken list of tasks"}}, ["tasks"])
    async def squad_run(self, tasks: str) -> str:
        if self._busy():
            return "A squad is already working. Ask for squad status, or cancel it first."
        parts = await self._split(tasks)
        if not parts:
            return "I didn't catch any tasks in that."
        board = get_jobs(self.ctx)
        jobs = []
        for t in parts:
            sj = SquadJob(task=t)
            sj.job_id = board.add(f"Squad: {first_sentence(t, 40)}").id
            jobs.append(sj)
        self.squad = Squad(jobs=jobs)
        self.squad.runner = self.ctx.task(self._run_all(self.squad))
        n = len(jobs)
        return f"Squad of {n} job{'s' if n != 1 else ''} started. I'll tell you when they're done."

    async def _run_all(self, squad: Squad) -> None:
        board = get_jobs(self.ctx)
        limit = asyncio.Semaphore(max(1, min(self._cfg("max_jobs"), MAX_TASKS)))
        catalog = build_catalog(self.ctx.tools)

        async def one(sj: SquadJob) -> None:
            async with limit:
                if sj.status != "running":
                    return
                board.progress(sj.job_id, 0.1, "planning")
                try:
                    sj.result = await asyncio.wait_for(self._do(sj, catalog), max(MIN_TIMEOUT, self._cfg("job_timeout")))
                    failed = sj.result.startswith("Not done") or sj.result.startswith(f"{sj.via} failed:")
                    sj.status = "failed" if failed else "done"
                except asyncio.TimeoutError:
                    sj.status, sj.result = "failed", "it took too long."
                except asyncio.CancelledError:
                    sj.status, sj.result = "cancelled", "cancelled"
                    board.finish(sj.job_id, "cancelled", "cancelled")
                    raise
                except Exception as exc:  # noqa: BLE001
                    sj.status, sj.result = "failed", f"{exc}"[:200]
                board.finish(sj.job_id, sj.status, first_sentence(sj.result, 60))

        tasks = [asyncio.ensure_future(one(sj)) for sj in squad.jobs]
        for sj, t in zip(squad.jobs, tasks):
            board.jobs[sj.job_id].task = t
        try:
            await asyncio.gather(*tasks, return_exceptions=True)
        except asyncio.CancelledError:
            for t in tasks:
                t.cancel()
            raise
        self.ctx.show("squad", panel(squad.jobs))
        ok = sum(1 for j in squad.jobs if j.status == "done")
        head = f"Squad done: {ok} of {len(squad.jobs)} finished."
        self.ctx.activity.record("squad", head)
        await self.ctx.say(head + "\n" + final_lines(squad.jobs))

    async def _do(self, sj: SquadJob, catalog: dict[str, dict[str, Any]]) -> str:
        board = get_jobs(self.ctx)
        brain = self.ctx.brain
        step = None
        if brain is not None:
            try:
                reply = await brain.complete(f"Task: {sj.task}", system=PLAN_SYSTEM.format(menu=tool_menu(catalog)))
                step = parse_plan(reply, catalog)
            except Exception:  # noqa: BLE001 - answer with the brain instead
                step = None
        else:
            name = match_tool_by_name(sj.task, catalog)
            if name:
                step, _ = validate_step({"tool": name, "args": {}}, catalog)
        if step is not None:
            sj.via = step["tool"]
            board.progress(sj.job_id, 0.5, step["tool"].replace("_", " "))
            return await self.ctx.tools.call(step["tool"], step["args"])
        if brain is None:
            sj.via = ""
            raise RuntimeError("I need the brain for that one")
        sj.via = "brain"
        board.progress(sj.job_id, 0.5, "thinking")
        answer = await brain.complete(sj.task, system=ANSWER_SYSTEM)
        return answer.strip() or "No answer came back."

    @tool("squad_status", "How the squad's jobs are going.")
    async def squad_status(self) -> str:
        return status_line(self.squad.jobs, get_jobs(self.ctx).jobs)

    async def _cancel_all(self) -> int:
        board = get_jobs(self.ctx)
        n = 0
        for sj in self.squad.jobs:
            if sj.status == "running":
                bj = board.jobs.get(sj.job_id)
                if bj is not None and bj.task is not None and not bj.task.done():
                    bj.task.cancel()
                sj.status, sj.result = "cancelled", "cancelled"
                board.finish(sj.job_id, "cancelled", "cancelled")
                n += 1
        if self._busy():
            self.squad.runner.cancel()
        return n

    @tool("squad_cancel", "Cancel the squad's jobs that are still running.")
    async def squad_cancel(self) -> str:
        if not self.squad.jobs or not any(j.status == "running" for j in self.squad.jobs):
            return "No squad jobs are running."
        n = await self._cancel_all()
        return f"Cancelled {n} squad job{'s' if n != 1 else ''}."

"""Hands coding to an agent: "Rose, have Claude fix the failing test".
Rose starts your coding agent (Claude Code by default) in the project folder,
with your Allow, and tells you when it's done. The agent's own permission
prompts still apply; Rose never passes flags that skip them."""

from __future__ import annotations

import asyncio
import shutil
import time
from pathlib import Path

from ..core.skills import Skill
from ..core.tools import tool
from .project import project_root

UNSAFE_FLAGS = ("--dangerously-skip-permissions", "--yolo", "--full-auto")


class Coding(Skill):
    name = "coding"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.jobs: dict[int, dict] = {}

    def _argv(self, task: str) -> list[str]:
        cmd = str(self.ctx.settings.get("agent", "command"))
        args = [str(a) for a in self.ctx.settings.get("agent", "args") if str(a) not in UNSAFE_FLAGS]
        exe = shutil.which(cmd)
        if exe is None:
            raise FileNotFoundError(f"I can't find the coding agent {cmd}. Set it in Rose's settings.")
        return [exe, *args, task]

    @tool(
        "hand_to_agent",
        "Give a coding task to the owner's coding agent in the current project folder. Runs in the background.",
        {"task": {"type": "string"}, "folder": {"type": "string"}},
        ["task"],
        action_kind="agent",
        summarize=lambda a: f"Coding agent: {a.get('task')}",
    )
    async def hand_to_agent(self, task: str, folder: str = "") -> str:
        project = self.ctx.extras.get("project", "")
        root = project_root(folder or project or ".")
        if self.ctx.desktop is not None and not folder:
            cwd = await self.ctx.desktop.cwd_of_active_terminal()
            root = project_root(cwd) if cwd else root
        if root is None:
            return "Which project should the agent work in? Open a terminal there or name the folder."
        argv = self._argv(task)
        log_file = Path(root) / ".rose-agent.log"
        proc = await asyncio.create_subprocess_exec(*argv, cwd=root, stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.STDOUT, stdin=asyncio.subprocess.DEVNULL)
        self.jobs[proc.pid] = {"task": task, "root": str(root), "start": time.time(), "proc": proc}
        asyncio.get_running_loop().create_task(self._watch(proc, task, Path(root), log_file))
        return f"The agent is working on it in {Path(root).name}. I'll tell you when it's done."

    async def _watch(self, proc: asyncio.subprocess.Process, task: str, root: Path, log_file: Path) -> None:
        out, _ = await proc.communicate()
        text = out.decode(errors="replace")
        try:
            log_file.write_text(text, encoding="utf-8")
        except OSError:
            pass
        self.jobs.pop(proc.pid, None)
        last = text.strip().splitlines()[-1][:200] if text.strip() else ""
        ok = "finished" if proc.returncode == 0 else f"stopped with an error (code {proc.returncode})"
        self.ctx.activity.record("agent", f"Agent {ok}: {task}", folder=str(root))
        await self.ctx.bus.emit("notice", kind="agent", priority="high",
                                text=f"The coding agent {ok} in {root.name}. {last}")

    @tool("agent_jobs", "What the coding agent is working on right now.")
    async def agent_jobs(self) -> str:
        if not self.jobs:
            return "The agent isn't working on anything."
        return "; ".join(f"{j['task']} in {Path(j['root']).name}, {int((time.time()-j['start'])//60)} min so far"
                         for j in self.jobs.values())

    @tool("stop_agent", "Stop the coding agent's current job.")
    async def stop_agent(self) -> str:
        if not self.jobs:
            return "Nothing to stop."
        for j in list(self.jobs.values()):
            j["proc"].terminate()
        return "Stopped the agent."

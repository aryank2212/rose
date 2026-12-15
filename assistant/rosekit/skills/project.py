"""Knows your project: when you ask about "this project", Rose looks at the
folder of the terminal you're in (or the last project you named), reads its
git state and README, and can run its tests."""

from __future__ import annotations

import asyncio
import os
import signal
import subprocess
import sys
from pathlib import Path

from ..core.guard import Action
from ..core.skills import Skill
from ..core.tools import tool

MARKERS = (".git", "pyproject.toml", "package.json", "Cargo.toml", "go.mod", "pom.xml", "build.gradle",
           "CMakeLists.txt", "Makefile")


def project_root(start: str | Path) -> Path | None:
    p = Path(start).expanduser().resolve()
    for d in (p, *p.parents):
        if any((d / m).exists() for m in MARKERS):
            return d
        if d == Path.home():
            break
    return None


def test_command(root: Path) -> list[str] | None:
    if (root / "pyproject.toml").exists() or (root / "pytest.ini").exists() or (root / "tests").is_dir():
        return ["python", "-m", "pytest", "-q", "-x"]
    if (root / "package.json").exists():
        return ["npm", "test", "--silent"]
    if (root / "Cargo.toml").exists():
        return ["cargo", "test", "-q"]
    if (root / "go.mod").exists():
        return ["go", "test", "./..."]
    if (root / "Makefile").exists():
        return ["make", "test"]
    return None


def _group_kwargs() -> dict:
    """Start the tests in their own process group, so a timeout can stop everything they started."""
    if sys.platform.startswith("win"):
        return {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)}
    return {"start_new_session": True}


async def _kill_tree(proc) -> None:  # noqa: ANN001
    """Kill the test run and every process it started (pytest workers, npm scripts, make children)."""
    try:
        if sys.platform.startswith("win"):
            killer = await asyncio.create_subprocess_exec(
                "taskkill", "/T", "/F", "/PID", str(proc.pid),
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
            await asyncio.wait_for(killer.wait(), 15)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, asyncio.TimeoutError):
        pass
    try:
        proc.kill()
    except (OSError, ProcessLookupError):
        pass
    try:
        await asyncio.wait_for(proc.wait(), 10)
    except (OSError, asyncio.TimeoutError):
        pass


def _git(root: Path, *args: str) -> str:
    try:
        out = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, timeout=5)
        return out.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def summary(root: Path) -> str:
    parts = [f"Project {root.name} at {root}."]
    branch = _git(root, "rev-parse", "--abbrev-ref", "HEAD")
    if branch:
        changed = [l for l in _git(root, "status", "--porcelain").splitlines() if l.strip()]
        last = _git(root, "log", "-1", "--pretty=%s (%cr)")
        parts.append(f"Branch {branch}, {len(changed)} changed files. Last commit: {last}.")
    for name in ("README.md", "README.rst", "README.txt", "README"):
        f = root / name
        if f.exists():
            parts.append("README starts: " + f.read_text(encoding="utf-8", errors="replace")[:600])
            break
    return " ".join(parts)


class Project(Skill):
    name = "project"

    async def current(self, folder: str = "") -> Path | None:
        if folder:
            return project_root(folder)
        if self.ctx.desktop is not None:
            cwd = await self.ctx.desktop.cwd_of_active_terminal()
            if cwd and (root := project_root(cwd)):
                self.ctx.extras["project"] = str(root)
                return root
        last = self.ctx.extras.get("project")
        return Path(last) if last else project_root(os.getcwd())

    @tool("about_project", "Describe the project the owner is working on (the folder of the active terminal).",
          {"folder": {"type": "string"}})
    async def about_project(self, folder: str = "") -> str:
        root = await self.current(folder)
        if root is None:
            return "I couldn't tell which project you mean. Open a terminal in it or name the folder."
        self.ctx.extras["project"] = str(root)
        return await asyncio.to_thread(summary, root)

    @tool("run_tests", "Run the current project's tests and report the result.", {"folder": {"type": "string"}})
    async def run_tests(self, folder: str = "") -> str:
        root = await self.current(folder)
        if root is None:
            return "I couldn't tell which project you mean."
        cmd = test_command(root)
        if cmd is None:
            return f"I don't know how to run tests for {root.name}."
        command = " ".join(cmd)

        async def go() -> tuple[int | None, bytes]:
            proc = await asyncio.create_subprocess_exec(*cmd, cwd=root, stdout=asyncio.subprocess.PIPE,
                                                        stderr=asyncio.subprocess.STDOUT, **_group_kwargs())
            try:
                out, _ = await asyncio.wait_for(proc.communicate(), 600)
            except asyncio.TimeoutError:
                await _kill_tree(proc)
                return None, b""
            return proc.returncode, out

        # Test runners execute the project's own code (conftest.py, package scripts, Makefile), so this
        # always waits for the owner's Allow. The first line is what the voice reads.
        ran, result = await self.ctx.guard.run(
            Action("shell", f"Run the tests in {root.name} ({command})",
                   {"command": command, "folder": str(root), "code": True}), go)
        if not ran:
            return f"Okay, I didn't run the tests in {root.name}."
        returncode, out = result
        if returncode is None:
            return "The tests ran for ten minutes, so I stopped them."
        text = out.decode(errors="replace").strip()
        tail = text[-1200:]
        verdict = "passed" if returncode == 0 else f"failed (exit code {returncode})"
        # Code pair ("why is this failing?") reads this.
        self.ctx.extras["last_test_output"] = f"Exit code {returncode}. Output: {text[-6000:] or '(none)'}"
        self.ctx.activity.record("tests", f"Tests in {root.name} {verdict}")
        return f"Tests in {root.name} {verdict}. Last lines: {tail}"

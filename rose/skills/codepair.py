"""Code pair by voice: "why is this failing?" Rose looks at your screen,
the git diff in your terminal's folder and the last test output, explains
the problem, and shows a fix as a patch. The patch is applied only when you
press Allow, and "undo" takes it back out.
"""

from __future__ import annotations

import asyncio
import re
import shutil
import tempfile
from pathlib import Path

from ..core.guard import Action
from ..core.skills import Skill
from ..core.tools import tool
from ..desktop.base import run

_HUNK = re.compile(r"^@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@")


def extract_patch(text: str) -> str:
    m = re.search(r"```(?:diff|patch)?\n(.*?)```", text, re.S)
    body = m.group(1) if m else text
    return body if ("--- " in body and "+++ " in body and "@@" in body) else ""


def _patch_path(raw: str) -> str:
    path = raw[4:].split("\t", 1)[0].strip()
    return path[2:] if path[:2] in ("a/", "b/") else path


def patch_stats(patch: str) -> tuple[list[str], int, int]:
    """(files the patch touches, lines added, lines removed), read from its headers and hunks (pure)."""
    files: list[str] = []
    added = removed = 0
    lines = patch.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("--- ") and i + 1 < len(lines) and lines[i + 1].startswith("+++ "):
            old, new = _patch_path(line), _patch_path(lines[i + 1])
            path = old if new == "/dev/null" else new
            if path and path not in files:
                files.append(path)
            i += 2
            continue
        m = _HUNK.match(line)
        if m:
            left = int(m.group(1)) if m.group(1) is not None else 1
            right = int(m.group(2)) if m.group(2) is not None else 1
            i += 1
            while i < len(lines) and (left > 0 or right > 0):
                h = lines[i]
                if h.startswith("+"):
                    added, right = added + 1, right - 1
                elif h.startswith("-"):
                    removed, left = removed + 1, left - 1
                elif not h.startswith("\\"):
                    left, right = left - 1, right - 1
                i += 1
            continue
        i += 1
    return files, added, removed


def fix_summary(repo: str, patch: str, show: int = 6000) -> str:
    """The approval text: a short first line (the voice reads only that), then the files and the patch."""
    files, added, removed = patch_stats(patch)
    name = Path(repo).name or repo
    n = len(files)
    first = (f"Apply a code fix to {name}: {n} file{'s' if n != 1 else ''}, "
             f"{added} line{'s' if added != 1 else ''} added, {removed} removed")
    body = patch if len(patch) <= show else patch[:show] + f"\n... ({len(patch) - show} more characters)"
    return f"{first}\nRepo: {repo}\nFiles: {', '.join(files) or '(none found)'}\n\n{body}"


async def git_apply(repo: str, patch: str, reverse: bool = False) -> tuple[int, str]:
    """git apply (or apply -R) a patch from a private temp folder that is removed afterwards."""
    folder = tempfile.mkdtemp(prefix="rose_codepair_")
    try:
        pf = Path(folder) / "fix.patch"
        pf.write_text(patch, encoding="utf-8")
        argv = ["git", "-C", repo, "apply", "--whitespace=nowarn", *(["-R"] if reverse else []), str(pf)]
        code, _, err = await run(*argv, timeout=20)
        return code, err
    finally:
        shutil.rmtree(folder, ignore_errors=True)


class CodePair(Skill):
    name = "codepair"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.patch = ""
        self.repo = ""

    async def _folder(self) -> str:
        d = self.ctx.desktop
        try:
            folder = await d.cwd_of_active_terminal() if d else ""
        except Exception:  # noqa: BLE001
            folder = ""
        return folder or str(Path.cwd())

    async def _git(self, folder: str, *args: str) -> str:
        if not shutil.which("git"):
            return ""
        code, out, _ = await run("git", "-C", folder, *args, timeout=15)
        return out if code == 0 else ""

    @tool("code_help", "Look at the screen, git diff and tests in the active terminal's folder and explain the bug, "
                       "with a fix shown as a patch.", {"question": {"type": "string"}})
    async def code_help(self, question: str = "Why is this failing?") -> str:
        if self.ctx.brain is None:
            return "Code pair needs the AI brain."
        folder = await self._folder()
        root = (await self._git(folder, "rev-parse", "--show-toplevel")).strip() or folder
        diff = (await self._git(root, "diff", "--no-color"))[:15000]
        status = (await self._git(root, "status", "--short"))[:2000]
        tests = self.ctx.extras.get("last_test_output", "")[-6000:]
        prompt = (f"You are pair-programming. Question: {question}\nRepo: {root}\nGit status:\n{status}\n"
                  f"Diff:\n{diff}\nLast test output:\n{tests}\n\nFirst explain the cause in two spoken English "
                  "sentences. Then, if you can, give a fix as a unified diff relative to the repo root in a ```diff "
                  "block. Don't invent files you haven't seen.")
        answer = ""
        image = None
        if self.ctx.desktop is not None:
            folder_tmp = tempfile.mkdtemp(prefix="rose_codepair_")
            try:
                shot = await self.ctx.desktop.screenshot(Path(folder_tmp) / "rose_codepair.png")
                image = shot.read_bytes()
            except Exception:  # noqa: BLE001
                image = None
            finally:
                shutil.rmtree(folder_tmp, ignore_errors=True)
        answer = await (self.ctx.brain.see(prompt, image, "image/png") if image else self.ctx.brain.complete(prompt))
        self.patch, self.repo = extract_patch(answer), root
        spoken = answer.split("```")[0].strip()
        if self.patch:
            self.ctx.show("draft", self.patch)
            spoken += " The fix is on your screen. Say apply the fix to use it."
        return spoken

    # The plain "run_tests" tool belongs to the project skill (it also stores
    # the output for code_help); this one runs a test command you name.
    @tool("run_test_command", "Run a specific test command in the active terminal's folder and remember the output "
                              "for code help.", {"command": {"type": "string"}})
    async def run_test_command(self, command: str = "") -> str:
        folder = await self._folder()
        cmd = command or ("pytest -q" if Path(folder, "pyproject.toml").exists() or Path(folder, "tests").exists()
                          else "npm test --silent")
        result = await self.ctx.tools.call("run_command", {"command": cmd, "folder": folder})
        self.ctx.extras["last_test_output"] = result
        tail = result.strip().splitlines()[-1] if result.strip() else "no output"
        return f"Tests finished: {tail}"

    # The Allow is asked inside (not with action_kind) so the card can name the repo, the files and the patch.
    @tool("apply_fix", "Apply the patch Rose suggested to the repo (asks the owner first).")
    async def apply_fix(self) -> str:
        if not self.patch:
            return "There's no fix waiting."
        repo, patch = self.repo, self.patch
        files, added, removed = patch_stats(patch)
        ran, result = await self.ctx.guard.run(
            Action("apply_code", fix_summary(repo, patch),
                   {"repo": repo, "files": files, "added": added, "removed": removed, "patch": patch}),
            lambda: git_apply(repo, patch))
        if not ran:
            return "Okay, I didn't apply the fix. It's still waiting."
        code, err = result
        if code != 0:
            return f"The patch didn't apply cleanly: {err.strip()[:200]}"

        async def revert() -> tuple[bool, str]:
            rc, rerr = await git_apply(repo, patch, reverse=True)
            if rc != 0:
                return False, f"git couldn't take the fix back out ({rerr.strip()[:200] or f'exit code {rc}'})"
            return True, ""

        self.ctx.undo.push("the code fix", revert)
        self.patch = ""
        return "Applied. Say undo if you want it out again."

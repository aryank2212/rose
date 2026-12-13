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

from ..core.skills import Skill
from ..core.tools import tool
from ..desktop.base import run


def extract_patch(text: str) -> str:
    m = re.search(r"```(?:diff|patch)?\n(.*?)```", text, re.S)
    body = m.group(1) if m else text
    return body if ("--- " in body and "+++ " in body and "@@" in body) else ""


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
            try:
                shot = await self.ctx.desktop.screenshot(Path(tempfile.gettempdir()) / "rose_codepair.png")
                image = shot.read_bytes()
            except Exception:  # noqa: BLE001
                image = None
        answer = await (self.ctx.brain.see(prompt, image, "image/png") if image else self.ctx.brain.complete(prompt))
        self.patch, self.repo = extract_patch(answer), root
        spoken = answer.split("```")[0].strip()
        if self.patch:
            self.ctx.show("draft", self.patch)
            spoken += " The fix is on your screen. Say apply the fix to use it."
        return spoken

    @tool("run_tests", "Run the project's tests in the active terminal's folder and remember the output.",
          {"command": {"type": "string"}})
    async def run_tests(self, command: str = "") -> str:
        folder = await self._folder()
        cmd = command or ("pytest -q" if Path(folder, "pyproject.toml").exists() or Path(folder, "tests").exists()
                          else "npm test --silent")
        result = await self.ctx.tools.call("run_command", {"command": cmd, "folder": folder})
        self.ctx.extras["last_test_output"] = result
        tail = result.strip().splitlines()[-1] if result.strip() else "no output"
        return f"Tests finished: {tail}"

    @tool("apply_fix", "Apply the patch Rose suggested to the repo.", action_kind="apply_code",
          summarize=lambda a: "Apply the suggested code fix with git apply")
    async def apply_fix(self) -> str:
        if not self.patch:
            return "There's no fix waiting."
        with tempfile.NamedTemporaryFile("w", suffix=".patch", delete=False) as f:
            f.write(self.patch)
            pf = f.name
        code, _, err = await run("git", "-C", self.repo, "apply", "--whitespace=nowarn", pf, timeout=20)
        if code != 0:
            return f"The patch didn't apply cleanly: {err.strip()[:200]}"
        repo, patch_file = self.repo, pf

        async def revert() -> None:
            await run("git", "-C", repo, "apply", "-R", patch_file, timeout=20)

        self.ctx.undo.push("the code fix", revert)
        self.patch = ""
        return "Applied. Say undo if you want it out again."

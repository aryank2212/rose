"""Terminal helper: "how do I find files bigger than a gig?" Rose suggests
the command for your system (Arch, Debian, Fedora or Windows), explains
it, and runs it only if you say "run it". Running goes through the same
safety check as every command, so installs, deletes and sudo still ask.
"""

from __future__ import annotations

import platform
import re
import shutil

from ..core.skills import Skill
from ..core.tools import tool


def system_name() -> str:
    if platform.system() == "Windows":
        return "Windows with PowerShell"
    try:
        with open("/etc/os-release", encoding="utf-8") as f:
            info = dict(line.rstrip().split("=", 1) for line in f if "=" in line)
        name = info.get("PRETTY_NAME", "Linux").strip('"')
    except OSError:
        name = "Linux"
    shell = "fish" if shutil.which("fish") and "fish" in (__import__("os").environ.get("SHELL", "")) else "bash"
    return f"{name} with {shell}"


class TerminalHelper(Skill):
    name = "terminal_helper"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.command = ""
        self.folder = ""

    @tool("suggest_command", "Suggest a terminal command for what the owner wants to do, and explain it.",
          {"task": {"type": "string"}}, ["task"])
    async def suggest_command(self, task: str) -> str:
        if self.ctx.brain is None:
            return "I need the AI brain to suggest commands."
        raw = await self.ctx.brain.complete(
            f"System: {system_name()}. Give one command that does this: {task}\nReply exactly as:\nCOMMAND: <command>\n"
            "WHY: <one short spoken sentence>\nPrefer safe, read-only commands when possible.")
        m = re.search(r"COMMAND:\s*(.+)", raw)
        why = re.search(r"WHY:\s*(.+)", raw)
        if not m:
            return "I couldn't come up with a command for that."
        self.command = m.group(1).strip().strip("`")
        try:
            self.folder = await self.ctx.desktop.cwd_of_active_terminal() if self.ctx.desktop else ""
        except Exception:  # noqa: BLE001
            self.folder = ""
        self.ctx.show("draft", self.command)
        return f"{why.group(1).strip() if why else ''} The command is on your screen. Say run it to run it."

    @tool("run_suggested_command", "Run the command Rose just suggested.")
    async def run_suggested_command(self) -> str:
        if not self.command:
            return "I haven't suggested a command."
        cmd, self.command = self.command, ""
        args = {"command": cmd}
        if self.folder:
            args["folder"] = self.folder
        return await self.ctx.tools.call("run_command", args)

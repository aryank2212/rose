"""Native desktop control: apps, windows, workspaces, sound, brightness,
music, the clock, and (with your Allow) shell commands."""

from __future__ import annotations

import asyncio
import shlex
import sys
from datetime import datetime

from ..core.skills import Skill
from ..core.tools import tool
from ..desktop.extras import volume_number
from ..desktop.base import DesktopError


class System(Skill):
    name = "system"

    @property
    def d(self):  # noqa: ANN201
        if self.ctx.desktop is None:
            raise DesktopError("Desktop control isn't available.")
        return self.ctx.desktop

    @tool("open_app", "Open an installed app by name, e.g. Firefox, Spotify, VS Code.",
          {"name": {"type": "string"}}, ["name"])
    async def open_app(self, name: str) -> str:
        result = await self.d.open_app(name)
        self.ctx.undo.push(f"opening {name}", lambda: self.d.close_window(name))
        return result

    @tool("close_window", "Close an open window by app name or title.", {"name": {"type": "string"}}, ["name"])
    async def close_window(self, name: str) -> str:
        return await self.d.close_window(name)

    @tool("switch_to", "Bring an open window to the front.", {"name": {"type": "string"}}, ["name"])
    async def switch_to(self, name: str) -> str:
        return await self.d.focus(name)

    @tool("list_windows", "List open windows.")
    async def list_windows(self) -> str:
        wins = await self.d.windows()
        if not wins:
            return "No windows found."
        return "; ".join(f"{w.app or '?'}: {w.title[:60]}" for w in wins[:20])

    @tool("workspace", "Go to a workspace (virtual desktop) by number.", {"number": {"type": "integer"}}, ["number"])
    async def workspace(self, number: int) -> str:
        return await self.d.workspace(int(number))

    @tool("volume", "Set the volume to a level (0-100) or change it by an amount (+10, -10). No arguments reads it.",
          {"level": {"type": "integer"}, "change": {"type": "integer"}})
    async def volume(self, level: int | None = None, change: int | None = None) -> str:
        if level is None and change is None:
            return await (self.d.volume_now() if hasattr(self.d, "volume_now") else self.d.set_volume())
        before = await self._read("volume")
        result = await self.d.set_volume(level=level, change=change)
        if before is not None:
            self.ctx.undo.push(f"the volume change (back to {before}%)", lambda: self.d.set_volume(level=before))
        return result

    async def _read(self, what: str) -> int | None:
        try:
            if what == "volume":
                text = await (self.d.volume_now() if hasattr(self.d, "volume_now") else self.d.set_volume())
            else:
                text = await self.d.set_brightness()
        except Exception:  # noqa: BLE001
            return None
        return volume_number(text)

    @tool("mute_sound", "Mute or unmute the computer's sound (not Rose).")
    async def mute_sound(self) -> str:
        result = await self.d.toggle_mute()
        self.ctx.undo.push("the mute", self.d.toggle_mute)
        return result

    @tool("brightness", "Set screen brightness (1-100) or change it by an amount. No arguments reads it.",
          {"level": {"type": "integer"}, "change": {"type": "integer"}})
    async def brightness(self, level: int | None = None, change: int | None = None) -> str:
        if level is None and change is None:
            return await self.d.set_brightness()
        before = await self._read("brightness")
        result = await self.d.set_brightness(level=level, change=change)
        if before is not None:
            self.ctx.undo.push(f"the brightness change (back to {before}%)",
                               lambda: self.d.set_brightness(level=before))
        return result

    @tool("music", "Control music: play_pause, play, pause, next, previous, stop.",
          {"action": {"type": "string", "enum": ["play_pause", "play", "pause", "next", "previous", "stop"]}},
          ["action"])
    async def music(self, action: str) -> str:
        return await self.d.media(action)

    @tool("lock_screen", "Lock the computer.")
    async def lock_screen(self) -> str:
        return await self.d.lock()

    @tool("current_time", "The current date and time.")
    async def current_time(self) -> str:
        return datetime.now().strftime("It's %I:%M %p on %A, %d %B %Y.").replace(" 0", " ")

    @tool(
        "run_command",
        "Run a terminal command and get its output. Anything but simple read-only commands (ls, df, git status...) waits for "
        "the owner's Allow.",
        {"command": {"type": "string"}, "folder": {"type": "string"}},
        ["command"],
        action_kind="shell",
        summarize=lambda a: f"Run: {a.get('command', '')}",
    )
    async def run_command(self, command: str, folder: str = "") -> str:
        if sys.platform.startswith("win"):
            argv = ["powershell", "-NoProfile", "-NonInteractive", "-Command", command]
        else:
            argv = ["bash", "-lc", command]
        proc = await asyncio.create_subprocess_exec(
            *argv, cwd=folder or None, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        )
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), 120)
        except asyncio.TimeoutError:
            proc.kill()
            return "The command took longer than two minutes, so I stopped it."
        text = out.decode(errors="replace").strip()
        tail = text[-1500:] if len(text) > 1500 else text
        return f"Exit code {proc.returncode}. Output: {tail or '(none)'}"

    @tool("undo_last", "Undo the last thing Rose changed (volume, brightness, an app she opened, a mood, moved files, "
                       "a code fix), within the last hour.")
    async def undo_last(self) -> str:
        return await self.ctx.undo.undo(self.ctx.guard)


def quote(cmd: list[str]) -> str:
    return " ".join(shlex.quote(c) for c in cmd)

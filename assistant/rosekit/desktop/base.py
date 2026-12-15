"""Desktop control: one interface, a native backend per system."""

from __future__ import annotations

import abc
import asyncio
import os
import shutil
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Window:
    title: str
    app: str
    pid: int = 0
    id: str = ""
    workspace: str = ""


class DesktopError(RuntimeError):
    pass


async def run(*cmd: str, timeout: float = 5.0, input_text: str | None = None) -> tuple[int, str, str]:
    """Run a program without a shell. Returns (exit code, stdout, stderr)."""
    if not shutil.which(cmd[0]):
        return 127, "", f"{cmd[0]} is not installed"
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdin=asyncio.subprocess.PIPE if input_text is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(
            proc.communicate(input_text.encode() if input_text is not None else None), timeout
        )
    except asyncio.TimeoutError:
        proc.kill()
        return 124, "", f"{cmd[0]} took too long"
    return proc.returncode or 0, out.decode(errors="replace").strip(), err.decode(errors="replace").strip()


def spawn_detached(*cmd: str) -> None:
    """Start an app and let it outlive Rose."""
    import subprocess
    import sys

    kwargs: dict = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "stdin": subprocess.DEVNULL}
    if sys.platform.startswith("win"):
        kwargs["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen(list(cmd), **kwargs)  # noqa: S603


def clamp(v: float, lo: float = 0, hi: float = 100) -> int:
    return int(max(lo, min(hi, v)))


class Desktop(abc.ABC):
    name = "desktop"

    @abc.abstractmethod
    async def open_app(self, name: str) -> str: ...

    @abc.abstractmethod
    async def close_window(self, name: str) -> str: ...

    @abc.abstractmethod
    async def focus(self, name: str) -> str: ...

    @abc.abstractmethod
    async def windows(self) -> list[Window]: ...

    @abc.abstractmethod
    async def active_window(self) -> Window | None: ...

    @abc.abstractmethod
    async def set_volume(self, level: int | None = None, change: int | None = None) -> str: ...

    @abc.abstractmethod
    async def toggle_mute(self) -> str: ...

    @abc.abstractmethod
    async def set_brightness(self, level: int | None = None, change: int | None = None) -> str: ...

    @abc.abstractmethod
    async def media(self, action: str) -> str: ...

    @abc.abstractmethod
    async def screenshot(self, path: Path) -> Path: ...

    @abc.abstractmethod
    async def type_text(self, text: str) -> str: ...

    async def workspace(self, number: int) -> str:
        return "Switching workspaces by number isn't supported on this desktop."

    async def lock(self) -> str:
        return "Locking isn't supported on this desktop."

    async def notify(self, title: str, body: str) -> bool:
        return False

    async def cwd_of_active_terminal(self) -> str:
        """Folder of the terminal you're looking at, if it is a terminal."""
        return ""


def find_window(windows: list[Window], name: str) -> Window | None:
    name = name.lower().strip()
    exact = [w for w in windows if w.app.lower() == name]
    if exact:
        return exact[0]
    for w in windows:
        if name in w.app.lower() or name in w.title.lower():
            return w
    return None


def proc_cwd_linux(pid: int) -> str:
    """Working folder of the deepest process under ``pid`` (a terminal's shell)."""
    try:
        children = Path(f"/proc/{pid}/task/{pid}/children").read_text().split()
    except OSError:
        children = []
    for child in reversed(children):
        deeper = proc_cwd_linux(int(child))
        if deeper:
            return deeper
    try:
        return os.readlink(f"/proc/{pid}/cwd")
    except OSError:
        return ""

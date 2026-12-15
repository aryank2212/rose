"""A dozen everyday tools. Each one is small, safe and works on its own.

Nothing here sends messages, posts, buys, deletes or touches your accounts.
Apps are opened only from their installed launcher entry or a program on
your PATH, without a shell, so a reply can't run arbitrary commands.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import inspect
import logging
import os
import re
import shutil
import subprocess
import sys
import urllib.parse
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable

from .config import data_dir

log = logging.getLogger("rose.tools")


@dataclass
class Tool:
    name: str
    description: str
    params: dict[str, dict[str, Any]]
    required: list[str]
    fn: Callable[..., Any]

    def declaration(self) -> dict[str, Any]:
        d: dict[str, Any] = {"name": self.name, "description": self.description}
        if self.params:
            d["parameters"] = {"type": "object", "properties": self.params, "required": self.required}
        return d


class ToolBox:
    def __init__(self) -> None:
        self.tools: dict[str, Tool] = {}

    def __len__(self) -> int:
        return len(self.tools)

    def add(self, name: str, description: str, params: dict | None = None, required: list[str] | None = None):  # noqa: ANN201
        def wrap(fn: Callable[..., Any]) -> Callable[..., Any]:
            self.tools[name] = Tool(name, description, params or {}, required or [], fn)
            return fn
        return wrap

    def declarations(self) -> list[dict[str, Any]]:
        return [t.declaration() for t in self.tools.values()]

    async def call(self, name: str, args: dict[str, Any]) -> str:
        tool = self.tools.get(name)
        if tool is None:
            return f"There's no tool called {name}."
        allowed = {k: v for k, v in dict(args).items() if k in tool.params}
        try:
            out = tool.fn(**allowed)
            if inspect.isawaitable(out):
                out = await out
            return str(out)
        except Exception as exc:  # noqa: BLE001 - report, don't crash
            log.exception("Tool %s failed", name)
            return f"{name} failed: {exc}"


def _run(cmd: list[str], timeout: float = 5) -> tuple[bool, str]:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)  # noqa: S603
        return r.returncode == 0, (r.stdout or r.stderr).strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)


def _detach(cmd: list[str]) -> None:
    subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,  # noqa: S603
                     stderr=subprocess.DEVNULL, start_new_session=True)


# -- opening apps --------------------------------------------------------------------------
def desktop_entries() -> dict[str, Path]:
    """Installed apps (Linux): name and file stem, lower-case -> .desktop file."""
    dirs = [Path.home() / ".local/share/applications", Path("/usr/share/applications"),
            Path("/usr/local/share/applications"), Path("/var/lib/flatpak/exports/share/applications"),
            Path.home() / ".local/share/flatpak/exports/share/applications"]
    out: dict[str, Path] = {}
    for d in dirs:
        for f in d.glob("*.desktop") if d.is_dir() else []:
            try:
                text = f.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            if re.search(r"^NoDisplay=true", text, re.M):
                continue
            m = re.search(r"^Name=(.+)$", text, re.M)
            if m:
                out.setdefault(m.group(1).strip().lower(), f)
            out.setdefault(f.stem.lower(), f)
    return out


def find_app(name: str, entries: dict[str, Path]) -> Path | None:
    q = name.strip().lower()
    if not q:
        return None
    if q in entries:
        return entries[q]
    hits = sorted((k for k in entries if q in k), key=len)
    return entries[hits[0]] if hits else None


def open_app(name: str) -> str:
    if sys.platform == "win32":
        os.startfile(name)  # type: ignore[attr-defined]  # noqa: S606
        return f"Opening {name}."
    entry = find_app(name, desktop_entries())
    if entry is not None:
        if shutil.which("gtk-launch"):
            _detach(["gtk-launch", entry.name])
        elif shutil.which("gio"):
            _detach(["gio", "launch", str(entry)])
        else:
            return "I found the app but have no way to launch it (install gtk3 or glib2)."
        return f"Opening {entry.stem}."
    exe = shutil.which(name.strip().lower().replace(" ", "-"))
    if exe and re.fullmatch(r"[\w.+-]+", Path(exe).name):
        _detach([exe])
        return f"Opening {Path(exe).name}."
    return f"I couldn't find an app called {name}."


def open_website(url: str) -> str:
    url = url.strip()
    if not re.match(r"^https?://", url):
        url = "https://" + url
    if not re.match(r"^https?://[\w.-]+(:\d+)?(/\S*)?$", url):
        return "That doesn't look like a web address."
    webbrowser.open(url)
    return f"Opened {urllib.parse.urlparse(url).netloc}."


def web_search(query: str) -> str:
    webbrowser.open("https://duckduckgo.com/?q=" + urllib.parse.quote_plus(query))
    return f"Searching the web for {query}."


# -- sound and media ---------------------------------------------------------------------
def set_volume(percent: int) -> str:
    p = max(0, min(150, int(percent)))
    if shutil.which("wpctl"):
        ok, msg = _run(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{p / 100:.2f}"])
    elif shutil.which("pactl"):
        ok, msg = _run(["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{p}%"])
    else:
        return "I can't change the volume here (no wpctl or pactl)."
    return f"Volume set to {p} percent." if ok else f"Couldn't set the volume: {msg}"


def mute(on: bool = True) -> str:
    if shutil.which("wpctl"):
        ok, msg = _run(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "1" if on else "0"])
    elif shutil.which("pactl"):
        ok, msg = _run(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "1" if on else "0"])
    else:
        return "I can't mute here (no wpctl or pactl)."
    return ("Muted." if on else "Unmuted.") if ok else f"Couldn't do that: {msg}"


def media(action: str) -> str:
    cmd = {"play": "play", "pause": "pause", "play_pause": "play-pause", "next": "next", "previous": "previous",
           "stop": "stop"}.get(action)
    if cmd is None:
        return "Use play, pause, play_pause, next, previous or stop."
    if not shutil.which("playerctl"):
        return "Install playerctl so I can control music and videos."
    ok, msg = _run(["playerctl", cmd])
    return "Done." if ok else ("Nothing is playing." if "No players" in msg else f"Couldn't do that: {msg}")


def now_playing() -> str:
    if not shutil.which("playerctl"):
        return "Install playerctl so I can see what's playing."
    ok, msg = _run(["playerctl", "metadata", "--format", "{{artist}} - {{title}} ({{status}})"])
    return msg if ok and msg.strip(" -()") else "Nothing is playing."


# -- the laptop --------------------------------------------------------------------------
def battery() -> str:
    base = Path("/sys/class/power_supply")
    for b in sorted(base.glob("BAT*")) if base.is_dir() else []:
        try:
            cap = (b / "capacity").read_text().strip()
            status = (b / "status").read_text().strip().lower()
        except OSError:
            continue
        return f"Battery is at {cap} percent and {status}."
    try:
        import psutil  # optional, for Windows

        s = psutil.sensors_battery()
        if s:
            return f"Battery is at {round(s.percent)} percent and {'charging' if s.power_plugged else 'discharging'}."
    except ImportError:
        pass
    return "I can't find a battery on this machine."


def system_status() -> str:
    parts = []
    try:
        load = os.getloadavg()[0]
        parts.append(f"load {load:.1f} on {os.cpu_count()} cores")
    except (OSError, AttributeError):
        pass
    try:
        mem = dict(ln.split(":", 1) for ln in Path("/proc/meminfo").read_text().splitlines() if ":" in ln)
        total = int(mem["MemTotal"].split()[0]) / 1048576
        avail = int(mem["MemAvailable"].split()[0]) / 1048576
        parts.append(f"{total - avail:.1f} of {total:.1f} GB memory used")
    except (OSError, KeyError, ValueError):
        pass
    du = shutil.disk_usage(Path.home())
    parts.append(f"{du.free / 1e9:.0f} GB free on the home drive")
    return "; ".join(parts) + "."


def lock_screen() -> str:
    for cmd in (["loginctl", "lock-session"], ["hyprlock"], ["xdg-screensaver", "lock"]):
        if shutil.which(cmd[0]):
            _detach(cmd)
            return "Locking the screen."
    if sys.platform == "win32":
        _detach(["rundll32.exe", "user32.dll,LockWorkStation"])
        return "Locking the screen."
    return "I don't know how to lock this screen."


# -- notes -------------------------------------------------------------------------------
def notes_file() -> Path:
    return data_dir() / "notes.md"


def take_note(text: str) -> str:
    f = notes_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    with f.open("a", encoding="utf-8") as fh:
        fh.write(f"- {dt.datetime.now():%Y-%m-%d %H:%M} {text.strip()}\n")
    return "Noted."


def read_notes(count: int = 5) -> str:
    f = notes_file()
    if not f.exists():
        return "You have no notes yet."
    lines = [ln[2:] for ln in f.read_text(encoding="utf-8").splitlines() if ln.startswith("- ")]
    return "\n".join(lines[-max(1, min(int(count), 20)):]) or "You have no notes yet."


_timers: set[asyncio.Task[None]] = set()


def build(say: Callable[[str], Awaitable[None]] | None = None) -> ToolBox:
    """The default tools. ``say`` lets timers speak when they go off."""
    box = ToolBox()
    box.add("get_time", "The current local date and time.")(
        lambda: dt.datetime.now().strftime("It's %A, %d %B %Y, %I:%M %p."))
    box.add("open_app", "Open an installed application by name, e.g. Firefox, Spotify, terminal.",
            {"name": {"type": "string"}}, ["name"])(open_app)
    box.add("open_website", "Open a web address in the browser.", {"url": {"type": "string"}}, ["url"])(open_website)
    box.add("web_search", "Search the web in the browser.", {"query": {"type": "string"}}, ["query"])(web_search)
    box.add("set_volume", "Set the speaker volume in percent (0-150).",
            {"percent": {"type": "integer"}}, ["percent"])(set_volume)
    box.add("mute", "Mute (on=true) or unmute (on=false) the speakers.", {"on": {"type": "boolean"}}, ["on"])(mute)
    box.add("media", "Control music or video: play, pause, play_pause, next, previous, stop.",
            {"action": {"type": "string", "enum": ["play", "pause", "play_pause", "next", "previous", "stop"]}},
            ["action"])(media)
    box.add("now_playing", "What song or video is playing.")(now_playing)
    box.add("battery", "Battery level and whether it's charging.")(battery)
    box.add("system_status", "CPU load, memory and free disk space.")(system_status)
    box.add("lock_screen", "Lock the screen.")(lock_screen)
    box.add("take_note", "Save a short note for later.", {"text": {"type": "string"}}, ["text"])(take_note)
    box.add("read_notes", "Read back the latest notes.", {"count": {"type": "integer"}})(read_notes)

    async def set_timer(minutes: float, label: str = "") -> str:
        secs = max(1.0, float(minutes) * 60)

        async def ring() -> None:
            await asyncio.sleep(secs)
            if say is not None:
                await say(f"Your {label + ' ' if label else ''}timer is done.")

        task = asyncio.get_running_loop().create_task(ring())
        _timers.add(task)
        task.add_done_callback(_timers.discard)
        return f"Timer set for {minutes:g} minute{'s' if float(minutes) != 1 else ''}."

    box.add("set_timer", "Start a timer that Rose announces when it ends.",
            {"minutes": {"type": "number"}, "label": {"type": "string"}}, ["minutes"])(set_timer)
    return box

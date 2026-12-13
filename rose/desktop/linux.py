"""Linux desktops: Hyprland first-class, plus GNOME, KDE and plain X11.

Sound goes through PipeWire's ``wpctl`` (or PulseAudio's ``pactl``),
brightness through ``brightnessctl``, music through ``playerctl``.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from .apps import find_app
from .base import Desktop, DesktopError, Window, clamp, find_window, proc_cwd_linux, run, spawn_detached


class LinuxCommon(Desktop):
    """The parts every Linux desktop shares."""

    # -- sound -----------------------------------------------------------------
    async def set_volume(self, level: int | None = None, change: int | None = None) -> str:
        if level is not None:
            level = clamp(level, 0, 150)
            arg_wp, arg_pa = f"{level / 100:.2f}", f"{level}%"
        elif change is not None:
            sign = "+" if change >= 0 else "-"
            arg_wp, arg_pa = f"{abs(change)}%{sign}", f"{sign}{abs(change)}%"
        else:
            return await self.volume_now()
        code, _, _ = await run("wpctl", "set-volume", "-l", "1.5", "@DEFAULT_AUDIO_SINK@", arg_wp)
        if code != 0:
            code, _, err = await run("pactl", "set-sink-volume", "@DEFAULT_SINK@", arg_pa)
            if code != 0:
                raise DesktopError(f"Couldn't change the volume: {err or 'no wpctl or pactl'}")
        return await self.volume_now()

    async def volume_now(self) -> str:
        code, out, _ = await run("wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@")
        if code == 0:
            m = re.search(r"([\d.]+)", out)
            muted = "MUTED" in out
            if m:
                return f"Volume is {round(float(m.group(1)) * 100)}%" + (" and muted." if muted else ".")
        code, out, _ = await run("pactl", "get-sink-volume", "@DEFAULT_SINK@")
        m = re.search(r"(\d+)%", out)
        return f"Volume is {m.group(1)}%." if m else "Volume changed."

    async def toggle_mute(self) -> str:
        code, _, _ = await run("wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "toggle")
        if code != 0:
            await run("pactl", "set-sink-mute", "@DEFAULT_SINK@", "toggle")
        return await self.volume_now()

    async def set_brightness(self, level: int | None = None, change: int | None = None) -> str:
        if level is not None:
            arg = f"{clamp(level, 1, 100)}%"
        elif change is not None:
            arg = f"{abs(change)}%{'+' if change >= 0 else '-'}"
        else:
            arg = ""
        if arg:
            code, _, err = await run("brightnessctl", "-q", "set", arg)
            if code != 0:
                raise DesktopError(f"Couldn't change brightness: {err}")
        code, cur, _ = await run("brightnessctl", "get")
        code2, mx, _ = await run("brightnessctl", "max")
        if code == 0 and code2 == 0 and mx.isdigit() and int(mx):
            return f"Brightness is {round(int(cur) * 100 / int(mx))}%."
        return "Brightness changed."

    async def media(self, action: str) -> str:
        verbs = {"play_pause": "play-pause", "play": "play", "pause": "pause", "next": "next",
                 "previous": "previous", "stop": "stop"}
        verb = verbs.get(action)
        if not verb:
            raise DesktopError(f"Unknown media action {action}.")
        code, _, err = await run("playerctl", verb)
        if code != 0:
            raise DesktopError("No music player is running." if "No players" in err else f"playerctl: {err}")
        code, out, _ = await run("playerctl", "metadata", "--format", "{{artist}} - {{title}}")
        return f"Now: {out}." if code == 0 and out.strip(" -") else "Done."

    async def notify(self, title: str, body: str) -> bool:
        code, _, _ = await run("notify-send", "-a", "Rose", title, body)
        return code == 0

    # -- apps ----------------------------------------------------------------------
    async def launch(self, cmd: list[str]) -> None:
        spawn_detached(*cmd)

    async def open_app(self, name: str) -> str:
        app = find_app(name)
        if app is None:
            raise DesktopError(f"I couldn't find an app called {name}.")
        await self.launch(app.launch)
        return f"Opening {app.name}."

    async def close_window(self, name: str) -> str:
        w = find_window(await self.windows(), name)
        if not w:
            raise DesktopError(f"No open window matches {name}.")
        await self._close(w)
        return f"Closed {w.app or w.title}."

    async def focus(self, name: str) -> str:
        w = find_window(await self.windows(), name)
        if not w:
            raise DesktopError(f"No open window matches {name}.")
        await self._focus(w)
        return f"Switched to {w.app or w.title}."

    async def _close(self, w: Window) -> None:
        await run("wmctrl", "-ic", w.id)

    async def _focus(self, w: Window) -> None:
        await run("wmctrl", "-ia", w.id)

    async def windows(self) -> list[Window]:
        code, out, _ = await run("wmctrl", "-lp")
        if code != 0:
            return []
        out_list = []
        for line in out.splitlines():
            parts = line.split(None, 4)
            if len(parts) < 5:
                continue
            wid, desk, pid, _host, title = parts
            app = _app_from_pid(int(pid)) if pid.isdigit() else ""
            out_list.append(Window(title=title, app=app, pid=int(pid) if pid.isdigit() else 0, id=wid, workspace=desk))
        return out_list

    async def active_window(self) -> Window | None:
        code, wid, _ = await run("xdotool", "getactivewindow")
        if code != 0:
            return None
        _, title, _ = await run("xdotool", "getwindowname", wid)
        _, pid, _ = await run("xdotool", "getwindowpid", wid)
        pid_i = int(pid) if pid.isdigit() else 0
        return Window(title=title, app=_app_from_pid(pid_i), pid=pid_i, id=wid)

    async def screenshot(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        for cmd in (
            ("grim", str(path)),
            ("gnome-screenshot", "-f", str(path)),
            ("spectacle", "-b", "-n", "-f", "-o", str(path)),
            ("scrot", "-o", str(path)),
            ("import", "-window", "root", str(path)),
        ):
            code, _, _ = await run(*cmd, timeout=10)
            if code == 0 and path.exists():
                return path
        raise DesktopError("No screenshot tool worked. Install grim (Wayland) or scrot (X11).")

    async def type_text(self, text: str) -> str:
        wayland = bool(os.environ.get("WAYLAND_DISPLAY"))
        attempts = [("wtype", "--", text), ("ydotool", "type", "--", text)] if wayland else []
        attempts.append(("xdotool", "type", "--clearmodifiers", "--delay", "4", "--", text))
        for cmd in attempts:
            code, _, _ = await run(*cmd, timeout=30)
            if code == 0:
                return "Typed."
        raise DesktopError("No typing tool worked. Install wtype (Wayland) or xdotool (X11).")

    async def lock(self) -> str:
        for cmd in (("loginctl", "lock-session"), ("hyprlock",), ("xdg-screensaver", "lock")):
            code, _, _ = await run(*cmd)
            if code == 0:
                return "Locked."
        return "I couldn't lock the screen."

    async def cwd_of_active_terminal(self) -> str:
        w = await self.active_window()
        if not w or not w.pid:
            return ""
        return proc_cwd_linux(w.pid)


def _app_from_pid(pid: int) -> str:
    try:
        return Path(f"/proc/{pid}/comm").read_text().strip()
    except OSError:
        return ""


class HyprlandDesktop(LinuxCommon):
    name = "hyprland"

    async def _hypr(self, *args: str) -> str:
        code, out, err = await run("hyprctl", *args)
        if code != 0:
            raise DesktopError(f"hyprctl: {err or out}")
        return out

    async def launch(self, cmd: list[str]) -> None:
        # Let Hyprland start it, so it lands on the current workspace like a normal launch.
        await self._hypr("dispatch", "exec", " ".join(_quote(c) for c in cmd))

    async def windows(self) -> list[Window]:
        data = json.loads(await self._hypr("-j", "clients") or "[]")
        return [
            Window(title=c.get("title", ""), app=c.get("class", ""), pid=int(c.get("pid", 0)),
                   id=c.get("address", ""), workspace=str((c.get("workspace") or {}).get("name", "")))
            for c in data if c.get("mapped", True)
        ]

    async def active_window(self) -> Window | None:
        data = json.loads(await self._hypr("-j", "activewindow") or "{}")
        if not data:
            return None
        return Window(title=data.get("title", ""), app=data.get("class", ""), pid=int(data.get("pid", 0)),
                      id=data.get("address", ""), workspace=str((data.get("workspace") or {}).get("name", "")))

    async def _close(self, w: Window) -> None:
        await self._hypr("dispatch", "closewindow", f"address:{w.id}")

    async def _focus(self, w: Window) -> None:
        await self._hypr("dispatch", "focuswindow", f"address:{w.id}")

    async def workspace(self, number: int) -> str:
        await self._hypr("dispatch", "workspace", str(int(number)))
        return f"Workspace {number}."

    async def screenshot(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        code, _, err = await run("grim", str(path), timeout=10)
        if code != 0:
            raise DesktopError(f"grim failed: {err}")
        return path


class GnomeDesktop(LinuxCommon):
    name = "gnome"


class KdeDesktop(LinuxCommon):
    name = "kde"

    async def windows(self) -> list[Window]:
        # kdotool works on KDE Wayland; wmctrl covers X11.
        code, out, _ = await run("kdotool", "search", "--class", ".")
        if code != 0:
            return await super().windows()
        wins = []
        for wid in out.split():
            _, title, _ = await run("kdotool", "getwindowname", wid)
            _, cls, _ = await run("kdotool", "getwindowclassname", wid)
            wins.append(Window(title=title, app=cls, id=wid))
        return wins

    async def active_window(self) -> Window | None:
        code, wid, _ = await run("kdotool", "getactivewindow")
        if code != 0:
            return await super().active_window()
        _, title, _ = await run("kdotool", "getwindowname", wid)
        _, cls, _ = await run("kdotool", "getwindowclassname", wid)
        _, pid, _ = await run("kdotool", "getwindowpid", wid)
        return Window(title=title, app=cls, pid=int(pid) if pid.isdigit() else 0, id=wid)

    async def _focus(self, w: Window) -> None:
        code, _, _ = await run("kdotool", "windowactivate", w.id)
        if code != 0:
            await super()._focus(w)

    async def _close(self, w: Window) -> None:
        code, _, _ = await run("kdotool", "windowclose", w.id)
        if code != 0:
            await super()._close(w)


class X11Desktop(LinuxCommon):
    name = "x11"

    async def workspace(self, number: int) -> str:
        code, _, err = await run("wmctrl", "-s", str(int(number) - 1))
        if code != 0:
            raise DesktopError(err or "wmctrl failed")
        return f"Workspace {number}."


def _quote(part: str) -> str:
    return part if re.fullmatch(r"[\w@%+=:,./-]+", part) else "'" + part.replace("'", "'\\''") + "'"


def detect() -> type[LinuxCommon]:
    if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return HyprlandDesktop
    session = (os.environ.get("XDG_CURRENT_DESKTOP", "") + ":" + os.environ.get("DESKTOP_SESSION", "")).lower()
    if "kde" in session or "plasma" in session:
        return KdeDesktop
    if "gnome" in session or "ubuntu" in session:
        return GnomeDesktop
    return X11Desktop

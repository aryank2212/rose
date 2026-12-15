"""Small desktop helpers the newer skills share, for Linux and Windows.

Clipboard, where the mouse pointer is, how long you've been idle, light or
dark theme, do-not-disturb, and opening a file or link. Each helper tries
the usual tools for your desktop and says plainly when none is installed.
"""

from __future__ import annotations

import ctypes
import os
import re
import sys
from pathlib import Path

from .base import DesktopError, run, spawn_detached

WINDOWS = sys.platform.startswith("win")
WAYLAND = bool(os.environ.get("WAYLAND_DISPLAY"))


def desktop_kind() -> str:
    if WINDOWS:
        return "windows"
    if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return "hyprland"
    session = (os.environ.get("XDG_CURRENT_DESKTOP") or "").lower()
    if "gnome" in session:
        return "gnome"
    if "kde" in session or "plasma" in session:
        return "kde"
    return "x11" if os.environ.get("DISPLAY") else "unknown"


def _ps(script: str) -> tuple[str, ...]:
    return ("powershell", "-NoProfile", "-NonInteractive", "-Command", script)


# -- clipboard -------------------------------------------------------------------
async def clipboard_get() -> str:
    if WINDOWS:
        code, out, _ = await run(*_ps("Get-Clipboard -Raw"))
        return out if code == 0 else ""
    tries = [("wl-paste", "--no-newline", "--type", "text")] if WAYLAND else []
    tries += [("xclip", "-selection", "clipboard", "-o"), ("xsel", "--clipboard", "--output")]
    for cmd in tries:
        code, out, _ = await run(*cmd, timeout=3)
        if code == 0:
            return out
    return ""


async def clipboard_set(text: str) -> None:
    if WINDOWS:
        code, _, err = await run("clip", input_text=text)
        if code != 0:
            raise DesktopError(f"Couldn't set the clipboard: {err}")
        return
    tries = [("wl-copy",)] if WAYLAND else []
    tries += [("xclip", "-selection", "clipboard"), ("xsel", "--clipboard", "--input")]
    for cmd in tries:
        code, _, _ = await run(*cmd, input_text=text, timeout=3)
        if code == 0:
            return
    raise DesktopError("No clipboard tool worked. Install wl-clipboard (Wayland) or xclip (X11).")


async def paste_keys() -> None:
    """Press Ctrl+V in the window you're in."""
    if WINDOWS:
        from .windows import VK, tap  # noqa: PLC0415

        tap(VK.get("control", 0x11), 0x56)
        return
    for cmd in (("wtype", "-M", "ctrl", "v", "-m", "ctrl"), ("ydotool", "key", "29:1", "47:1", "47:0", "29:0"),
                ("xdotool", "key", "--clearmodifiers", "ctrl+v")):
        if (await run(*cmd))[0] == 0:
            return
    raise DesktopError("No key tool worked. Install wtype (Wayland) or xdotool (X11).")


# -- pointer and idle ------------------------------------------------------------------
async def pointer() -> tuple[int, int] | None:
    if WINDOWS:
        class POINT(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

        pt = POINT()
        ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))  # type: ignore[attr-defined]
        return pt.x, pt.y
    kind = desktop_kind()
    if kind == "hyprland":
        code, out, _ = await run("hyprctl", "cursorpos")
        m = re.match(r"\s*(-?\d+),\s*(-?\d+)", out)
        if code == 0 and m:
            return int(m.group(1)), int(m.group(2))
    code, out, _ = await run("xdotool", "getmouselocation", "--shell")
    if code == 0:
        vals = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
        if "X" in vals and "Y" in vals:
            return int(vals["X"]), int(vals["Y"])
    return None


async def idle_seconds() -> float | None:
    if WINDOWS:
        class LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

        info = LASTINPUTINFO()
        info.cbSize = ctypes.sizeof(info)
        if ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):  # type: ignore[attr-defined]
            return (ctypes.windll.kernel32.GetTickCount() - info.dwTime) / 1000.0  # type: ignore[attr-defined]
        return None
    code, out, _ = await run("gdbus", "call", "--session", "--dest", "org.gnome.Mutter.IdleMonitor",
                             "--object-path", "/org/gnome/Mutter/IdleMonitor/Core",
                             "--method", "org.gnome.Mutter.IdleMonitor.GetIdletime")
    m = re.search(r"uint64 (\d+)", out)
    if code == 0 and m:
        return int(m.group(1)) / 1000.0
    code, out, _ = await run("xprintidle")
    if code == 0 and out.isdigit():
        return int(out) / 1000.0
    return None


# -- theme and do-not-disturb ---------------------------------------------------------------
async def set_theme(dark: bool) -> str:
    kind = desktop_kind()
    if WINDOWS:
        v = 0 if dark else 1
        key = r"HKCU:\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
        code, _, err = await run(*_ps(f"Set-ItemProperty -Path '{key}' -Name AppsUseLightTheme -Value {v}; "
                                      f"Set-ItemProperty -Path '{key}' -Name SystemUsesLightTheme -Value {v}"))
        if code != 0:
            raise DesktopError(f"Couldn't change the theme: {err}")
    elif kind == "kde":
        scheme = "BreezeDark" if dark else "BreezeLight"
        if (await run("plasma-apply-colorscheme", scheme))[0] != 0:
            raise DesktopError("plasma-apply-colorscheme isn't available.")
    else:
        # GNOME, and most Hyprland setups that follow the GTK portal setting.
        value = "prefer-dark" if dark else "prefer-light"
        if (await run("gsettings", "set", "org.gnome.desktop.interface", "color-scheme", value))[0] != 0:
            raise DesktopError("gsettings isn't available, so I can't switch the theme here.")
    return "Dark theme on." if dark else "Light theme on."


async def get_dark_theme() -> bool | None:
    if WINDOWS:
        code, out, _ = await run(*_ps(r"(Get-ItemProperty -Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion"
                                      r"\Themes\Personalize').AppsUseLightTheme"))
        return out.strip() == "0" if code == 0 else None
    code, out, _ = await run("gsettings", "get", "org.gnome.desktop.interface", "color-scheme")
    return ("dark" in out) if code == 0 else None


async def set_dnd(on: bool) -> str:
    kind = desktop_kind()
    if WINDOWS:
        return "Windows doesn't let apps switch Focus Assist, so turn it on from the Action Center."
    if kind == "gnome":
        code, _, _ = await run("gsettings", "set", "org.gnome.desktop.notifications", "show-banners",
                               "false" if on else "true")
        if code == 0:
            return "Do not disturb is on." if on else "Do not disturb is off."
    for cmd in ((("makoctl", "mode", "-a" if on else "-r", "do-not-disturb")),
                (("dunstctl", "set-paused", "true" if on else "false")),
                (("swaync-client", "-dn" if on else "-df"))):
        if (await run(*cmd))[0] == 0:
            return "Do not disturb is on." if on else "Do not disturb is off."
    if kind == "kde":
        return "KDE keeps do-not-disturb in its tray; I couldn't switch it from here."
    raise DesktopError("No notification daemon I know answered (mako, dunst, swaync or GNOME).")


# -- opening things -----------------------------------------------------------------------
def open_path(target: str | Path) -> None:
    target = str(target)
    if WINDOWS:
        os.startfile(target)  # type: ignore[attr-defined]  # noqa: S606
    else:
        spawn_detached("xdg-open", target)


def volume_number(text: str) -> int | None:
    m = re.search(r"(\d+)\s*%", text)
    return int(m.group(1)) if m else None

"""Pick the desktop backend for this computer."""

from __future__ import annotations

import sys

from .base import Desktop, DesktopError, Window

__all__ = ["Desktop", "DesktopError", "Window", "make_desktop"]


def make_desktop(backend: str = "auto") -> Desktop:
    if backend == "windows" or (backend == "auto" and sys.platform.startswith("win")):
        from .windows import WindowsDesktop

        return WindowsDesktop()
    from . import linux

    chosen = {
        "hyprland": linux.HyprlandDesktop,
        "gnome": linux.GnomeDesktop,
        "kde": linux.KdeDesktop,
        "x11": linux.X11Desktop,
    }.get(backend) or linux.detect()
    return chosen()

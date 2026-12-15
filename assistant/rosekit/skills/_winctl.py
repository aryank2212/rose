"""Moving and sizing other apps' windows, one small backend per desktop.

Used by the window layouts skill (and the screen OCR helper, for the active
window's rectangle). Hyprland goes through ``hyprctl``, X11 through
``wmctrl``, KDE on Wayland through ``kdotool`` (best effort), and Windows
through the Win32 API. GNOME on Wayland doesn't let one app move another's
windows, so it gets a clear "not here" message instead.

The parsers and rectangle maths are plain functions so they can be tested
without a desktop.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from ..desktop.base import Window, run

Rect = tuple[int, int, int, int]  # x, y, width, height


class Unsupported(RuntimeError):
    """Raised with a short spoken reason when this desktop can't move windows."""


@dataclass
class Placed:
    """A window and where it sits now, enough to put it back later."""

    window: Window
    rect: Rect
    floating: bool = True
    workspace: str = ""
    monitor: str = ""
    maximized: bool = False
    minimized: bool = False
    extra: dict = field(default_factory=dict)


# -- pure helpers -------------------------------------------------------------------
def clamp_rect(rect: Rect, min_size: int = 50) -> Rect:
    x, y, w, h = (int(round(v)) for v in rect)
    return x, y, max(min_size, w), max(min_size, h)


def intersect(a: Rect, b: Rect) -> Rect | None:
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1, y1 = min(a[0] + a[2], b[0] + b[2]), min(a[1] + a[3], b[1] + b[3])
    if x1 <= x0 or y1 <= y0:
        return None
    return x0, y0, x1 - x0, y1 - y0


def contains_point(rect: Rect, x: float, y: float) -> bool:
    return rect[0] <= x < rect[0] + rect[2] and rect[1] <= y < rect[1] + rect[3]


def center(rect: Rect) -> tuple[float, float]:
    return rect[0] + rect[2] / 2, rect[1] + rect[3] / 2


def monitor_for(rect: Rect | None, monitors: list[Rect]) -> Rect | None:
    """The monitor holding the centre of ``rect`` (or the first one)."""
    if not monitors:
        return None
    if rect is not None:
        cx, cy = center(rect)
        for m in monitors:
            if contains_point(m, cx, cy):
                return m
    return monitors[0]


def hypr_work_area(mon: dict) -> Rect:
    """Usable area of a Hyprland monitor in layout (logical) pixels, minus bars."""
    scale = float(mon.get("scale") or 1.0) or 1.0
    w, h = int(mon.get("width", 0)), int(mon.get("height", 0))
    if int(mon.get("transform", 0)) % 2 == 1:  # rotated 90 or 270 degrees
        w, h = h, w
    lw, lh = round(w / scale), round(h / scale)
    left, top, right, bottom = (list(mon.get("reserved") or [0, 0, 0, 0]) + [0, 0, 0, 0])[:4]
    x, y = int(mon.get("x", 0)), int(mon.get("y", 0))
    return x + int(left), y + int(top), lw - int(left) - int(right), lh - int(top) - int(bottom)


def parse_wmctrl_lpg(out: str) -> list[tuple[Window, Rect]]:
    """Parse ``wmctrl -l -p -G``: id desktop pid x y w h host title."""
    rows = []
    for line in out.splitlines():
        parts = line.split(None, 8)
        if len(parts) < 8:
            continue
        wid, desk, pid, x, y, w, h, _host = parts[:8]
        title = parts[8] if len(parts) > 8 else ""
        try:
            rect = (int(x), int(y), int(w), int(h))
            pid_i = int(pid)
        except ValueError:
            continue
        rows.append((Window(title=title, app="", pid=pid_i, id=wid, workspace=desk), rect))
    return rows


def parse_wmctrl_desktops(out: str) -> tuple[str, Rect | None]:
    """From ``wmctrl -d``: the current desktop number and its work area."""
    for line in out.splitlines():
        parts = line.split()
        if len(parts) > 1 and parts[1] == "*":
            m = re.search(r"WA:\s*(-?\d+),(-?\d+)\s+(\d+)x(\d+)", line)
            rect = (int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))) if m else None
            return parts[0], rect
    return "", None


def parse_net_wm_state(out: str) -> bool:
    """From ``xprop -id W _NET_WM_STATE``: True when the window is maximized both ways."""
    return "_NET_WM_STATE_MAXIMIZED_VERT" in (out or "") and "_NET_WM_STATE_MAXIMIZED_HORZ" in (out or "")


def parse_xrandr_monitors(out: str) -> list[Rect]:
    """From ``xrandr --listactivemonitors``: each monitor's rectangle."""
    rects = []
    for m in re.finditer(r"(\d+)/\d+x(\d+)/\d+\+(-?\d+)\+(-?\d+)", out):
        w, h, x, y = (int(v) for v in m.groups())
        rects.append((x, y, w, h))
    return rects


def parse_kdotool_geometry(out: str) -> Rect | None:
    pos = re.search(r"Position:\s*(-?[\d.]+),\s*(-?[\d.]+)", out)
    size = re.search(r"Geometry:\s*([\d.]+)x([\d.]+)", out)
    if not pos or not size:
        return None
    return (int(float(pos.group(1))), int(float(pos.group(2))),
            int(float(size.group(1))), int(float(size.group(2))))


def backend_name(platform: str, kind: str, wayland: bool) -> str:
    """Which backend fits this desktop; "" when none does."""
    if platform == "windows" or kind == "windows":
        return "windows"
    if kind == "hyprland":
        return "hyprland"
    if kind == "kde":
        return "kde" if wayland else "x11"
    if kind == "gnome":
        return "" if wayland else "x11"
    if kind == "x11":
        return "x11"
    return "x11" if not wayland and os.environ.get("DISPLAY") else ""


def _app_from_pid(pid: int) -> str:
    try:
        return Path(f"/proc/{pid}/comm").read_text().strip()
    except OSError:
        return ""


# -- the backends ---------------------------------------------------------------------
class Mover:
    name = "none"

    async def windows(self, everywhere: bool = False) -> list[Placed]:
        raise NotImplementedError

    async def active(self) -> Placed | None:
        raise NotImplementedError

    async def area_for(self, p: Placed | None) -> Rect:
        raise NotImplementedError

    async def move(self, p: Placed, rect: Rect) -> None:
        raise NotImplementedError

    async def restore(self, p: Placed) -> None:
        """Put a window back where it was when ``p`` was captured."""
        await self.move(p, p.rect)

    async def maximize(self, p: Placed) -> None:
        """Maximize a window (backends that can't just leave it where it is)."""


class HyprlandMover(Mover):
    name = "hyprland"

    async def _j(self, what: str):  # noqa: ANN202
        code, out, err = await run("hyprctl", "-j", what)
        if code != 0:
            raise Unsupported(f"hyprctl didn't answer: {err or out}")
        return json.loads(out or "null")

    async def _dispatch(self, *args: str) -> bool:
        code, out, _ = await run("hyprctl", "dispatch", *args)
        return code == 0 and out.strip().lower() in ("ok", "")

    def _placed(self, c: dict) -> Placed:
        ws = c.get("workspace") or {}
        at, size = c.get("at") or [0, 0], c.get("size") or [0, 0]
        return Placed(
            window=Window(title=c.get("title", ""), app=c.get("class", ""), pid=int(c.get("pid", 0) or 0),
                          id=c.get("address", ""), workspace=str(ws.get("id", ""))),
            rect=(int(at[0]), int(at[1]), int(size[0]), int(size[1])),
            floating=bool(c.get("floating")), workspace=str(ws.get("id", "")), monitor=str(c.get("monitor", "")),
            maximized=bool(c.get("fullscreen")),
        )

    async def _monitors(self) -> list[dict]:
        return list(await self._j("monitors") or [])

    async def windows(self, everywhere: bool = False) -> list[Placed]:
        clients = [c for c in (await self._j("clients") or []) if c.get("mapped", True) and not c.get("hidden")]
        placed = [self._placed(c) for c in clients]
        if everywhere:
            return [p for p in placed if not p.workspace.startswith("-")]  # skip special workspaces
        active = {str((m.get("activeWorkspace") or {}).get("id", "")) for m in await self._monitors()}
        return [p for p in placed if p.workspace in active]

    async def active(self) -> Placed | None:
        data = await self._j("activewindow")
        return self._placed(data) if data else None

    async def area_for(self, p: Placed | None) -> Rect:
        mons = await self._monitors()
        if not mons:
            raise Unsupported("Hyprland didn't list any monitors.")
        chosen = None
        if p is not None and p.monitor != "":
            chosen = next((m for m in mons if str(m.get("id")) == p.monitor), None)
        chosen = chosen or next((m for m in mons if m.get("focused")), mons[0])
        return hypr_work_area(chosen)

    async def _focused_workspace(self) -> str:
        for m in await self._monitors():
            if m.get("focused"):
                return str((m.get("activeWorkspace") or {}).get("id", ""))
        return ""

    async def move(self, p: Placed, rect: Rect) -> None:
        addr = f"address:{p.window.id}"
        here = await self._focused_workspace()
        if here and p.workspace and p.workspace != here:
            await self._dispatch("movetoworkspacesilent", f"{here},{addr}")
        if not p.floating and not p.extra.get("made_floating"):
            if not await self._dispatch("setfloating", addr):
                await self._dispatch("togglefloating", addr)
            p.extra["made_floating"] = True
        x, y, w, h = clamp_rect(rect)
        await self._dispatch("resizewindowpixel", f"exact {w} {h},{addr}")
        await self._dispatch("movewindowpixel", f"exact {x} {y},{addr}")

    async def restore(self, p: Placed) -> None:
        addr = f"address:{p.window.id}"
        x, y, w, h = p.rect
        if p.floating:
            await self._dispatch("resizewindowpixel", f"exact {w} {h},{addr}")
            await self._dispatch("movewindowpixel", f"exact {x} {y},{addr}")
        elif not await self._dispatch("settiled", addr):
            await self._dispatch("togglefloating", addr)
        here = await self._focused_workspace()
        if p.workspace and p.workspace != here:
            await self._dispatch("movetoworkspacesilent", f"{p.workspace},{addr}")


class X11Mover(Mover):
    name = "x11"

    async def _all(self) -> list[Placed]:
        code, out, err = await run("wmctrl", "-l", "-p", "-G")
        if code == 127:
            raise Unsupported("I need wmctrl to move windows here: install the wmctrl package.")
        if code != 0:
            raise Unsupported(f"wmctrl didn't answer: {err}")
        rows = []
        for win, rect in parse_wmctrl_lpg(out):
            if win.workspace == "-1":  # panels and docks
                continue
            win.app = _app_from_pid(win.pid)
            rows.append(Placed(window=win, rect=rect, workspace=win.workspace))

        async def state(p: Placed) -> None:
            code, out, _ = await run("xprop", "-id", p.window.id, "_NET_WM_STATE", timeout=3)
            if code == 0:
                p.maximized = parse_net_wm_state(out)

        # wmctrl -l doesn't say which windows are maximized; xprop does (skipped if missing).
        await asyncio.gather(*(state(p) for p in rows), return_exceptions=True)
        return rows

    async def windows(self, everywhere: bool = False) -> list[Placed]:
        rows = await self._all()
        if everywhere:
            return rows
        code, out, _ = await run("wmctrl", "-d")
        current, _ = parse_wmctrl_desktops(out) if code == 0 else ("", None)
        return [p for p in rows if not current or p.workspace == current]

    async def active(self) -> Placed | None:
        code, wid, _ = await run("xdotool", "getactivewindow")
        rows = await self._all()
        if code == 0 and wid.isdigit():
            for p in rows:
                if int(p.window.id, 16) == int(wid):
                    return p
        return None

    async def area_for(self, p: Placed | None) -> Rect:
        code, out, _ = await run("wmctrl", "-d")
        _, wa = parse_wmctrl_desktops(out) if code == 0 else ("", None)
        code, out, _ = await run("xrandr", "--listactivemonitors")
        mon = monitor_for(p.rect if p else None, parse_xrandr_monitors(out) if code == 0 else [])
        if mon and wa:
            return intersect(mon, wa) or mon
        if mon or wa:
            return mon or wa  # type: ignore[return-value]
        raise Unsupported("I couldn't work out the screen size.")

    async def move(self, p: Placed, rect: Rect) -> None:
        wid = p.window.id
        code, out, _ = await run("wmctrl", "-d")
        current, _ = parse_wmctrl_desktops(out) if code == 0 else ("", None)
        if current and p.workspace and p.workspace != current:
            await run("wmctrl", "-i", "-r", wid, "-t", current)
        await run("wmctrl", "-i", "-r", wid, "-b", "remove,maximized_vert,maximized_horz")
        x, y, w, h = clamp_rect(rect)
        code, _, err = await run("wmctrl", "-i", "-r", wid, "-e", f"0,{x},{y},{w},{h}")
        if code != 0:
            raise Unsupported(f"wmctrl couldn't move the window: {err}")

    async def restore(self, p: Placed) -> None:
        x, y, w, h = p.rect
        if not p.maximized:
            await run("wmctrl", "-i", "-r", p.window.id, "-b", "remove,maximized_vert,maximized_horz")
        await run("wmctrl", "-i", "-r", p.window.id, "-e", f"0,{x},{y},{w},{h}")
        if p.workspace:
            await run("wmctrl", "-i", "-r", p.window.id, "-t", p.workspace)
        if p.maximized:
            await self.maximize(p)

    async def maximize(self, p: Placed) -> None:
        await run("wmctrl", "-i", "-r", p.window.id, "-b", "add,maximized_vert,maximized_horz")


class KdeWaylandMover(Mover):
    """Best effort on Plasma Wayland with kdotool; the screen comes from XWayland's xrandr."""

    name = "kde"

    async def _one(self, wid: str) -> Placed | None:
        _, title, _ = await run("kdotool", "getwindowname", wid)
        _, cls, _ = await run("kdotool", "getwindowclassname", wid)
        code, geo, _ = await run("kdotool", "getwindowgeometry", wid)
        rect = parse_kdotool_geometry(geo) if code == 0 else None
        if rect is None:
            return None
        return Placed(window=Window(title=title, app=cls, id=wid), rect=rect)

    async def windows(self, everywhere: bool = False) -> list[Placed]:
        code, out, _ = await run("kdotool", "search", "--class", ".")
        if code == 127:
            raise Unsupported("On KDE Wayland I need kdotool to move windows; it's in the AUR as kdotool.")
        rows = []
        for wid in out.split():
            p = await self._one(wid)
            if p:
                rows.append(p)
        return rows

    async def active(self) -> Placed | None:
        code, wid, _ = await run("kdotool", "getactivewindow")
        return await self._one(wid.strip()) if code == 0 and wid.strip() else None

    async def area_for(self, p: Placed | None) -> Rect:
        code, out, _ = await run("xrandr", "--listactivemonitors")
        mon = monitor_for(p.rect if p else None, parse_xrandr_monitors(out) if code == 0 else [])
        if not mon:
            raise Unsupported("I couldn't read the screen size on KDE Wayland.")
        return mon

    async def move(self, p: Placed, rect: Rect) -> None:
        x, y, w, h = clamp_rect(rect)
        await run("kdotool", "windowstate", "--remove", "MAXIMIZED", p.window.id)
        code, _, err = await run("kdotool", "windowsize", p.window.id, str(w), str(h))
        code2, _, err2 = await run("kdotool", "windowmove", p.window.id, str(x), str(y))
        if code != 0 or code2 != 0:
            raise Unsupported(f"kdotool couldn't move the window: {err or err2}")


class WindowsMover(Mover):
    name = "windows"

    def __init__(self) -> None:
        import ctypes  # noqa: PLC0415
        from ctypes import wintypes  # noqa: PLC0415

        self.ct, self.wt = ctypes, wintypes
        self.user32 = ctypes.windll.user32  # type: ignore[attr-defined]

        class RECT(ctypes.Structure):
            _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                        ("right", wintypes.LONG), ("bottom", wintypes.LONG)]

        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", RECT), ("rcWork", RECT), ("dwFlags", wintypes.DWORD)]

        self.RECT, self.MONITORINFO = RECT, MONITORINFO

    def _rect(self, hwnd: int) -> Rect:
        r = self.RECT()
        self.user32.GetWindowRect(hwnd, self.ct.byref(r))
        return r.left, r.top, r.right - r.left, r.bottom - r.top

    def _frame_delta(self, hwnd: int) -> tuple[int, int, int, int]:
        """Invisible resize borders: how far the visible frame sits inside GetWindowRect."""
        try:
            dwm = self.ct.windll.dwmapi  # type: ignore[attr-defined]
            vis = self.RECT()
            if dwm.DwmGetWindowAttribute(hwnd, 9, self.ct.byref(vis), self.ct.sizeof(vis)) != 0:
                return 0, 0, 0, 0
            x, y, w, h = self._rect(hwnd)
            return vis.left - x, vis.top - y, (x + w) - vis.right, (y + h) - vis.bottom
        except Exception:  # noqa: BLE001
            return 0, 0, 0, 0

    def _placed(self, win: Window) -> Placed:
        hwnd = int(win.id)
        return Placed(window=win, rect=self._rect(hwnd), maximized=bool(self.user32.IsZoomed(hwnd)),
                      minimized=bool(self.user32.IsIconic(hwnd)))

    async def windows(self, everywhere: bool = False) -> list[Placed]:
        from ..desktop.windows import _all_windows  # noqa: PLC0415

        wins = await asyncio.to_thread(_all_windows)
        return [self._placed(w) for w in wins]

    async def active(self) -> Placed | None:
        from ..desktop.windows import _window  # noqa: PLC0415

        hwnd = self.user32.GetForegroundWindow()
        return self._placed(_window(hwnd)) if hwnd else None

    async def area_for(self, p: Placed | None) -> Rect:
        hwnd = int(p.window.id) if p else self.user32.GetForegroundWindow()
        if hwnd:
            mon = self.user32.MonitorFromWindow(hwnd, 2)  # MONITOR_DEFAULTTONEAREST
            info = self.MONITORINFO()
            info.cbSize = self.ct.sizeof(info)
            if mon and self.user32.GetMonitorInfoW(mon, self.ct.byref(info)):
                r = info.rcWork
                return r.left, r.top, r.right - r.left, r.bottom - r.top
        r = self.RECT()
        self.user32.SystemParametersInfoW(0x0030, 0, self.ct.byref(r), 0)  # SPI_GETWORKAREA
        return r.left, r.top, r.right - r.left, r.bottom - r.top

    def _set(self, hwnd: int, rect: Rect) -> None:
        if self.user32.IsZoomed(hwnd) or self.user32.IsIconic(hwnd):
            self.user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        dl, dt, dr, db = self._frame_delta(hwnd)
        x, y, w, h = clamp_rect(rect)
        flags = 0x0004 | 0x0010  # SWP_NOZORDER | SWP_NOACTIVATE
        self.user32.SetWindowPos(hwnd, None, x - dl, y - dt, w + dl + dr, h + dt + db, flags)

    async def move(self, p: Placed, rect: Rect) -> None:
        self._set(int(p.window.id), rect)

    async def restore(self, p: Placed) -> None:
        hwnd = int(p.window.id)
        flags = 0x0004 | 0x0010
        x, y, w, h = p.rect
        self.user32.SetWindowPos(hwnd, None, x, y, w, h, flags)
        if p.maximized:
            self.user32.ShowWindow(hwnd, 3)  # SW_MAXIMIZE
        elif p.minimized:
            self.user32.ShowWindow(hwnd, 6)  # SW_MINIMIZE

    async def maximize(self, p: Placed) -> None:
        self.user32.ShowWindow(int(p.window.id), 3)  # SW_MAXIMIZE


GNOME_WAYLAND = ("GNOME on Wayland doesn't let apps move other windows, so I can't arrange them here. "
                 "Super plus the left or right arrow snaps a window to half the screen.")


def make_mover(platform: str, kind: str, wayland: bool | None = None) -> Mover:
    """The backend for this desktop, or ``Unsupported`` with a spoken reason."""
    if wayland is None:
        wayland = bool(os.environ.get("WAYLAND_DISPLAY"))
    name = backend_name(platform, kind, wayland)
    if name == "windows":
        if not sys.platform.startswith("win"):
            raise Unsupported("The Windows window mover only runs on Windows.")
        return WindowsMover()
    if name == "hyprland":
        return HyprlandMover()
    if name == "kde":
        return KdeWaylandMover()
    if name == "x11":
        return X11Mover()
    if kind == "gnome":
        raise Unsupported(GNOME_WAYLAND)
    raise Unsupported("I don't know how to move windows on this desktop. It works on Hyprland, X11, "
                      "KDE and Windows.")


def current_kind(ctx) -> str:  # noqa: ANN001
    """Desktop kind from Rose's own desktop backend, else from the environment."""
    from ..desktop.extras import desktop_kind  # noqa: PLC0415

    name = getattr(getattr(ctx, "desktop", None), "name", "") or ""
    if name in ("hyprland", "x11", "gnome", "kde", "windows"):
        return name
    return desktop_kind()

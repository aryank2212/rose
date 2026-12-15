"""Windows desktop control through Windows' own APIs (no extra installs).

Windows, typing and media/volume keys use the Win32 API via ``ctypes``;
brightness uses Windows' WMI (laptop screens); screenshots use Pillow.
"""

from __future__ import annotations

import asyncio
import ctypes
import os
import sys
from ctypes import wintypes
from pathlib import Path

from .apps import find_app
from .base import Desktop, DesktopError, Window, clamp, find_window, run

if sys.platform.startswith("win"):
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
else:  # importable elsewhere for tests; nothing is called
    user32 = kernel32 = None

INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
WM_CLOSE = 0x0010
SW_RESTORE = 9
VK = {
    "volume_up": 0xAF, "volume_down": 0xAE, "volume_mute": 0xAD,
    "play_pause": 0xB3, "next": 0xB0, "previous": 0xB1, "stop": 0xB2,
    "menu": 0x12, "lwin": 0x5B, "control": 0x11, "left": 0x25, "right": 0x27,
}


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


def _send(inputs: list[INPUT]) -> None:
    arr = (INPUT * len(inputs))(*inputs)
    sent = user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))
    if sent != len(inputs):
        raise DesktopError("Windows blocked the key presses (is an admin window in front?).")


def _key(vk: int, up: bool = False) -> INPUT:
    return INPUT(type=INPUT_KEYBOARD, u=_INPUTUNION(ki=KEYBDINPUT(vk, 0, KEYEVENTF_KEYUP if up else 0, 0, 0)))


def tap(*vks: int) -> None:
    """Press keys together (a chord), then release them in reverse."""
    _send([_key(v) for v in vks] + [_key(v, up=True) for v in reversed(vks)])


def type_unicode(text: str) -> None:
    inputs: list[INPUT] = []
    for ch in text.replace("\n", "\r"):
        code = ord(ch)
        units = [code] if code <= 0xFFFF else [0xD800 + ((code - 0x10000) >> 10), 0xDC00 + ((code - 0x10000) & 0x3FF)]
        for unit in units:
            inputs.append(INPUT(type=INPUT_KEYBOARD, u=_INPUTUNION(ki=KEYBDINPUT(0, unit, KEYEVENTF_UNICODE, 0, 0))))
            inputs.append(INPUT(type=INPUT_KEYBOARD, u=_INPUTUNION(ki=KEYBDINPUT(0, unit, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, 0, 0))))
    for i in range(0, len(inputs), 200):
        _send(inputs[i:i + 200])


def _process_name(pid: int) -> str:
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(size.value)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return Path(buf.value).stem
        return ""
    finally:
        kernel32.CloseHandle(handle)


def _window(hwnd: int) -> Window:
    length = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return Window(title=buf.value, app=_process_name(pid.value), pid=pid.value, id=str(hwnd))


def _all_windows() -> list[Window]:
    found: list[Window] = []
    proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, _lparam):  # noqa: ANN001
        if user32.IsWindowVisible(hwnd) and user32.GetWindowTextLengthW(hwnd) > 0 and not user32.GetWindow(hwnd, 4):
            found.append(_window(hwnd))
        return True

    user32.EnumWindows(proto(cb), 0)
    return found


def _ps(script: str) -> tuple[str, ...]:
    return ("powershell", "-NoProfile", "-NonInteractive", "-Command", script)


class WindowsDesktop(Desktop):
    name = "windows"

    async def open_app(self, name: str) -> str:
        app = find_app(name)
        if app is None:
            raise DesktopError(f"I couldn't find an app called {name} in the Start menu.")
        os.startfile(app.launch[0])  # type: ignore[attr-defined]  # noqa: S606
        return f"Opening {app.name}."

    async def windows(self) -> list[Window]:
        return await asyncio.to_thread(_all_windows)

    async def active_window(self) -> Window | None:
        hwnd = user32.GetForegroundWindow()
        return _window(hwnd) if hwnd else None

    async def focus(self, name: str) -> str:
        w = find_window(await self.windows(), name)
        if not w:
            raise DesktopError(f"No open window matches {name}.")
        hwnd = int(w.id)
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
        tap(VK["menu"])  # lets Windows accept the focus change
        user32.SetForegroundWindow(hwnd)
        return f"Switched to {w.app or w.title}."

    async def close_window(self, name: str) -> str:
        w = find_window(await self.windows(), name)
        if not w:
            raise DesktopError(f"No open window matches {name}.")
        user32.PostMessageW(int(w.id), WM_CLOSE, 0, 0)
        return f"Closed {w.app or w.title}."

    async def set_volume(self, level: int | None = None, change: int | None = None) -> str:
        # Each volume key press moves Windows' volume by 2%.
        if level is not None:
            for _ in range(50):
                tap(VK["volume_down"])
            for _ in range(clamp(level) // 2):
                tap(VK["volume_up"])
            return f"Volume set to about {clamp(level)}%."
        if change:
            key = VK["volume_up"] if change > 0 else VK["volume_down"]
            for _ in range(max(1, abs(change) // 2)):
                tap(key)
            return "Volume turned up." if change > 0 else "Volume turned down."
        return "Say a level, like volume 40."

    async def toggle_mute(self) -> str:
        tap(VK["volume_mute"])
        return "Toggled mute."

    async def set_brightness(self, level: int | None = None, change: int | None = None) -> str:
        if level is None:
            code, out, _ = await run(*_ps("(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness).CurrentBrightness"))
            current = int(out.split()[0]) if code == 0 and out.split() and out.split()[0].isdigit() else None
            if change is None:
                return f"Brightness is {current}%." if current is not None else "I can't read the brightness."
            if current is None:
                raise DesktopError("This screen doesn't let Windows change brightness.")
            level = current + change
        level = clamp(level, 1, 100)
        code, _, err = await run(*_ps(
            f"(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods)"
            f" | Invoke-CimMethod -MethodName WmiSetBrightness -Arguments @{{Timeout=1;Brightness={level}}}"
        ), timeout=10)
        if code != 0:
            raise DesktopError("This screen doesn't let Windows change brightness (external monitors usually don't).")
        return f"Brightness is {level}%."

    async def media(self, action: str) -> str:
        vk = {"play_pause": VK["play_pause"], "play": VK["play_pause"], "pause": VK["play_pause"],
              "next": VK["next"], "previous": VK["previous"], "stop": VK["stop"]}.get(action)
        if vk is None:
            raise DesktopError(f"Unknown media action {action}.")
        tap(vk)
        return "Done."

    async def screenshot(self, path: Path) -> Path:
        from PIL import ImageGrab

        path.parent.mkdir(parents=True, exist_ok=True)
        img = await asyncio.to_thread(ImageGrab.grab, all_screens=True)
        img.save(path)
        return path

    async def type_text(self, text: str) -> str:
        await asyncio.to_thread(type_unicode, text)
        return "Typed."

    async def workspace(self, number: int) -> str:
        # Windows has no numbered desktops; move left/right instead.
        if number > 0:
            tap(VK["control"], VK["lwin"], VK["right"])
            return "Next desktop."
        tap(VK["control"], VK["lwin"], VK["left"])
        return "Previous desktop."

    async def lock(self) -> str:
        user32.LockWorkStation()
        return "Locked."

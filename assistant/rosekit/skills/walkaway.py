"""Walk-away lock: when your phone's Bluetooth goes out of range, the laptop locks.

Off until you pick your phone and switch it on. Linux reads
``bluetoothctl info <address>`` (and the signal strength from ``hcitool`` or
``btmgmt`` when you set a minimum); Windows asks PowerShell whether the paired
Bluetooth device is connected (best effort). The phone has to stay connected
to the laptop for this to work (for example through Bluetooth audio,
KDE Connect or Phone Link).

Rose only ever locks the laptop here. She never unlocks anything.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Any

from ..core import paths
from ..core.skills import Skill
from ..core.textio import JsonFile
from ..core.tools import tool
from ..desktop.base import run
from .intruder import screen_locked

log = logging.getLogger("rose.walkaway")

START_DELAY = 5.0
MAC_RE = re.compile(r"^[0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5}$")
_DEVICE_LINE = re.compile(r"^\s*Device\s+([0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5})\s*(.*)$")
# Windows Bluetooth device ids end in the address: ...&0&AABBCCDDEEFF_C00000000 or ..._AABBCCDDEEFF
_WIN_MAC = re.compile(r"(?:[&_\\])([0-9A-Fa-f]{12})(?:_[0-9A-Fa-f]+)?$")
# DEVPKEY_Device_IsConnected for Bluetooth devices.
_WIN_CONNECTED_KEY = "{83DA6326-97A6-4088-9453-A1923F573B29} 15"


# -- pure parsers -------------------------------------------------------------------------------
def normalize_mac(text: str) -> str:
    """AA:BB:CC:DD:EE:FF from any common spelling, or "" if it isn't an address."""
    raw = re.sub(r"[^0-9A-Fa-f]", "", text or "")
    if len(raw) != 12:
        return ""
    mac = ":".join(raw[i:i + 2] for i in range(0, 12, 2)).upper()
    return mac if MAC_RE.match(mac) else ""


def parse_bluetoothctl_devices(out: str) -> list[tuple[str, str]]:
    """``bluetoothctl devices`` -> [(MAC, name)], without duplicates."""
    seen, devices = set(), []
    for line in (out or "").splitlines():
        m = _DEVICE_LINE.match(line.replace("\x1b", ""))
        if m:
            mac = m.group(1).upper()
            if mac not in seen:
                seen.add(mac)
                devices.append((mac, m.group(2).strip() or mac))
    return devices


def parse_bluetoothctl_info(out: str) -> dict[str, Any]:
    """``bluetoothctl info`` -> {"known", "connected", "rssi", "name"}."""
    info: dict[str, Any] = {"known": False, "connected": None, "rssi": None, "name": ""}
    text = out or ""
    if re.search(r"Device [0-9A-Fa-f:]{17}", text) and "not available" not in text.lower():
        info["known"] = True
    m = re.search(r"Connected:\s*(yes|no)", text, re.IGNORECASE)
    if m:
        info["connected"] = m.group(1).lower() == "yes"
        info["known"] = True
    info["rssi"] = parse_rssi(text)
    m = re.search(r"^\s*Name:\s*(.+)$", text, re.MULTILINE)
    if m:
        info["name"] = m.group(1).strip()
    return info


def parse_rssi(text: str) -> int | None:
    """Signal strength from bluetoothctl, hcitool or btmgmt output."""
    t = text or ""
    m = re.search(r"RSSI:\s*0x[0-9a-fA-F]+\s*\((-?\d+)\)", t)  # bluetoothctl: RSSI: 0xffffffc4 (-60)
    if not m:
        m = re.search(r"RSSI(?: return value)?:?\s*(-?\d+)", t)  # bluetoothctl / hcitool / btmgmt
    return int(m.group(1)) if m else None


def phone_present(connected: bool | None, rssi: int | None, min_rssi: int = 0) -> bool | None:
    """True if the phone is near, False if gone, None if we can't tell."""
    if connected is None:
        return None
    if not connected:
        return False
    if min_rssi and rssi is not None and rssi < min_rssi:
        return False
    return True


def parse_windows_bt(out: str) -> bool | None:
    """Lines like ``Status=OK;Connected=True`` from the PowerShell check."""
    connected: list[bool] = []
    statuses: list[str] = []
    for line in (out or "").splitlines():
        m = re.search(r"Connected=(True|False)", line, re.IGNORECASE)
        if m:
            connected.append(m.group(1).lower() == "true")
        m = re.search(r"Status=(\w+)", line)
        if m:
            statuses.append(m.group(1).upper())
    if connected:
        return any(connected)
    if statuses:
        return "OK" in statuses
    return None


def parse_windows_devices(out: str) -> list[tuple[str, str]]:
    """``FriendlyName|InstanceId`` lines -> [(MAC, name)] for devices with an address."""
    seen, devices = set(), []
    for line in (out or "").splitlines():
        if "|" not in line:
            continue
        name, _, inst = line.partition("|")
        m = _WIN_MAC.search(inst.strip())
        if not m:
            continue
        mac = normalize_mac(m.group(1))
        if mac and mac not in seen and mac != "00:00:00:00:00:00":
            seen.add(mac)
            devices.append((mac, name.strip() or mac))
    return devices


def pick_device(devices: list[tuple[str, str]], choice: str) -> tuple[str, str] | None:
    """Match a spoken choice (a number, part of a name, or an address) to one device."""
    c = (choice or "").strip()
    if not c:
        return None
    mac = normalize_mac(c)
    if mac:
        return next((d for d in devices if d[0] == mac), None)
    words = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
             "nine": 9, "ten": 10, "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5}
    key = c.lower().removeprefix("number ").strip()
    n = int(key) if key.isdigit() else words.get(key)
    if n is not None:
        return devices[n - 1] if 1 <= n <= len(devices) else None
    hits = [d for d in devices if key in d[1].lower()]
    if len(hits) == 1:
        return hits[0]
    exact = [d for d in hits if d[1].lower() == key]
    return exact[0] if len(exact) == 1 else None


class AwayTracker:
    """Decides when to lock: only after the phone has been seen, then missing
    for the whole grace period, and only once per walk-away."""

    def __init__(self, grace: float) -> None:
        self.grace = grace
        self.seen_once = False
        self.missing_since: float | None = None
        self.locked = False

    def reset(self) -> None:
        self.seen_once = False
        self.missing_since = None
        self.locked = False

    def update(self, present: bool | None, now: float) -> bool:
        if present is None:
            return False
        if present:
            self.seen_once = True
            self.missing_since = None
            self.locked = False
            return False
        if not self.seen_once or self.locked:
            return False
        if self.missing_since is None:
            self.missing_since = now
        if now - self.missing_since >= self.grace:
            self.locked = True
            return True
        return False


class Walkaway(Skill):
    name = "walkaway"
    description = "Locks the laptop when your phone walks away with you."

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.task: asyncio.Task | None = None
        self.tracker = AwayTracker(20)
        self.last_present: bool | None = None
        self.last_note = ""
        self.last_lock = 0.0
        self.store = JsonFile(paths.data_dir() / "walkaway.json", {})

    # -- settings (saved in settings.toml when possible, else in Rose's data folder) -----
    def _get(self, key: str) -> Any:
        override = self.store.load()
        if isinstance(override, dict) and key in override:
            return override[key]
        return self.ctx.settings.get("walkaway", key)

    def _put(self, **values: Any) -> None:
        s = self.ctx.settings
        try:
            s.reload()  # don't overwrite changes you just made in the settings window
            for k, v in values.items():
                s.set("walkaway", k, v)
            s.save()
            override = self.store.load()
            if isinstance(override, dict) and any(k in override for k in values):
                for k in values:
                    override.pop(k, None)
                self.store.save(override)
        except Exception as exc:  # noqa: BLE001 - fall back to Rose's own data folder
            log.warning("Couldn't save walk-away settings (%s); keeping them in the data folder", exc)
            override = self.store.load()
            if not isinstance(override, dict):
                override = {}
            override.update(values)
            self.store.save(override)

    def _mac(self) -> str:
        return normalize_mac(str(self._get("phone_mac") or ""))

    def _active(self) -> bool:
        return bool(self._get("on")) and bool(self._mac())

    # -- lifecycle --------------------------------------------------------------------------
    async def start(self) -> None:
        self.task = self.ctx.task(self._watch())

    async def stop(self) -> None:
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            self.task = None

    async def _watch(self) -> None:
        await asyncio.sleep(START_DELAY)
        while True:
            every = max(2, int(self.ctx.settings.get("walkaway", "poll_seconds") or 5))
            try:
                if self._active():
                    await self.check_once(time.monotonic())
                else:
                    self.tracker.reset()
                await self.refresh_away()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                log.exception("Walk-away check failed")
            await asyncio.sleep(every)

    async def check_once(self, now: float) -> bool:
        """One look for the phone. Returns True if it locked the laptop."""
        self.tracker.grace = max(0, int(self.ctx.settings.get("walkaway", "grace_seconds")))
        present = await self.phone_present(self._mac())
        self.last_present = present
        if not self.tracker.update(present, now):
            return False
        desktop = self.ctx.desktop
        if desktop is None:
            self.last_note = "I couldn't lock the laptop: no desktop connection."
            return False
        result = await desktop.lock()
        self.last_lock = time.time()
        self.ctx.activity.record("walkaway", "Locked the laptop because your phone went out of range",
                                 result=result)
        return True

    async def refresh_away(self) -> bool:
        """Tell other skills (phone forwarding, intruder alerts) whether you're away:
        your phone walked off, or the screen is locked. False again once you're back."""
        away = self._active() and self.tracker.locked
        if not away and self.ctx.settings.get("phone", "telegram_enabled"):
            # Only the phone forwarding needs the lock state, so only look when it's on.
            away = await screen_locked(self.ctx) is True
        self.ctx.extras["away"] = away
        return away

    # -- reading Bluetooth ------------------------------------------------------------------
    async def phone_present(self, mac: str) -> bool | None:
        if not mac:
            return None
        min_rssi = int(self.ctx.settings.get("walkaway", "min_rssi") or 0)
        if self.ctx.platform == "windows":
            return await self._present_windows(mac)
        code, out, err = await run("bluetoothctl", "info", mac, timeout=6)
        if code == 127:
            self.last_note = "I need bluetoothctl (the bluez-utils package) for the walk-away lock."
            return None
        info = parse_bluetoothctl_info(out)
        if not info["known"]:
            self.last_note = "Bluetooth didn't answer; is it switched on?"
            return None
        self.last_note = ""
        rssi = info["rssi"]
        if min_rssi and info["connected"] and rssi is None:
            rssi = await self._rssi_linux(mac)
        return phone_present(info["connected"], rssi, min_rssi)

    async def _rssi_linux(self, mac: str) -> int | None:
        code, out, _ = await run("hcitool", "rssi", mac, timeout=4)
        if code == 0:
            r = parse_rssi(out)
            if r is not None:
                return r
        code, out, _ = await run("btmgmt", "conn-info", mac, timeout=4)
        return parse_rssi(out) if code == 0 else None

    async def _present_windows(self, mac: str) -> bool | None:
        plain = mac.replace(":", "")  # only hex digits reach PowerShell (checked by normalize_mac)
        script = (
            "$d = Get-PnpDevice -Class Bluetooth -ErrorAction SilentlyContinue | "
            f"Where-Object {{ $_.InstanceId -like '*{plain}*' }}; "
            "foreach ($x in $d) { $c = (Get-PnpDeviceProperty -InstanceId $x.InstanceId "
            f"-KeyName '{_WIN_CONNECTED_KEY}' -ErrorAction SilentlyContinue).Data; "
            "Write-Output ('Status=' + $x.Status + ';Connected=' + $c) }"
        )
        code, out, _ = await run("powershell", "-NoProfile", "-Command", script, timeout=15)
        if code == 127:
            self.last_note = "PowerShell isn't available, so I can't see Bluetooth devices."
            return None
        return parse_windows_bt(out)

    async def paired_devices(self) -> list[tuple[str, str]]:
        if self.ctx.platform == "windows":
            code, out, _ = await run(
                "powershell", "-NoProfile", "-Command",
                "Get-PnpDevice -Class Bluetooth -ErrorAction SilentlyContinue | "
                "ForEach-Object { $_.FriendlyName + '|' + $_.InstanceId }", timeout=15)
            return parse_windows_devices(out) if code == 0 else []
        code, out, _ = await run("bluetoothctl", "devices", timeout=6)
        if code == 127:
            self.last_note = "I need bluetoothctl (the bluez-utils package) for the walk-away lock."
        return parse_bluetoothctl_devices(out) if code == 0 else []

    def _phone_name(self) -> str:
        override = self.store.load()
        name = override.get("phone_name", "") if isinstance(override, dict) else ""
        return name or "your phone"

    # -- tools ------------------------------------------------------------------------------
    @tool("walkaway_pick_phone", "List the laptop's paired Bluetooth devices, or, given a choice (a number from "
          "the list, part of a name, or an address), save that device as the owner's phone for the walk-away lock.",
          {"choice": {"type": "string", "description": "Which device is the phone. Leave empty to list them."}})
    async def walkaway_pick_phone(self, choice: str = "") -> str:
        devices = await self.paired_devices()
        if not devices:
            return (self.last_note or "I don't see any paired Bluetooth devices. Pair your phone with the laptop "
                    "first.")
        if not choice.strip():
            listed = "; ".join(f"{i}, {name}" for i, (_, name) in enumerate(devices[:8], 1))
            return f"I see: {listed}. Tell me which one is your phone."
        hit = pick_device(devices, choice)
        if hit is None:
            return "I couldn't tell which device you meant. Say its number from the list."
        mac, name = hit
        self._put(phone_mac=mac)
        store = self.store.load()
        store = store if isinstance(store, dict) else {}
        store["phone_name"] = name
        self.store.save(store)
        self.tracker.reset()
        if self._get("on"):
            return f"Saved {name} as your phone. The walk-away lock now follows it."
        return f"Saved {name} as your phone. Say walk-away lock on when you want it to lock the laptop."

    @tool("walkaway_on", "Switch on the walk-away lock: the laptop locks when the owner's phone leaves Bluetooth "
          "range.")
    async def walkaway_on(self) -> str:
        if not self._mac():
            return "First tell me which device is your phone: ask me to pick your phone for the walk-away lock."
        self._put(on=True)
        self.tracker.reset()
        grace = int(self.ctx.settings.get("walkaway", "grace_seconds"))
        return (f"Walk-away lock is on. When {self._phone_name()} has been gone for {grace} seconds, "
                "I'll lock the laptop.")

    @tool("walkaway_off", "Switch off the walk-away lock.")
    async def walkaway_off(self) -> str:
        self._put(on=False)
        self.tracker.reset()
        return "Walk-away lock is off."

    @tool("walkaway_status", "Say whether the walk-away lock is on and whether the owner's phone is in range.")
    async def walkaway_status(self) -> str:
        if not self._mac():
            return "The walk-away lock is off, and no phone is picked yet."
        phone = self._phone_name()
        if not self._get("on"):
            return f"The walk-away lock is off. It's set to follow {phone}."
        present = await self.phone_present(self._mac())
        if present is True:
            where = f"{phone} is in range."
        elif present is False:
            where = f"{phone} isn't connected right now."
        else:
            where = self.last_note or f"I can't tell where {phone} is right now."
        msg = f"The walk-away lock is on. {where}"
        if present is False and not self.tracker.seen_once:
            msg += " I'll start guarding once it connects."
        return msg

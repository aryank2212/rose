"""Walk-away lock: Bluetooth parsers, the lock decision and saving the phone."""

from __future__ import annotations

import pytest

from conftest import FakeDesktop
from rosekit.core.context import Context
from rosekit.core.settings import Settings
from rosekit.skills import walkaway as mod
from rosekit.skills.walkaway import (
    AwayTracker, Walkaway, normalize_mac, parse_bluetoothctl_devices, parse_bluetoothctl_info, parse_rssi,
    parse_windows_bt, parse_windows_devices, phone_present, pick_device,
)

INFO_CONNECTED = """Device 11:22:33:44:55:66 (public)
\tName: Pixel 8
\tAlias: Pixel 8
\tPaired: yes
\tTrusted: yes
\tConnected: yes
\tRSSI: 0xffffffc4 (-60)
"""
INFO_GONE = """Device 11:22:33:44:55:66 (public)
\tName: Pixel 8
\tConnected: no
"""
DEVICES = """Device 11:22:33:44:55:66 Pixel 8
Device AA:BB:CC:DD:EE:FF Buds Pro
Device aa:bb:cc:dd:ee:ff Buds Pro
"""


def test_linux_parsers():
    info = parse_bluetoothctl_info(INFO_CONNECTED)
    assert info == {"known": True, "connected": True, "rssi": -60, "name": "Pixel 8"}
    assert parse_bluetoothctl_info(INFO_GONE)["connected"] is False
    assert parse_bluetoothctl_info("Device 11:22:33:44:55:66 not available")["known"] is False
    assert parse_bluetoothctl_devices(DEVICES) == [("11:22:33:44:55:66", "Pixel 8"), ("AA:BB:CC:DD:EE:FF", "Buds Pro")]
    assert parse_rssi("RSSI return value: -5") == -5
    assert parse_rssi("Connection Information for 11:22:33:44:55:66\n\tRSSI -71\tTX power 4") == -71
    assert parse_rssi("nothing") is None


def test_presence_rules():
    assert phone_present(True, None) is True
    assert phone_present(False, -40) is False
    assert phone_present(None, None) is None
    assert phone_present(True, -90, min_rssi=-80) is False
    assert phone_present(True, -70, min_rssi=-80) is True


def test_windows_parsers():
    assert parse_windows_bt("Status=OK;Connected=True") is True
    assert parse_windows_bt("Status=OK;Connected=False\nStatus=OK;Connected=False") is False
    assert parse_windows_bt("Status=Unknown;Connected=") is False
    assert parse_windows_bt("") is None
    out = ("Pixel 8|BTHENUM\\{0000111F-0000-1000-8000-00805F9B34FB}_LOCALMFG&0002\\7&2A1B&0&112233445566_C00000000\n"
           "Pixel 8|BTHENUM\\DEV_112233445566\\8&123&0&BLUETOOTHDEVICE_112233445566\n"
           "Intel Wireless Bluetooth|USB\\VID_8087&PID_0026\\5&1\n")
    assert parse_windows_devices(out) == [("11:22:33:44:55:66", "Pixel 8")]


def test_mac_and_pick():
    assert normalize_mac("aa-bb-cc-dd-ee-ff") == "AA:BB:CC:DD:EE:FF"
    assert normalize_mac("not a mac") == ""
    devices = parse_bluetoothctl_devices(DEVICES)
    assert pick_device(devices, "1")[1] == "Pixel 8"
    assert pick_device(devices, "second")[1] == "Buds Pro"
    assert pick_device(devices, "pixel")[0] == "11:22:33:44:55:66"
    assert pick_device(devices, "aa:bb:cc:dd:ee:ff")[1] == "Buds Pro"
    assert pick_device(devices, "9") is None
    assert pick_device(devices, "") is None


def test_tracker_locks_once_after_grace():
    t = AwayTracker(grace=20)
    assert not t.update(False, 0)  # never seen: no lock
    assert not t.update(True, 1)
    assert not t.update(False, 10)
    assert not t.update(None, 25)  # unknown changes nothing
    assert not t.update(False, 29)
    assert t.update(False, 30)  # 20 s gone
    assert not t.update(False, 60)  # only once per walk-away
    assert not t.update(True, 70)
    assert not t.update(False, 80)
    assert t.update(False, 100)


class LockDesktop(FakeDesktop):
    def __init__(self):
        super().__init__()
        self.locks = 0

    async def lock(self):
        self.locks += 1
        return "Locked."


@pytest.fixture
def ctx():
    c = Context(settings=Settings.load())
    c.desktop = LockDesktop()
    c.platform = "linux"
    return c


async def test_check_once_locks_after_phone_leaves(ctx, monkeypatch):
    answers = [INFO_CONNECTED, INFO_GONE, INFO_GONE]

    async def fake_run(*cmd, timeout=5.0, input_text=None):
        assert cmd[:2] == ("bluetoothctl", "info")
        return 0, answers.pop(0), ""

    monkeypatch.setattr(mod, "run", fake_run)
    skill = Walkaway(ctx)
    skill._put(phone_mac="11:22:33:44:55:66", on=True)
    assert not await skill.check_once(0)
    assert not await skill.check_once(5)
    assert await skill.check_once(30)
    assert ctx.desktop.locks == 1


async def test_pick_phone_saves_to_settings_and_on_off(ctx, monkeypatch):
    async def fake_run(*cmd, timeout=5.0, input_text=None):
        if cmd[:2] == ("bluetoothctl", "devices"):
            return 0, DEVICES, ""
        return 0, INFO_CONNECTED, ""

    monkeypatch.setattr(mod, "run", fake_run)
    skill = Walkaway(ctx)
    assert "pick your phone" in await skill.walkaway_on()
    listing = await skill.walkaway_pick_phone()
    assert "1, Pixel 8" in listing and "2, Buds Pro" in listing
    assert "Saved Pixel 8" in await skill.walkaway_pick_phone("pixel")
    assert ctx.settings.get("walkaway", "phone_mac") == "11:22:33:44:55:66"
    assert "phone_mac = \"11:22:33:44:55:66\"" in ctx.settings.path.read_text()
    assert "is on" in await skill.walkaway_on()
    assert "in range" in await skill.walkaway_status()
    assert "off" in await skill.walkaway_off()
    assert ctx.settings.get("walkaway", "on") is False


async def test_put_falls_back_to_data_file(ctx, monkeypatch):
    def broken_save(*a, **k):
        raise OSError("read-only")

    monkeypatch.setattr(ctx.settings, "save", broken_save)
    skill = Walkaway(ctx)
    skill._put(phone_mac="11:22:33:44:55:66")
    assert skill._mac() == "11:22:33:44:55:66"
    assert skill.store.load()["phone_mac"] == "11:22:33:44:55:66"


async def test_status_when_off(ctx):
    skill = Walkaway(ctx)
    assert "no phone is picked" in await skill.walkaway_status()

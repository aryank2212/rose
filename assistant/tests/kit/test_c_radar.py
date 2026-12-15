"""Network radar: neighbour-table parsers, vendors, and new-device notices."""

from __future__ import annotations

from rosekit.core.context import Context
from rosekit.core.settings import Settings
from rosekit.skills import network_radar as nr

IP_NEIGH = """\
192.168.1.1 dev wlan0 lladdr 50:C7:BF:11:22:33 REACHABLE
192.168.1.23 dev wlan0 lladdr b8:27:eb:aa:bb:cc STALE
fe80::1 dev wlan0 lladdr 50:c7:bf:11:22:33 router STALE
192.168.1.40 dev wlan0  FAILED
192.168.1.41 dev wlan0 lladdr 3a:11:22:33:44:55 DELAY
172.17.0.2 dev docker0 lladdr 02:42:ac:11:00:02 STALE
192.168.1.255 dev wlan0 lladdr ff:ff:ff:ff:ff:ff PERMANENT
"""

ARP_A = """\

Interface: 192.168.1.10 --- 0xb
  Internet Address      Physical Address      Type
  192.168.1.1           50-c7-bf-11-22-33     dynamic
  192.168.1.23          b8-27-eb-aa-bb-cc     dynamic
  192.168.1.255         ff-ff-ff-ff-ff-ff     static
  224.0.0.22            01-00-5e-00-00-16     static
  239.255.255.250       01-00-5e-7f-ff-fa     static
"""


def test_parse_ip_neigh():
    devs = nr.parse_ip_neigh(IP_NEIGH)
    macs = [d["mac"] for d in devs]
    assert macs == ["50:c7:bf:11:22:33", "b8:27:eb:aa:bb:cc", "3a:11:22:33:44:55"]
    assert devs[0]["ips"] == ["192.168.1.1", "fe80::1"]


def test_parse_arp_a():
    devs = nr.parse_arp_a(ARP_A)
    assert [(d["mac"], d["ips"][0]) for d in devs] == [("50:c7:bf:11:22:33", "192.168.1.1"),
                                                       ("b8:27:eb:aa:bb:cc", "192.168.1.23")]


def test_vendor_and_mac_kinds():
    assert nr.vendor_of("B8-27-EB-00-00-01") == "Raspberry Pi"
    assert "private" in nr.vendor_of("3a:11:22:33:44:55")
    assert nr.vendor_of("00:11:22:33:44:55") == ""
    assert not nr.is_device_mac("01:00:5e:00:00:16")
    assert nr.norm_mac("a-b-c-d-e-f") == "0a:0b:0c:0d:0e:0f"


def test_sweep_targets():
    t = nr.sweep_targets("192.168.1.10/24")
    assert len(t) == 253 and "192.168.1.10" not in t and t[0] == "192.168.1.1"
    assert len(nr.sweep_targets("10.0.0.5/16")) == 253  # capped to its /24
    assert nr.sweep_targets("8.8.8.8/24") == []  # never sweep a public network
    assert nr.parse_own_addresses("2: wlan0    inet 192.168.1.10/24 brd 192.168.1.255 scope global") == \
        ["192.168.1.10/24"]


def test_find_device_and_clean_name():
    devs = nr.parse_ip_neigh(IP_NEIGH)
    known = {"b8:27:eb:aa:bb:cc": {"name": "Pi"}}
    assert nr.find_device(devs, known, "2") == "b8:27:eb:aa:bb:cc"
    assert nr.find_device(devs, known, "number 1") == "50:c7:bf:11:22:33"
    assert nr.find_device(devs, known, "pi") == "b8:27:eb:aa:bb:cc"
    assert nr.find_device(devs, known, "50-C7-BF-11-22-33") == "50:c7:bf:11:22:33"
    assert nr.find_device(devs, known, "fridge") is None
    assert nr.clean_name("  Living <room> TV!!  ") == "Living room TV"


async def test_new_device_notice_after_first_scan(monkeypatch):
    ctx = Context(settings=Settings.load())
    ctx.platform = "linux"
    tables = [IP_NEIGH, IP_NEIGH + "192.168.1.77 dev wlan0 lladdr dc:a6:32:01:02:03 REACHABLE\n"]
    calls = []

    async def fake_run(*cmd, timeout=5.0, input_text=None):
        calls.append(cmd)
        return 0, tables.pop(0), ""

    monkeypatch.setattr(nr, "run", fake_run)
    notices = []

    async def grab(e):
        notices.append(e["text"])

    ctx.bus.on("notice", grab)
    radar = nr.NetworkRadar(ctx)
    await radar.scan(announce=True)  # first scan only learns
    assert notices == []
    await radar.scan(announce=True)
    assert notices == ["A new device joined the Wi-Fi: Raspberry Pi."]
    assert all(c[0] == "ip" for c in calls)  # no ping or nmap by default


async def test_name_list_and_forget(monkeypatch):
    ctx = Context(settings=Settings.load())
    ctx.platform = "windows"

    async def fake_run(*cmd, timeout=5.0, input_text=None):
        assert cmd == ("arp", "-a")
        return 0, ARP_A, ""

    monkeypatch.setattr(nr, "run", fake_run)
    radar = nr.NetworkRadar(ctx)
    said = await radar.network_devices()
    assert "2 devices" in said
    assert "living room Pi" in await radar.name_device("2", "living room Pi")
    said = await radar.network_devices()
    assert "living room Pi" in said and "1 with names" in said
    assert "Forgot living room Pi" in await radar.forget_device("living room Pi")
    assert "don't have" in await radar.forget_device("aa:aa:aa:aa:aa:aa")

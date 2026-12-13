"""Network radar: who is on the Wi-Fi.

Rose reads this computer's neighbour table (``ip neigh`` on Linux,
``arp -a`` on Windows), which lists devices it has recently talked to on the
local network. She remembers the devices she has seen, lets you give them
nicknames, and tells you when a device she has never seen joins.

It only looks. By default nothing is sent on the network: no nmap and no
ping sweep. With ``radar.active_sweep`` on (Linux only) she first pings the
local /24 once, a few at a time, so quiet devices show up too.
"""

from __future__ import annotations

import asyncio
import ipaddress
import re
import time

from ..core import paths
from ..core.skills import Skill
from ..core.textio import JsonFile
from ..core.tools import tool
from ..desktop.base import run

# A tiny sample of well-known vendor prefixes (first three bytes of a MAC).
# It is not a full vendor list; unknown prefixes are simply left unnamed.
OUI = {
    "b8:27:eb": "Raspberry Pi", "dc:a6:32": "Raspberry Pi", "e4:5f:01": "Raspberry Pi",
    "24:0a:c4": "Espressif (smart home gadget)", "30:ae:a4": "Espressif (smart home gadget)",
    "00:50:56": "VMware virtual machine", "00:0c:29": "VMware virtual machine",
    "08:00:27": "VirtualBox virtual machine", "52:54:00": "QEMU or KVM virtual machine",
    "00:15:5d": "Microsoft Hyper-V", "00:00:0c": "Cisco", "00:e0:fc": "Huawei",
    "00:03:93": "Apple", "54:60:09": "Google", "44:65:0d": "Amazon", "50:c7:bf": "TP-Link",
    "24:a4:3c": "Ubiquiti", "00:0e:58": "Sonos",
}

_MAC = re.compile(r"^([0-9a-f]{1,2}[:-]){5}[0-9a-f]{1,2}$", re.I)


# -- pure helpers -------------------------------------------------------------------------------
def norm_mac(mac: str) -> str:
    """aa-BB-c-... -> aa:bb:0c:..."""
    parts = re.split(r"[:-]", mac.strip().lower())
    return ":".join(p.zfill(2) for p in parts)


def is_device_mac(mac: str) -> bool:
    """False for broadcast, multicast and all-zero addresses (not real devices)."""
    if not _MAC.match(mac):
        return False
    mac = norm_mac(mac)
    if mac in ("ff:ff:ff:ff:ff:ff", "00:00:00:00:00:00"):
        return False
    return not (int(mac[:2], 16) & 1)


def is_private_mac(mac: str) -> bool:
    """Locally administered: phones and laptops use these as private Wi-Fi addresses."""
    return bool(int(norm_mac(mac)[:2], 16) & 2)


def vendor_of(mac: str) -> str:
    mac = norm_mac(mac)
    if mac[:8] in OUI:
        return OUI[mac[:8]]
    if is_private_mac(mac):
        return "a device using a private Wi-Fi address"
    return ""


def _merge(found: dict[str, dict], mac: str, ip: str, iface: str = "") -> None:
    entry = found.setdefault(mac, {"mac": mac, "ips": [], "iface": iface})
    if ip and ip not in entry["ips"]:
        entry["ips"].append(ip)
    entry["ips"].sort(key=lambda a: (":" in a, a))  # IPv4 first


def parse_ip_neigh(text: str) -> list[dict]:
    """Devices from Linux ``ip neigh``. Entries without a MAC (FAILED, INCOMPLETE) are skipped."""
    found: dict[str, dict] = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 4 or "lladdr" not in parts:
            continue
        state = parts[-1].upper()
        if state in ("FAILED", "INCOMPLETE", "NOARP"):
            continue
        mac = parts[parts.index("lladdr") + 1]
        if not is_device_mac(mac):
            continue
        iface = parts[parts.index("dev") + 1] if "dev" in parts else ""
        if iface.startswith(("docker", "br-", "veth", "virbr")):
            continue
        _merge(found, norm_mac(mac), parts[0], iface)
    return list(found.values())


def parse_arp_a(text: str) -> list[dict]:
    """Devices from Windows ``arp -a``. Static entries are broadcast and multicast, so skipped."""
    found: dict[str, dict] = {}
    iface = ""
    for line in text.splitlines():
        m = re.match(r"\s*Interface:\s*(\S+)", line, re.I)
        if m:
            iface = m.group(1)
            continue
        parts = line.split()
        if len(parts) < 3 or not _MAC.match(parts[1]):
            continue
        if parts[2].lower() != "dynamic" or not is_device_mac(parts[1]):
            continue
        _merge(found, norm_mac(parts[1]), parts[0], iface)
    return list(found.values())


def sweep_targets(ip_cidr: str) -> list[str]:
    """Every other host in the /24 of this computer's address (or its smaller network)."""
    try:
        iface = ipaddress.ip_interface(ip_cidr)
    except ValueError:
        return []
    if iface.version != 4 or iface.ip.is_loopback or not iface.ip.is_private:
        return []
    net = iface.network if iface.network.prefixlen >= 24 else ipaddress.ip_network(f"{iface.ip}/24", strict=False)
    return [str(h) for h in net.hosts() if h != iface.ip]


def parse_own_addresses(text: str) -> list[str]:
    """``ip -o -4 addr show scope global`` -> ["192.168.1.10/24", ...]"""
    return re.findall(r"\binet (\d+\.\d+\.\d+\.\d+/\d+)", text)


def find_device(devices: list[dict], known: dict[str, dict], which: str) -> str | None:
    """A MAC from a list number ("2", "number 2"), a MAC, or a nickname."""
    w = which.strip().lower()
    m = re.fullmatch(r"(?:number\s*|#)?(\d{1,3})", w)
    if m and 0 < int(m.group(1)) <= len(devices):
        return devices[int(m.group(1)) - 1]["mac"]
    if _MAC.match(w):
        return norm_mac(w)
    for mac, info in known.items():
        if w and info.get("name", "").lower() == w:
            return mac
    return None


def clean_name(name: str) -> str:
    name = re.sub(r"[^\w .'-]", "", name, flags=re.UNICODE).strip()
    return re.sub(r"\s+", " ", name)[:40]


def label(device: dict, known: dict[str, dict]) -> str:
    info = known.get(device["mac"], {})
    if info.get("name"):
        return info["name"]
    vendor = vendor_of(device["mac"])
    return vendor or device["mac"]


# -- the skill ----------------------------------------------------------------------------------
class NetworkRadar(Skill):
    name = "network_radar"
    description = "Lists devices on the Wi-Fi and tells you when a new one joins. Read-only."
    platforms = ("linux", "windows")

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.store = JsonFile(paths.data_dir() / "network_radar" / "devices.json", {"seeded": False, "devices": {}})
        self.last: list[dict] = []
        self.task: asyncio.Task | None = None

    def _cfg(self, key: str):  # noqa: ANN202
        return self.ctx.settings.get("radar", key)

    async def start(self) -> None:
        self.task = asyncio.get_running_loop().create_task(self._watch())

    async def stop(self) -> None:
        if self.task:
            self.task.cancel()

    async def _watch(self) -> None:
        await asyncio.sleep(20)
        while True:
            try:
                if self._cfg("watch"):
                    await self.scan(announce=True)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - a failed scan is retried next round
                pass
            await asyncio.sleep(max(1, int(self._cfg("minutes"))) * 60)

    # -- reading the table ----------------------------------------------------------------------
    async def read_table(self) -> list[dict]:
        if self.ctx.platform == "windows":
            code, out, err = await run("arp", "-a", timeout=10)
            if code != 0:
                raise RuntimeError(err or "arp didn't work.")
            return parse_arp_a(out)
        if self._cfg("active_sweep"):
            await self.sweep()
        code, out, err = await run("ip", "neigh", "show", timeout=10)
        if code != 0:
            raise RuntimeError(err or "ip neigh didn't work.")
        return parse_ip_neigh(out)

    async def sweep(self) -> int:
        """One quick ping to each address in the local /24, a few at a time. Linux only."""
        code, out, _ = await run("ip", "-o", "-4", "addr", "show", "scope", "global", timeout=5)
        if code != 0:
            return 0
        targets: list[str] = []
        for cidr in parse_own_addresses(out)[:1]:
            targets = sweep_targets(cidr)
        sem = asyncio.Semaphore(max(1, min(128, int(self._cfg("sweep_concurrency")))))

        async def one(ip: str) -> None:
            async with sem:
                await run("ping", "-c", "1", "-W", "1", "-q", ip, timeout=3)

        await asyncio.gather(*(one(ip) for ip in targets))
        return len(targets)

    async def scan(self, announce: bool = False) -> list[dict]:
        devices = await self.read_table()
        data = self.store.load()
        known: dict[str, dict] = data.setdefault("devices", {})
        now = time.time()
        newcomers = []
        for d in devices:
            info = known.get(d["mac"])
            if info is None:
                info = known[d["mac"]] = {"name": "", "first_seen": now, "vendor": vendor_of(d["mac"])}
                newcomers.append(d)
            info["last_seen"] = now
            info["ip"] = d["ips"][0] if d["ips"] else ""
        first = not data.get("seeded")
        data["seeded"] = True
        self.store.save(data)
        devices.sort(key=lambda d: (not known[d["mac"]].get("name"), d["ips"][0] if d["ips"] else ""))
        self.last = devices
        if announce and not first:
            for d in newcomers:
                who = vendor_of(d["mac"]) or d["mac"]
                text = f"A new device joined the Wi-Fi: {who}."
                self.ctx.activity.record("radar", f"{text} ({d['mac']}, {', '.join(d['ips'])})")
                await self.ctx.notice(text, priority="normal", kind="radar")
        return devices

    # -- tools -----------------------------------------------------------------------------------
    @tool("network_devices", "List the devices on the Wi-Fi (from this computer's neighbour table), "
                             "with nicknames. Read-only.")
    async def network_devices(self) -> str:
        try:
            devices = await self.scan()
        except RuntimeError as exc:
            return f"I couldn't read the network table: {exc}"
        if not devices:
            return "I don't see any other devices on the network right now."
        known = self.store.load().get("devices", {})
        rows = []
        for i, d in enumerate(devices, 1):
            vendor = vendor_of(d["mac"])
            rows.append(f"{i}. {label(d, known)}  {', '.join(d['ips'][:2])}  {d['mac']}"
                        + (f"  ({vendor})" if vendor and known.get(d['mac'], {}).get('name') else ""))
        self.ctx.show("radar", "\n".join(rows))
        named = sum(1 for d in devices if known.get(d["mac"], {}).get("name"))
        spoken = ", ".join(f"{i}, {label(d, known)}" for i, d in enumerate(devices[:6], 1))
        more = f", and {len(devices) - 6} more" if len(devices) > 6 else ""
        return (f"I see {len(devices)} {'device' if len(devices) == 1 else 'devices'}, {named} with names: "
                f"{spoken}{more}. Say name device 2 as the TV to give one a name.")

    @tool("name_device", "Give a device on the Wi-Fi a nickname. mac_or_index: its number from the last list, "
                         "its MAC address, or its current name.",
          {"mac_or_index": {"type": "string"}, "name": {"type": "string"}}, ["mac_or_index", "name"])
    async def name_device(self, mac_or_index: str, name: str) -> str:
        data = self.store.load()
        known = data.setdefault("devices", {})
        mac = find_device(self.last, known, str(mac_or_index))
        nice = clean_name(name)
        if not mac:
            return "I don't know which device that is. Ask me to list the network devices first."
        if not nice:
            return "That name is empty after removing odd characters. Try a plain name."
        info = known.setdefault(mac, {"first_seen": time.time(), "vendor": vendor_of(mac)})
        info["name"] = nice
        self.store.save(data)
        return f"Okay, {mac} is now called {nice}."

    @tool("forget_device", "Forget a remembered Wi-Fi device (it will count as new if it shows up again). "
                           "mac_or_index: its list number, MAC address or name.",
          {"mac_or_index": {"type": "string"}}, ["mac_or_index"])
    async def forget_device(self, mac_or_index: str) -> str:
        data = self.store.load()
        known = data.setdefault("devices", {})
        mac = find_device(self.last, known, str(mac_or_index))
        if not mac or mac not in known:
            return "I don't have that device saved."
        info = known.pop(mac)
        self.store.save(data)
        return f"Forgot {info.get('name') or mac}."

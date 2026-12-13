"""Threat board: a read-only security watch over the homelab (anton).

Every few minutes Rose looks at anton over the homelab skill's ssh and
checks three things: failed SSH logins (who keeps knocking), listening ports
that weren't there before (compared to a saved baseline), and network
traffic that suddenly jumps far above its recent average. She only tells
you. Nothing is blocked, banned, killed or changed on anton.

Log lines are data. They are counted, never obeyed.
"""

from __future__ import annotations

import asyncio
import re
import time
from datetime import datetime, timedelta

from ..core import paths
from ..core.skills import Skill
from ..core.textio import JsonFile
from ..core.tools import tool

# -- pure helpers -------------------------------------------------------------------------------

_FAILED = re.compile(r"Failed (?:password|publickey|keyboard-interactive/pam) for (invalid user )?(.*?) "
                     r"from (\S+) port", re.I)
_INVALID = re.compile(r"(?<!for )Invalid user (.*?) from (\S+)(?: port|$|\s)", re.I)
_REPEATED = re.compile(r"message repeated (\d+) times", re.I)
_MONTHS = {m: i for i, m in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
_SYSLOG_TS = re.compile(r"^([A-Z][a-z]{2})\s+(\d{1,2})\s+(\d{2}):(\d{2}):(\d{2})\s")
_ISO_TS = re.compile(r"^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}:\d{2})")


def line_time(line: str, now: datetime) -> datetime | None:
    """The timestamp at the start of a syslog line, or None if it has none we know."""
    m = _ISO_TS.match(line)
    if m:
        try:
            return datetime.fromisoformat(f"{m.group(1)}T{m.group(2)}")
        except ValueError:
            return None
    m = _SYSLOG_TS.match(line)
    if m and m.group(1).lower() in _MONTHS:
        try:
            ts = datetime(now.year, _MONTHS[m.group(1).lower()], int(m.group(2)),
                          int(m.group(3)), int(m.group(4)), int(m.group(5)))
        except ValueError:
            return None
        if ts > now + timedelta(days=1):  # a December line read in January
            ts = ts.replace(year=now.year - 1)
        return ts
    return None


def parse_failed_logins(text: str, since: datetime | None = None, now: datetime | None = None) -> dict[str, int]:
    """Count failed SSH login attempts per source IP.

    "Invalid user bob from X" and "Failed password for invalid user bob from X"
    are usually two lines about one attempt, so the pair counts once. Lines with
    a known timestamp older than ``since`` are skipped.
    """
    now = now or datetime.now()
    failed: dict[str, int] = {}
    failed_invalid: dict[str, int] = {}
    invalid: dict[str, int] = {}
    for line in text.splitlines():
        if since is not None:
            ts = line_time(line.strip(), now)
            if ts is not None and ts < since:
                continue
        times = 1
        rep = _REPEATED.search(line)
        if rep:
            times = max(1, int(rep.group(1)))
        m = _FAILED.search(line)
        if m:
            ip = m.group(3)
            failed[ip] = failed.get(ip, 0) + times
            if m.group(1):
                failed_invalid[ip] = failed_invalid.get(ip, 0) + times
            continue
        m = _INVALID.search(line)
        if m:
            ip = m.group(2)
            invalid[ip] = invalid.get(ip, 0) + times
    out: dict[str, int] = {}
    for ip in set(failed) | set(invalid):
        n = failed.get(ip, 0) + max(0, invalid.get(ip, 0) - failed_invalid.get(ip, 0))
        if n:
            out[ip] = n
    return out


def parse_listening(text: str) -> list[str]:
    """Listening TCP sockets from ``ss -tlnH`` as sorted "address:port" strings."""
    found = set()
    for line in text.splitlines():
        parts = line.split()
        if not parts:
            continue
        if parts[0].upper() == "STATE":  # a header slipped through
            continue
        # With a state column: LISTEN recvq sendq local peer; without: recvq sendq local peer.
        local = parts[3] if parts[0].upper() == "LISTEN" and len(parts) >= 5 else (
            parts[2] if len(parts) >= 4 and parts[0].isdigit() else "")
        if not local or ":" not in local:
            continue
        addr, _, port = local.rpartition(":")
        if not port.isdigit():
            continue
        addr = addr.split("%", 1)[0].strip("[]") or "*"
        if addr in ("0.0.0.0", "::", "*"):
            addr = "*"
        found.add(f"{addr}:{int(port)}")
    return sorted(found, key=lambda s: (int(s.rpartition(":")[2]), s))


def port_of(entry: str) -> int:
    return int(entry.rpartition(":")[2])


def is_local_only(entry: str) -> bool:
    addr = entry.rpartition(":")[0]
    return addr.startswith("127.") or addr in ("::1", "localhost")


def describe_port(entry: str) -> str:
    where = "this machine only" if is_local_only(entry) else (
        "all addresses" if entry.startswith("*:") else entry.rpartition(":")[0])
    return f"port {port_of(entry)} on {where}"


def new_ports(baseline: list[str], current: list[str]) -> list[str]:
    base = set(baseline)
    return [p for p in current if p not in base]


def parse_net_dev(text: str) -> dict[str, tuple[int, int]]:
    """Received and sent byte counters per interface from /proc/net/dev."""
    out: dict[str, tuple[int, int]] = {}
    for line in text.splitlines():
        if ":" not in line:
            continue
        name, _, rest = line.partition(":")
        name = name.strip()
        nums = rest.split()
        if not name or len(nums) < 9 or not nums[0].isdigit():
            continue
        out[name] = (int(nums[0]), int(nums[8]))
    return out


def total_bytes(counters: dict[str, tuple[int, int]]) -> int:
    skip = ("lo", "docker", "veth", "br-", "virbr", "tailscale", "wg")
    return sum(rx + tx for name, (rx, tx) in counters.items() if not name.startswith(skip))


ODD_ADAPT = 3  # odd traffic samples in a row before they count as the new normal


def traffic_odd(history: list[float], rate: float, factor: float = 5.0, min_samples: int = 3,
                floor: float = 256_000.0) -> bool:
    """True when ``rate`` (bytes per second) is ``factor`` times the recent average.

    Needs a few earlier samples, and ignores anything under ``floor`` so a quiet
    server going from 2 KB/s to 12 KB/s isn't called odd.
    """
    if len(history) < min_samples or rate < floor:
        return False
    avg = sum(history) / len(history)
    return rate > factor * max(avg, 1.0)


def human_rate(bps: float) -> str:
    for unit, size in (("gigabytes", 1e9), ("megabytes", 1e6), ("kilobytes", 1e3)):
        if bps >= size:
            return f"{bps / size:.1f} {unit} a second"
    return f"{int(bps)} bytes a second"


def split_sections(text: str) -> dict[str, str]:
    """Split the combined ssh output at @@NAME marker lines."""
    out: dict[str, list[str]] = {}
    current = ""
    for line in text.splitlines():
        if line.startswith("@@") and line[2:].strip().isalpha():
            current = line[2:].strip().lower()
            out.setdefault(current, [])
        elif current:
            out[current].append(line)
    return {k: "\n".join(v) for k, v in out.items()}


def auth_command(minutes: int) -> str:
    """Shell for anton: recent sshd failures, from the journal or else the auth log.

    The first line says where they came from (journal, file or none), so an
    unreadable log isn't mistaken for a quiet one.
    """
    minutes = max(1, int(minutes))
    pat = "'Failed (password|publickey|keyboard-interactive)|Invalid user'"
    j = "journalctl -u sshd -u ssh -q --no-pager -o cat"
    return (f"if [ -n \"$({j} -n 1 2>/dev/null)\" ]; then echo 'source=journal'; "
            f"{j} --since '-{minutes}min' 2>/dev/null | grep -E {pat}; "
            f"else src=none; for f in /var/log/auth.log /var/log/secure; do "
            f"if [ -r \"$f\" ]; then src=file; echo 'source=file'; tail -n 5000 \"$f\" | grep -E {pat}; break; fi; "
            f"done; [ \"$src\" = none ] && echo 'source=none'; fi; true")


def check_command(minutes: int) -> str:
    return ("echo @@NOW; date '+%Y-%m-%dT%H:%M:%S'; echo @@AUTH; " + auth_command(minutes) +
            "; echo @@PORTS; ss -tlnH 2>/dev/null; echo @@NET; cat /proc/net/dev 2>/dev/null")


def log_source(auth_text: str) -> str:
    m = re.search(r"^source=(\w+)$", auth_text, re.M)
    return m.group(1) if m else "none"


def remote_now(text: str) -> datetime | None:
    try:
        return datetime.fromisoformat(text.strip().splitlines()[0])
    except (ValueError, IndexError):
        return None


def summary_lines(report: dict) -> list[str]:
    lines = []
    fails = report.get("failed", {})
    total = sum(fails.values())
    if report.get("log_source") == "none":
        lines.append("Failed SSH logins: can't read the SSH logs")
    else:
        lines.append(f"Failed SSH logins (last {report.get('minutes')} min): {total}")
    for ip, n in sorted(fails.items(), key=lambda kv: -kv[1])[:5]:
        lines.append(f"  {ip}: {n}")
    new = report.get("new_ports", [])
    lines.append(f"Listening ports: {len(report.get('ports', []))}, new since baseline: {len(new)}")
    for p in new:
        lines.append(f"  NEW {describe_port(p)}")
    rate = report.get("rate")
    if rate is not None:
        flag = "  ODD" if report.get("traffic_odd") else ""
        lines.append(f"Traffic: {human_rate(rate)}{flag}")
    else:
        lines.append("Traffic: measuring (needs two checks)")
    return lines


# -- the skill ----------------------------------------------------------------------------------
class ThreatBoard(Skill):
    name = "threat_board"
    description = "Read-only security watch over the homelab: failed logins, new ports, odd traffic."

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.task: asyncio.Task | None = None
        self.store = JsonFile(paths.data_dir() / "threat_board" / "state.json",
                              {"ports": [], "baseline_saved": 0, "announced_ports": []})
        self.last_sample: tuple[float, int] | None = None
        self.rates: list[float] = []
        self._odd_run = 0  # odd traffic samples in a row
        self.last_report: dict | None = None
        self._told: dict[str, float] = {}

    def _cfg(self, key: str):  # noqa: ANN202
        return self.ctx.settings.get("threat", key)

    def _homelab(self):  # noqa: ANN202
        sm = self.ctx.extras.get("skill_manager")
        return sm.skills.get("homelab") if sm else None

    def _host(self) -> str:
        return str(self.ctx.settings.get("homelab", "host") or "")

    # -- lifecycle -----------------------------------------------------------------------------
    async def start(self) -> None:
        self.task = asyncio.get_running_loop().create_task(self._watch())

    async def stop(self) -> None:
        if self.task:
            self.task.cancel()

    async def _watch(self) -> None:
        await asyncio.sleep(30)  # let the homelab skill and the rest start first
        while True:
            try:
                if self._cfg("watch") and self._host() and self._homelab() is not None:
                    report = await self.check()
                    if report.get("ok"):
                        await self._raise_notices(report)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - quiet: the homelab skill reports reachability
                pass
            await asyncio.sleep(max(1, int(self._cfg("minutes"))) * 60)

    # -- one check -----------------------------------------------------------------------------
    async def check(self) -> dict:
        hl = self._homelab()
        if hl is None:
            return {"ok": False, "why": "The homelab skill isn't running, so I can't look at anton."}
        if not self._host():
            return {"ok": False, "why": "No homelab host is set in Rose's settings."}
        minutes = max(1, int(self._cfg("minutes")))
        code, out = await hl.ssh(check_command(minutes), timeout=40)
        if code != 0 and "@@" not in out:
            return {"ok": False, "why": out or "I couldn't reach the homelab."}
        parts = split_sections(out)
        now = remote_now(parts.get("now", "")) or datetime.now()
        auth = parts.get("auth", "")
        source = log_source(auth)
        failed = parse_failed_logins(auth, since=now - timedelta(minutes=minutes), now=now)
        ports = parse_listening(parts.get("ports", ""))
        state = self.store.load()
        first = not state.get("baseline_saved")
        if first and ports:
            state["ports"], state["baseline_saved"] = ports, time.time()
            self.store.save(state)
        fresh = [] if first else new_ports(state.get("ports", []), ports)
        rate, odd = self._traffic(parse_net_dev(parts.get("net", "")))
        report = {"ok": True, "minutes": minutes, "failed": failed, "log_source": source, "ports": ports,
                  "new_ports": fresh, "baseline_new": first and bool(ports), "rate": rate, "traffic_odd": odd}
        self.last_report = report
        return report

    def _traffic(self, counters: dict[str, tuple[int, int]]) -> tuple[float | None, bool]:
        if not counters:
            return None, False
        total, now = total_bytes(counters), time.monotonic()
        prev, self.last_sample = self.last_sample, (now, total)
        if prev is None or total < prev[1] or now <= prev[0]:
            return None, False  # first sample or counters reset
        rate = (total - prev[1]) / (now - prev[0])
        odd = traffic_odd(self.rates, rate, float(self._cfg("traffic_factor")))
        # A short spike shouldn't raise the average it is judged against, but a lasting
        # new normal should: after ODD_ADAPT odd samples in a row they join the baseline.
        self._odd_run = self._odd_run + 1 if odd else 0
        if not odd or self._odd_run >= ODD_ADAPT:
            self.rates = (self.rates + [rate])[-12:]
        return rate, odd

    def _cooldown(self, key: str, seconds: float = 3600) -> bool:
        """True if we may speak about ``key`` now (once an hour per kind)."""
        now = time.monotonic()
        if now - self._told.get(key, -1e9) < seconds:
            return False
        self._told[key] = now
        return True

    async def _raise_notices(self, report: dict) -> None:
        host = self._host()
        fails = report["failed"]
        total = sum(fails.values())
        top = max(fails.items(), key=lambda kv: kv[1])[0] if fails else ""
        if total > int(self._cfg("failed_logins_high")) and self._cooldown("fail_high"):
            await self._notice(f"{total} failed SSH logins on {host} in the last {report['minutes']} minutes, "
                               f"most from {top}.", "high")
        elif total >= int(self._cfg("failed_logins_notice")) and self._cooldown("fail_normal"):
            await self._notice(f"{total} failed SSH logins on {host} lately, most from {top}.", "normal")
        state = self.store.load()
        told = set(state.get("announced_ports", []))
        unseen = [p for p in report["new_ports"] if p not in told]
        if unseen:
            await self._notice(f"New listening {'port' if len(unseen) == 1 else 'ports'} on {host}: "
                               + ", ".join(describe_port(p) for p in unseen) + ".", "high")
            state["announced_ports"] = sorted(told | set(unseen))
            self.store.save(state)
        if report.get("traffic_odd") and self._cooldown("traffic"):
            await self._notice(f"Traffic on {host} jumped to {human_rate(report['rate'])}, "
                               f"far above its usual.", "normal")

    async def _notice(self, text: str, priority: str) -> None:
        self.ctx.activity.record("threat", text)
        await self.ctx.notice(text, priority=priority, kind="threat")

    # -- tools -----------------------------------------------------------------------------------
    @tool("threat_board", "Security check of the homelab: failed SSH logins, new listening ports and odd "
                          "traffic. Read-only; it changes nothing.")
    async def threat_board(self) -> str:
        report = await self.check()
        if not report.get("ok"):
            return report["why"]
        self.ctx.show("threat", "\n".join(summary_lines(report)))
        fails = report["failed"]
        total = sum(fails.values())
        bits = []
        if report.get("log_source") == "none":
            bits.append("I can't read its SSH logs; the ssh user needs to be in the adm or systemd-journal group")
        elif total:
            top_ip, top_n = max(fails.items(), key=lambda kv: kv[1])
            bits.append(f"{total} failed SSH logins in the last {report['minutes']} minutes from "
                        f"{len(fails)} {'address' if len(fails) == 1 else 'addresses'}, most from {top_ip} "
                        f"with {top_n}")
        else:
            bits.append(f"no failed SSH logins in the last {report['minutes']} minutes")
        if report["baseline_new"]:
            bits.append(f"I saved today's {len(report['ports'])} listening ports as the normal set")
        elif report["new_ports"]:
            bits.append("new listening " + ", ".join(describe_port(p) for p in report["new_ports"][:3]))
        else:
            bits.append("no new listening ports")
        if report["traffic_odd"]:
            bits.append(f"traffic looks odd at {human_rate(report['rate'])}")
        elif report["rate"] is not None:
            bits.append("traffic looks normal")
        text = "; ".join(bits)
        return f"{self._host()}: {text[0].upper()}{text[1:]}."

    @tool("threat_baseline_reset", "Accept anton's current listening ports as normal (resets the threat "
                                   "board's saved baseline, a local file only).")
    async def threat_baseline_reset(self) -> str:
        self.store.save({"ports": [], "baseline_saved": 0, "announced_ports": []})
        report = await self.check()
        if report.get("ok") and report.get("baseline_new"):
            return f"Done. I saved the {len(report['ports'])} ports listening now as the normal set."
        return "Done. I cleared the baseline; I'll save a new one on the next check."

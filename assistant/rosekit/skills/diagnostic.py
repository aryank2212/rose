"""Full diagnostic: one sweep of the laptop, anton and the network.

Checks run at the same time, each with its own time limit, so one slow part
never holds up the rest. Rose speaks the worst problems first (or "All
green") and shows every detail in a panel. Nothing here changes anything."""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import socket
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..core.jobs import get_jobs
from ..core.skills import Skill
from ..core.tools import tool

DNS_HOSTS = ("one.one.one.one", "github.com", "pypi.org")
LATENCY_TARGET = ("1.1.1.1", 443)

LEVELS = {"bad": 0, "warn": 1, "unknown": 2, "ok": 3}


@dataclass
class Finding:
    area: str  # laptop, anton, network
    name: str
    level: str  # ok, warn, bad, unknown
    detail: str


# -- pure grading ---------------------------------------------------------------------------
def grade_percent(name: str, area: str, used: float, warn: float, bad: float, what: str) -> Finding:
    level = "bad" if used >= bad else "warn" if used >= warn else "ok"
    return Finding(area, name, level, f"{what} {used:.0f}% used")


def grade_battery(percent: float | None, plugged: bool | None) -> Finding:
    if percent is None:
        return Finding("laptop", "battery", "ok", "no battery (desktop or not reported)")
    state = "charging" if plugged else "on battery"
    if not plugged and percent <= 10:
        return Finding("laptop", "battery", "bad", f"battery {percent:.0f}%, {state}")
    if not plugged and percent <= 25:
        return Finding("laptop", "battery", "warn", f"battery {percent:.0f}%, {state}")
    return Finding("laptop", "battery", "ok", f"battery {percent:.0f}%, {state}")


def grade_temperature(celsius: float | None) -> Finding:
    if celsius is None:
        return Finding("laptop", "temperature", "unknown", "temperature not reported")
    level = "bad" if celsius >= 90 else "warn" if celsius >= 80 else "ok"
    return Finding("laptop", "temperature", level, f"hottest sensor {celsius:.0f} C")


def grade_load(load1: float, cpus: int, area: str = "laptop") -> Finding:
    per = load1 / max(1, cpus)
    level = "bad" if per >= 2 else "warn" if per >= 1 else "ok"
    return Finding(area, "load", level, f"load {load1:.2f} on {cpus} cores")


def parse_anton(out: str) -> dict[str, Any]:
    """Read the marked output of the anton check script."""
    parts: dict[str, list[str]] = {}
    current = None
    for line in out.splitlines():
        if line.startswith("@@"):
            current = line[2:].strip()
            parts[current] = []
        elif current:
            parts[current].append(line.rstrip())
    info: dict[str, Any] = {"uptime": "", "load1": None, "disk_pct": None, "failed_units": None, "stopped": []}
    up = " ".join(parts.get("up", [])).strip()
    info["uptime"] = up
    m = re.search(r"load averages?:\s*([\d.]+)", up)
    if m:
        info["load1"] = float(m.group(1))
    m = re.search(r"\bup\s+(.+?),\s+\d+\s+users?", up) or re.search(r"\bup\s+(.+?),\s+load", up)
    info["up_for"] = m.group(1).strip() if m else ""
    for line in parts.get("df", []):
        m = re.search(r"(\d+)%", line)
        if m:
            info["disk_pct"] = int(m.group(1))
    failed = [ln.strip() for ln in parts.get("failed", []) if ln.strip()]
    if failed and failed[-1].isdigit():
        info["failed_units"] = int(failed[-1])
    info["stopped"] = [ln.split()[0] for ln in parts.get("docker", []) if ln.strip()]
    cpus = [ln.strip() for ln in parts.get("cpus", []) if ln.strip().isdigit()]
    info["cpus"] = int(cpus[0]) if cpus else 1
    return info


ANTON_SCRIPT = (
    "echo @@up; uptime; "
    "echo @@cpus; nproc 2>/dev/null; "
    "echo @@df; df -P / | tail -n 1; "
    "echo @@failed; systemctl --failed --no-legend 2>/dev/null | wc -l; "
    "echo @@docker; docker ps -a --filter status=exited --filter status=dead --filter status=restarting "
    "--format '{{.Names}} {{.Status}}' 2>/dev/null"
)


def grade_anton(info: dict[str, Any]) -> list[Finding]:
    out = [Finding("anton", "reachable", "ok", f"up {info['up_for']}" if info.get("up_for") else "answering")]
    if info.get("disk_pct") is not None:
        out.append(grade_percent("disk", "anton", info["disk_pct"], 85, 95, "root disk"))
    if info.get("load1") is not None:
        out.append(grade_load(info["load1"], info.get("cpus") or 1, area="anton"))
    n = info.get("failed_units")
    if n is not None:
        out.append(Finding("anton", "services", "warn" if n else "ok",
                           f"{n} failed systemd unit{'s' if n != 1 else ''}" if n else "no failed services"))
    stopped = info.get("stopped") or []
    if stopped:
        shown = ", ".join(stopped[:4]) + (" and more" if len(stopped) > 4 else "")
        out.append(Finding("anton", "containers", "warn", f"{len(stopped)} container(s) not running: {shown}"))
    else:
        out.append(Finding("anton", "containers", "ok", "all containers running"))
    return out


def parse_proc_route(text: str) -> str | None:
    """Default gateway from /proc/net/route (hex, little-endian)."""
    for line in text.splitlines()[1:]:
        cols = line.split()
        if len(cols) >= 3 and cols[1] == "00000000" and cols[2] != "00000000":
            try:
                raw = bytes.fromhex(cols[2])
            except ValueError:
                continue
            return ".".join(str(b) for b in reversed(raw))
    return None


def grade_latency(ms: float | None) -> Finding:
    if ms is None:
        return Finding("network", "internet", "bad", "can't reach 1.1.1.1")
    level = "warn" if ms > 250 else "ok"
    return Finding("network", "internet", level, f"latency {ms:.0f} ms to 1.1.1.1")


def grade_dns(results: dict[str, bool]) -> Finding:
    failed = [h for h, ok in results.items() if not ok]
    if not results:
        return Finding("network", "dns", "unknown", "DNS not checked")
    if len(failed) == len(results):
        return Finding("network", "dns", "bad", "DNS isn't resolving any names")
    if failed:
        return Finding("network", "dns", "warn", f"DNS failed for {', '.join(failed)}")
    return Finding("network", "dns", "ok", f"DNS resolved {len(results)} names")


def sort_findings(findings: list[Finding]) -> list[Finding]:
    return sorted(findings, key=lambda f: (LEVELS.get(f.level, 2), f.area, f.name))


def spoken_report(findings: list[Finding], max_items: int = 3) -> str:
    problems = [f for f in sort_findings(findings) if f.level in ("bad", "warn")]
    if not problems:
        return "All green. The laptop, anton and the network look fine."
    bits = [f"{f.area}: {f.detail}" for f in problems[:max_items]]
    more = len(problems) - max_items
    tail = f", and {more} more on the panel" if more > 0 else ""
    word = "problem" if len(problems) == 1 else "problems"
    return f"{len(problems)} {word}. " + "; ".join(bits) + tail + "."


def panel_text(findings: list[Finding]) -> str:
    mark = {"ok": "OK  ", "warn": "WARN", "bad": "BAD ", "unknown": "??  "}
    lines = []
    for area in ("laptop", "anton", "network"):
        group = [f for f in sort_findings(findings) if f.area == area]
        if not group:
            continue
        lines.append(area.upper())
        lines += [f"  {mark.get(f.level, '??  ')} {f.name}: {f.detail}" for f in group]
    return "\n".join(lines)


# -- skill ----------------------------------------------------------------------------------
class Diagnostic(Skill):
    name = "diagnostic"

    # Laptop -------------------------------------------------------------------------------
    async def check_laptop(self) -> list[Finding]:
        return await asyncio.get_running_loop().run_in_executor(None, self._laptop_sync)

    def _laptop_sync(self) -> list[Finding]:
        out: list[Finding] = []
        root = "C:\\" if sys.platform.startswith("win") else "/"
        try:
            import psutil  # noqa: PLC0415
        except ImportError:
            psutil = None
        if psutil is not None:
            out.append(grade_percent("cpu", "laptop", psutil.cpu_percent(interval=0.3), 85, 97, "CPU"))
            out.append(grade_percent("memory", "laptop", psutil.virtual_memory().percent, 85, 95, "memory"))
            out.append(grade_percent("disk", "laptop", psutil.disk_usage(root).percent, 85, 95, "disk"))
            try:
                bat = psutil.sensors_battery()
            except Exception:  # noqa: BLE001
                bat = None
            out.append(grade_battery(bat.percent if bat else None, bat.power_plugged if bat else None))
            temps = None
            try:
                readings = psutil.sensors_temperatures() if hasattr(psutil, "sensors_temperatures") else {}
                values = [t.current for group in readings.values() for t in group if t.current]
                temps = max(values) if values else None
            except Exception:  # noqa: BLE001
                temps = None
            out.append(grade_temperature(temps))
            return out
        usage = shutil.disk_usage(root)
        out.append(grade_percent("disk", "laptop", 100 * usage.used / max(1, usage.total), 85, 95, "disk"))
        if hasattr(os, "getloadavg"):
            try:
                out.append(grade_load(os.getloadavg()[0], os.cpu_count() or 1))
            except OSError:
                pass
        out.append(Finding("laptop", "details", "unknown",
                           "CPU, memory, battery and temperature need psutil: pip install psutil"))
        return out

    # anton ---------------------------------------------------------------------------------
    async def check_anton(self) -> list[Finding]:
        sm = self.ctx.extras.get("skill_manager")
        hl = sm.skills.get("homelab") if sm else None
        if hl is None:
            return [Finding("anton", "reachable", "unknown", "the homelab skill isn't loaded")]
        try:
            host_set = bool(self.ctx.settings.get("homelab", "host"))
        except Exception:  # noqa: BLE001
            host_set = False
        if not host_set:
            return [Finding("anton", "reachable", "unknown", "no homelab host is set")]
        code, out = await hl.ssh(ANTON_SCRIPT, timeout=12)
        if code != 0 and "@@up" not in out:
            return [Finding("anton", "reachable", "bad", f"can't reach anton ({out.splitlines()[0][:80] if out else 'no answer'})")]
        return grade_anton(parse_anton(out))

    # network -------------------------------------------------------------------------------
    async def _resolve(self, host: str) -> bool:
        try:
            await asyncio.wait_for(asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM), 3)
            return True
        except (OSError, asyncio.TimeoutError):
            return False

    async def _tcp_ms(self, host: str, port: int, timeout: float = 3) -> float | None:
        start = time.perf_counter()
        try:
            _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
        except (OSError, asyncio.TimeoutError):
            return None
        ms = (time.perf_counter() - start) * 1000
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:  # noqa: BLE001
            pass
        return ms

    def _gateway(self) -> str | None:
        try:
            return parse_proc_route(Path("/proc/net/route").read_text())
        except OSError:
            return None

    async def _gateway_ok(self, gw: str) -> bool:
        from ..desktop.base import run  # noqa: PLC0415

        if self.ctx.platform == "windows":
            code, _, _ = await run("ping", "-n", "1", "-w", "1000", gw, timeout=3)
        else:
            code, _, _ = await run("ping", "-c", "1", "-W", "1", gw, timeout=3)
        return code == 0

    async def check_network(self) -> list[Finding]:
        dns_ok, ms = await asyncio.gather(
            asyncio.gather(*(self._resolve(h) for h in DNS_HOSTS)), self._tcp_ms(*LATENCY_TARGET))
        out = [grade_dns(dict(zip(DNS_HOSTS, dns_ok))), grade_latency(ms)]
        gw = self._gateway()
        if gw:
            ok = await self._gateway_ok(gw)
            out.append(Finding("network", "gateway", "ok" if ok else "warn",
                               f"router {gw} {'answers' if ok else 'did not answer a ping'}"))
        return out

    # tool ------------------------------------------------------------------------------------
    async def _guarded(self, area: str, coro, timeout: float) -> list[Finding]:  # noqa: ANN001
        try:
            return await asyncio.wait_for(coro, timeout)
        except asyncio.TimeoutError:
            return [Finding(area, "check", "warn", f"the {area} check took longer than {int(timeout)} seconds")]
        except Exception as exc:  # noqa: BLE001
            return [Finding(area, "check", "unknown", f"the {area} check failed: {str(exc)[:80]}")]

    @tool("full_diagnostic", "Run a full diagnostic of the laptop, the homelab anton and the network, "
          "and report problems.")
    async def full_diagnostic(self) -> str:
        board = get_jobs(self.ctx)
        job = board.add("Full diagnostic")
        done = 0
        findings: list[Finding] = []

        async def part(area: str, coro, timeout: float) -> None:  # noqa: ANN001
            nonlocal done
            findings.extend(await self._guarded(area, coro, timeout))
            done += 1
            board.progress(job.id, done / 3, f"{area} checked")

        await asyncio.gather(part("laptop", self.check_laptop(), 8),
                             part("anton", self.check_anton(), 15),
                             part("network", self.check_network(), 10))
        report = spoken_report(findings)
        self.ctx.show("diagnostic", panel_text(findings))
        board.finish(job.id, "done", report[:80])
        self.ctx.activity.record("diagnostic", report)
        return report

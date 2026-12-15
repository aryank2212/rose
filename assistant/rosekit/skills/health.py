"""Battery and heat guard: warns before the laptop overheats or the battery
runs out, and says what is using the most power.

Linux reads /sys (thermal zones, hwmon, power_supply) and nvidia-smi;
Windows uses psutil and nvidia-smi. Nothing here changes any setting.
"""

from __future__ import annotations

import asyncio
import glob
import shutil
import time
from pathlib import Path

from ..core.skills import Skill
from ..core.tools import tool
from ..desktop.base import run


def _read(path: str) -> str:
    try:
        return Path(path).read_text().strip()
    except OSError:
        return ""


def cpu_temp_linux() -> float | None:
    best = None
    for hw in glob.glob("/sys/class/hwmon/hwmon*"):
        name = _read(f"{hw}/name")
        if name in ("coretemp", "k10temp", "zenpower", "cpu_thermal", "acpitz"):
            for f in glob.glob(f"{hw}/temp*_input"):
                v = _read(f)
                if v.isdigit():
                    best = max(best or 0.0, int(v) / 1000)
    if best is None:
        for z in glob.glob("/sys/class/thermal/thermal_zone*"):
            if "x86_pkg" in _read(f"{z}/type") or "cpu" in _read(f"{z}/type").lower():
                v = _read(f"{z}/temp")
                if v.isdigit():
                    best = max(best or 0.0, int(v) / 1000)
    return best


def battery_linux() -> tuple[int, bool] | None:
    for b in glob.glob("/sys/class/power_supply/BAT*"):
        cap = _read(f"{b}/capacity")
        status = _read(f"{b}/status")
        if cap.isdigit():
            return int(cap), status in ("Charging", "Full", "Not charging")
    return None


async def gpu_temp() -> float | None:
    if not shutil.which("nvidia-smi"):
        return None
    code, out, _ = await run("nvidia-smi", "--query-gpu=temperature.gpu", "--format=csv,noheader,nounits")
    try:
        return float(out.split()[0]) if code == 0 and out.strip() else None
    except ValueError:
        return None


class Health(Skill):
    name = "health"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.task: asyncio.Task | None = None
        self.last_warn: dict[str, float] = {}

    async def start(self) -> None:
        self.task = self.ctx.task(self._watch())

    async def stop(self) -> None:
        if self.task:
            self.task.cancel()

    async def readings(self) -> dict:
        r: dict = {"cpu": None, "gpu": await gpu_temp(), "battery": None, "plugged": None}
        if self.ctx.platform == "linux":
            r["cpu"] = cpu_temp_linux()
            b = battery_linux()
            if b:
                r["battery"], r["plugged"] = b
        else:
            try:
                import psutil  # noqa: PLC0415

                b = psutil.sensors_battery()
                if b:
                    r["battery"], r["plugged"] = int(b.percent), bool(b.power_plugged)
            except ImportError:
                pass
        return r

    async def _watch(self) -> None:
        while True:
            await asyncio.sleep(max(10, int(self.ctx.settings.get("health", "check_seconds"))))
            try:
                r = await self.readings()
            except Exception:  # noqa: BLE001
                continue
            s = self.ctx.settings["health"]
            if r["cpu"] and r["cpu"] >= s["cpu_temp_warn"]:
                await self._warn("cpu", f"Your CPU is at {r['cpu']:.0f} degrees. " + await self._top_hint())
            if r["gpu"] and r["gpu"] >= s["gpu_temp_warn"]:
                await self._warn("gpu", f"Your GPU is at {r['gpu']:.0f} degrees.")
            if r["battery"] is not None and not r["plugged"] and r["battery"] <= s["battery_warn"]:
                await self._warn("battery", f"Battery is at {r['battery']}% and not charging. Plug in soon.")

    async def _warn(self, kind: str, text: str) -> None:
        if time.time() - self.last_warn.get(kind, 0) < 600:
            return
        self.last_warn[kind] = time.time()
        await self.ctx.notice(text, priority="high", kind="health")

    async def _top_hint(self) -> str:
        top = await self.top_processes(1)
        return f"The busiest program is {top[0][0]}." if top else ""

    async def top_processes(self, n: int = 3) -> list[tuple[str, float]]:
        try:
            import psutil  # noqa: PLC0415
        except ImportError:
            if self.ctx.platform != "linux" or not shutil.which("ps"):
                return []
            code, out, _ = await run("ps", "-eo", "comm,%cpu", "--sort=-%cpu", "--no-headers")
            rows = []
            for line in out.splitlines()[:n]:
                parts = line.rsplit(None, 1)
                if len(parts) == 2:
                    try:
                        rows.append((parts[0], float(parts[1])))
                    except ValueError:
                        pass
            return rows
        procs = list(psutil.process_iter(["name"]))
        for p in procs:
            try:
                p.cpu_percent(None)
            except Exception:  # noqa: BLE001
                pass
        await asyncio.sleep(0.5)
        rows = []
        for p in procs:
            try:
                rows.append((p.info["name"] or "?", p.cpu_percent(None)))
            except Exception:  # noqa: BLE001
                pass
        rows.sort(key=lambda r: -r[1])
        return rows[:n]

    @tool("laptop_health", "Temperatures, battery and what's using the most power right now.")
    async def laptop_health(self) -> str:
        r = await self.readings()
        parts = []
        if r["cpu"] is not None:
            parts.append(f"CPU {r['cpu']:.0f} degrees")
        if r["gpu"] is not None:
            parts.append(f"GPU {r['gpu']:.0f} degrees")
        if r["battery"] is not None:
            parts.append(f"battery {r['battery']}%" + (", charging" if r["plugged"] else ", on battery"))
        top = await self.top_processes(3)
        if top:
            parts.append("busiest: " + ", ".join(f"{name} {cpu:.0f}%" for name, cpu in top))
        return ("; ".join(parts) + ".") if parts else "I can't read the sensors on this machine."

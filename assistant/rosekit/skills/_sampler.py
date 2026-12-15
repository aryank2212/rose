"""Takes one sample of this laptop (and anton's power) for the metrics CSV.

Uses psutil when installed, otherwise /proc and /sys on Linux, nvidia-smi for
the GPU, and the homelab skill's ssh for anton. No Skill subclass here.
"""

from __future__ import annotations

import asyncio
import logging
import time

from ..desktop.base import run
from . import _metrics as m

log = logging.getLogger("rose.metrics")


class Sampler:
    def __init__(self, ctx) -> None:  # noqa: ANN001
        self.ctx = ctx
        self._last_stat: tuple[int, int] | None = None
        self._last_rapl: tuple[float, int] | None = None
        self._psutil_primed = False

    # -- pieces -------------------------------------------------------------------------
    async def cpu_ram(self) -> tuple[float | None, float | None]:
        try:
            import psutil  # noqa: PLC0415

            if not self._psutil_primed:
                psutil.cpu_percent(None)
                self._psutil_primed = True
                await asyncio.sleep(0.5)
            return float(psutil.cpu_percent(None)), float(psutil.virtual_memory().percent)
        except ImportError:
            pass
        if self.ctx.platform != "linux":
            return None, None
        now = m.parse_proc_stat(m.read_text("/proc/stat"))
        if now and self._last_stat is None:
            self._last_stat = now
            await asyncio.sleep(0.5)
            now = m.parse_proc_stat(m.read_text("/proc/stat"))
        cpu = m.cpu_percent_between(self._last_stat, now) if now and self._last_stat else None
        self._last_stat = now or self._last_stat
        return (round(cpu, 1) if cpu is not None else None), m.parse_meminfo(m.read_text("/proc/meminfo"))

    async def gpu_temp(self) -> float | None:
        if m.has("nvidia-smi"):
            code, out, _ = await run("nvidia-smi", "--query-gpu=temperature.gpu", "--format=csv,noheader")
            try:
                if code == 0 and out.strip():
                    return float(out.split()[0])
            except ValueError:
                pass
        if self.ctx.platform == "linux":
            return m.hwmon_max_temp()
        return None

    def cpu_temp(self) -> float | None:
        """CPU package temperature: psutil's coretemp / k10temp / cpu_thermal, else /sys thermal zones."""
        try:
            import psutil  # noqa: PLC0415

            temps = psutil.sensors_temperatures() if hasattr(psutil, "sensors_temperatures") else {}
            t = m.pick_cpu_temp(temps)
            if t is not None:
                return round(t, 1)
        except Exception:  # noqa: BLE001 - psutil missing or no sensor
            pass
        if self.ctx.platform == "linux":
            return m.thermal_zone_cpu_temp()
        return None

    def battery(self) -> dict | None:
        """{"battery": percent, "plugged": bool, "watts": draw or None, "secsleft": seconds or None}."""
        if self.ctx.platform == "linux":
            b = m.battery_sysfs()
            if b:
                b["secsleft"] = None
                try:
                    import psutil  # noqa: PLC0415

                    pb = psutil.sensors_battery()
                    if pb and pb.secsleft and pb.secsleft > 0 and not pb.power_plugged:
                        b["secsleft"] = float(pb.secsleft)
                except Exception:  # noqa: BLE001 - psutil missing or no sensor
                    pass
                return b
        try:
            import psutil  # noqa: PLC0415

            pb = psutil.sensors_battery()
        except Exception:  # noqa: BLE001
            return None
        if not pb:
            return None
        secs = float(pb.secsleft) if pb.secsleft and pb.secsleft > 0 and not pb.power_plugged else None
        return {"battery": int(pb.percent), "plugged": bool(pb.power_plugged), "watts": None, "secsleft": secs}

    async def anton_watts(self) -> float | None:
        if not self.ctx.settings.get("power", "track_anton"):
            return None
        sm = self.ctx.extras.get("skill_manager")
        hl = sm.skills.get("homelab") if sm else None
        if hl is None or not self.ctx.settings.get("homelab", "host"):
            return None
        try:
            code, out = await hl.ssh(m.ANTON_POWER_CMD, timeout=15)
        except Exception:  # noqa: BLE001
            return None
        if code != 0:
            return None
        info = m.parse_anton_power(out)
        if info["energy_uj"] is not None and info["energy_uj"] > 0:
            now = (time.time(), info["energy_uj"])
            watts = m.rapl_watts(self._last_rapl, now, info["max_uj"])
            self._last_rapl = now
            if watts is not None:
                return watts
        if info["load"] is not None:
            return m.estimate_watts(info["load"], float(self.ctx.settings.get("power", "anton_watts")))
        return None

    # -- one sample ---------------------------------------------------------------------
    async def sample(self) -> dict:
        cpu, ram = await self.cpu_ram()
        b = self.battery() or {}
        laptop_w = b.get("watts")
        if laptop_w is None:
            laptop_w = m.estimate_watts(cpu, float(self.ctx.settings.get("power", "laptop_watts")))
        return {
            "ts": time.time(), "cpu": cpu, "ram": ram, "gpu_temp": await self.gpu_temp(),
            "battery": b.get("battery"), "plugged": b.get("plugged"),
            "laptop_w": laptop_w, "anton_w": await self.anton_watts(), "cpu_temp": self.cpu_temp(),
        }


def get_sampler(ctx) -> Sampler:  # noqa: ANN001
    s = ctx.extras.get("metrics_sampler")
    if s is None:
        s = ctx.extras["metrics_sampler"] = Sampler(ctx)
    return s

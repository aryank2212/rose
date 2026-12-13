"""Battery forecast: how long the battery will last, what is draining it,
and a power saver switch you can undo.

Time left comes from the system when it knows (psutil), otherwise from how
fast the battery has been falling in the recorded metrics. Power saver uses
powerprofilesctl on Linux (or lowers the screen brightness), and the Windows
power saver plan via powercfg.
"""

from __future__ import annotations

import asyncio
import time

from ..core.skills import Skill
from ..core.tools import tool
from ..desktop.base import run
from ..desktop.extras import volume_number
from . import _metrics as m
from ._sampler import get_sampler


def forecast_text(battery: dict | None, slope: float | None, top: list[tuple[str, float]], by_memory: bool) -> str:
    """The spoken forecast (pure)."""
    if not battery:
        return "I can't find a battery on this computer."
    pct = battery["battery"]
    if battery.get("plugged"):
        head = f"You're plugged in at {pct} percent, so there's nothing to forecast."
    elif battery.get("secsleft"):
        head = f"Battery is at {pct} percent, about {m.hours_words(battery['secsleft'] / 3600)} left."
    elif slope:
        head = (f"Battery is at {pct} percent and falling about {abs(slope):.0f} percent an hour, "
                f"so roughly {m.hours_words(pct / abs(slope))} left.")
    else:
        head = (f"Battery is at {pct} percent. I need a little more time on battery before I can "
                "say how long it will last.")
    if top:
        unit = "megabytes" if by_memory else "percent CPU"
        names = ", ".join(f"{n} at {v:.0f} {unit}" for n, v in top)
        head += f" The heaviest right now: {names}."
    return head


def _has_psutil() -> bool:
    try:
        import psutil  # noqa: F401, PLC0415
    except ImportError:
        return False
    return True


class BatteryForecast(Skill):
    name = "battery_forecast"

    async def top_programs(self, n: int = 3) -> tuple[list[tuple[str, float]], bool]:
        """Busiest programs and whether the numbers are memory (True) rather than CPU."""
        try:
            import psutil  # noqa: PLC0415
        except ImportError:
            if self.ctx.platform == "windows":
                code, out, _ = await run("tasklist", "/fo", "csv", "/nh", timeout=10)
                return (m.parse_tasklist(out, n) if code == 0 else []), True
            code, out, _ = await run("ps", "-eo", "comm,%cpu", "--sort=-%cpu", "--no-headers")
            return (m.parse_ps(out, n) if code == 0 else []), False
        procs = list(psutil.process_iter(["name"]))
        for p in procs:
            try:
                p.cpu_percent(None)
            except Exception:  # noqa: BLE001
                pass
        await asyncio.sleep(0.6)
        totals: dict[str, float] = {}
        for p in procs:
            try:
                name = p.info.get("name") or "?"
                if name.lower() in ("system idle process", "idle"):
                    continue
                totals[name] = totals.get(name, 0.0) + p.cpu_percent(None)
            except Exception:  # noqa: BLE001
                pass
        return sorted(totals.items(), key=lambda kv: -kv[1])[:n], False

    @tool("battery_forecast",
          "How long the laptop battery will last, and which programs are using the most power right now.")
    async def battery_forecast(self) -> str:
        battery = get_sampler(self.ctx).battery()
        if battery is None and self.ctx.platform != "linux" and not _has_psutil():
            return "I need the psutil package to read the battery here: pip install psutil"
        slope = None
        if battery and not battery.get("plugged") and not battery.get("secsleft"):
            now = time.time()
            rows = await asyncio.to_thread(m.load_rows, now - 5400)
            pts = m.recent_discharge(rows, now)
            pts.append((now, float(battery["battery"])))
            slope = m.discharge_slope(pts)
        top, by_mem = await self.top_programs(3)
        return forecast_text(battery, slope, [t for t in top if t[1] > 0], by_mem)

    # -- power saver ------------------------------------------------------------------------
    @tool("power_saver", "Turn power saver mode on or off (off goes back to balanced). The owner can undo it.",
          {"on": {"type": "boolean", "description": "True for power saver, false for balanced."}}, ["on"])
    async def power_saver(self, on: bool = True) -> str:
        on = bool(on)
        if self.ctx.platform == "windows":
            return await self._windows(on)
        if m.has("powerprofilesctl"):
            return await self._profiles(on)
        return await self._brightness(on)

    async def _profiles(self, on: bool) -> str:
        code, before, _ = await run("powerprofilesctl", "get")
        before = before.strip() if code == 0 else ""
        want = "power-saver" if on else "balanced"
        if before == want:
            return f"You're already on {want.replace('-', ' ')}."
        code, _, err = await run("powerprofilesctl", "set", want)
        if code != 0:
            return f"I couldn't change the power profile: {err[:120] or 'no reason given'}."
        if before:
            async def revert() -> str:
                await run("powerprofilesctl", "set", before)
                return f"Back to {before}."
            self.ctx.undo.push(f"the power profile change (back to {before.replace('-', ' ')})", revert)
        return "Power saver is on." if on else "Back to balanced power."

    async def _brightness(self, on: bool) -> str:
        d = self.ctx.desktop
        if d is None:
            return "I can't change power settings here: powerprofilesctl isn't installed and there's no desktop."
        if not on:
            return "There's no power profile tool here, so there's nothing to switch back. Say undo to restore brightness."
        try:
            before = volume_number(await d.set_brightness())
        except Exception:  # noqa: BLE001
            before = None
        result = await d.set_brightness(level=40)
        if before is not None:
            self.ctx.undo.push(f"the power saver dimming (back to {before}%)",
                               lambda: d.set_brightness(level=before))
        return f"powerprofilesctl isn't installed, so I dimmed the screen to save power. {result}"

    async def _windows(self, on: bool) -> str:
        code, out, _ = await run("powercfg", "/list", timeout=10)
        if code != 0:
            return "I couldn't read the Windows power plans."
        plans = m.parse_powercfg_list(out)
        target = m.pick_plan(plans, saver=on)
        if target is None:
            return ("This PC doesn't list a power saver plan. Battery saver in Windows settings is the other option."
                    if on else "I couldn't find the balanced plan.")
        before = next((p for p in plans if p.active), None)
        if before and before.guid == target.guid:
            return f"You're already on {target.name}."
        code, _, err = await run("powercfg", "/setactive", target.guid, timeout=10)
        if code != 0:
            return f"Windows didn't switch the plan: {err[:120] or 'no reason given'}."
        if before:
            async def revert() -> str:
                await run("powercfg", "/setactive", before.guid, timeout=10)
                return f"Back to {before.name}."
            self.ctx.undo.push(f"the power plan change (back to {before.name})", revert)
        return f"Switched to the {target.name} plan."

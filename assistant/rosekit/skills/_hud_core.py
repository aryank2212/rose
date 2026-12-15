"""Pure helpers for the HUD, boot sequence and welcome back (no Skill here).

Everything that decides *what* to show or say lives in small functions that
take plain values, so it can be tested without a screen, a GPU or a network.
The readers at the bottom do the little bits of I/O (proc files, nvidia-smi,
open-meteo) and always return None when something isn't available.
"""

from __future__ import annotations

import asyncio
import glob
import shutil
import socket
import time
from datetime import datetime
from pathlib import Path
from typing import Any

# -- formatting ------------------------------------------------------------------


def clock_text(now: datetime) -> str:
    """'6:42 PM' without the Windows-breaking %-I."""
    return f"{now:%I:%M}".lstrip("0") + f" {now:%p}"


def plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def duration_words(seconds: float) -> str:
    """'2 hours and 5 minutes', '50 minutes', '1 day and 3 hours'."""
    minutes = max(0, int(round(seconds / 60)))
    days, rest = divmod(minutes, 1440)
    hours, mins = divmod(rest, 60)
    if days:
        return plural(days, "day") + (f" and {plural(hours, 'hour')}" if hours else "")
    if hours:
        return plural(hours, "hour") + (f" and {plural(mins, 'minute')}" if mins else "")
    return plural(mins, "minute")


def countdown(seconds: float) -> str:
    """Compact mission countdown: 'T-2d 4h', 'T-5h 12m', 'T-12m', 'T-0'."""
    if seconds <= 0:
        return "T-0"
    minutes = int(seconds // 60)
    days, rest = divmod(minutes, 1440)
    hours, mins = divmod(rest, 60)
    if days:
        return f"T-{days}d {hours}h"
    if hours:
        return f"T-{hours}h {mins}m"
    return f"T-{max(mins, 1)}m"


# -- HUD state ---------------------------------------------------------------------


def _ring(key: str, label: str, value: float | None, text: str) -> dict[str, Any]:
    if value is not None:
        value = round(max(0.0, min(1.0, float(value))), 3)
    return {"key": key, "label": label, "value": value, "text": text}


def build_hud_state(
    now: datetime,
    cpu: float | None = None,
    gpu: dict[str, Any] | None = None,
    battery: dict[str, Any] | None = None,
    weather: dict[str, Any] | None = None,
    jobs: list[dict[str, Any]] | None = None,
    missions: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """The whole HUD as one JSON-able dict, from plain readings.

    cpu: percent 0..100. gpu: {"util": %, "temp": C}. battery: {"percent": %, "plugged": bool}.
    weather: {"temp": C, "desc": str}. jobs: JobBoard.snapshot(). missions: [{"name", "at"}] (epoch).
    """
    rings = [_ring("cpu", "CPU", None if cpu is None else cpu / 100, "n/a" if cpu is None else f"{round(cpu)}%")]

    if gpu and gpu.get("util") is not None:
        text = f"{round(gpu['util'])}%"
        if gpu.get("temp") is not None:
            text += f" {round(gpu['temp'])}°C"
        rings.append(_ring("gpu", "GPU", gpu["util"] / 100, text))
    elif gpu and gpu.get("temp") is not None:
        rings.append(_ring("gpu", "GPU", gpu["temp"] / 100, f"{round(gpu['temp'])}°C"))
    else:
        rings.append(_ring("gpu", "GPU", None, "n/a"))

    if battery and battery.get("percent") is not None:
        pct = battery["percent"]
        rings.append(_ring("battery", "BATTERY", pct / 100,
                           f"{round(pct)}%" + (" ⚡" if battery.get("plugged") else "")))
    else:
        rings.append(_ring("battery", "BATTERY", None, "AC"))

    if weather and weather.get("temp") is not None:
        t = float(weather["temp"])
        # -10 C reads as an empty ring, 45 C as a full one.
        rings.append(_ring("weather", "WEATHER", (t + 10) / 55, f"{round(t)}° {weather.get('desc', '')}".strip()))
    else:
        rings.append(_ring("weather", "WEATHER", None, "--"))

    rings.append(_ring("time", "TIME", (now.minute * 60 + now.second) / 3600, clock_text(now)))

    job_rows = []
    ordered = sorted(jobs or [], key=lambda j: j.get("status") != "running")  # running first, stable
    for j in ordered[:6]:
        job_rows.append({"title": str(j.get("title", ""))[:40], "progress": j.get("progress", 0),
                         "status": j.get("status", ""), "note": str(j.get("note", ""))[:40]})

    ts = now.timestamp()
    mission_rows = []
    for m in sorted(missions or [], key=lambda m: m.get("at", 0))[:3]:
        left = float(m.get("at", 0)) - ts
        mission_rows.append({"name": str(m.get("name", ""))[:32], "countdown": countdown(left),
                             "at": m.get("at"), "passed": left <= 0})

    return {
        "on": True,
        "time": clock_text(now),
        "date": f"{now:%a} {now.day} {now:%b}",
        "rings": rings,
        "jobs": job_rows,
        "missions": mission_rows,
        "updated": round(ts, 1),
    }


# -- boot sequence ------------------------------------------------------------------


def build_roll_call(
    owner: str,
    voice_ok: bool,
    failed: int = 0,
    homelab: bool | None = None,
    host: str = "",
    reminders_today: int | None = None,
    mission: dict[str, Any] | None = None,
    now: float | None = None,
) -> str:
    """'All systems online, Aryan. Voice ready. Homelab reachable. 3 reminders today.'"""
    who = f", {owner}" if owner else ""
    parts = [f"All systems online{who}." if failed == 0 else f"Systems online{who}."]
    parts.append("Voice ready." if voice_ok else "Voice is off.")
    if failed:
        parts.append(f"{plural(failed, 'skill')} didn't load.")
    if homelab is True:
        parts.append("Homelab reachable.")
    elif homelab is False:
        parts.append(f"Homelab {host} isn't answering." if host else "Homelab isn't answering.")
    if reminders_today:
        parts.append(f"{plural(reminders_today, 'reminder')} today.")
    if mission and mission.get("at"):
        left = float(mission["at"]) - (now if now is not None else time.time())
        if left > 0:
            parts.append(f"{mission.get('name', 'Next mission')} in {duration_words(left)}.")
    return " ".join(parts)


def reminders_today(items: list[dict[str, Any]], now: datetime) -> int:
    """How many reminders (basics skill items, {'at': epoch}) fall on today's date."""
    today = now.date()
    n = 0
    for r in items or []:
        try:
            if datetime.fromtimestamp(float(r["at"])).date() == today and float(r["at"]) >= now.timestamp():
                n += 1
        except (KeyError, TypeError, ValueError, OSError):
            continue
    return n


# -- welcome back ----------------------------------------------------------------

KIND_WORDS = {"message": "message", "email": "email", "reminder": "reminder", "brief": "brief", "system": "alert"}


def notice_counts(notices: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for n in notices:
        word = KIND_WORDS.get(str(n.get("kind", "system")), "alert")
        counts[word] = counts.get(word, 0) + 1
    return counts


def build_welcome_line(owner: str, away_seconds: float, notices: list[dict[str, Any]]) -> str:
    """One line on what happened while the owner was away."""
    who = f", {owner}" if owner else ""
    head = f"Welcome back{who}. You were away {duration_words(away_seconds)}"
    if not notices:
        return head + " and nothing came in."
    counts = notice_counts(notices)
    order = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    bits = [plural(c, w) for w, c in order]
    listed = bits[0] if len(bits) == 1 else ", ".join(bits[:-1]) + " and " + bits[-1]
    return f"{head}; {listed} came in."


# -- phone HUD ---------------------------------------------------------------------


def lan_ip() -> str:
    """This laptop's address on the home network (UDP connect sends no packet)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 80))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def phone_link(ip: str, port: int, key: str) -> str:
    return f"http://{ip}:{port}/p/hud?key={key}"


# -- readings ---------------------------------------------------------------------


def parse_proc_stat(text: str) -> tuple[int, int] | None:
    """(busy, total) jiffies from the first line of /proc/stat."""
    for line in text.splitlines():
        if line.startswith("cpu "):
            nums = [int(x) for x in line.split()[1:]]
            if len(nums) < 4:
                return None
            idle = nums[3] + (nums[4] if len(nums) > 4 else 0)
            total = sum(nums[:8])
            return total - idle, total
    return None


def cpu_percent_between(prev: tuple[int, int] | None, cur: tuple[int, int] | None) -> float | None:
    if not prev or not cur:
        return None
    busy, total = cur[0] - prev[0], cur[1] - prev[1]
    if total <= 0:
        return None
    return max(0.0, min(100.0, 100.0 * busy / total))


def parse_nvidia_smi(out: str) -> dict[str, Any] | None:
    """'35, 61' -> {'util': 35.0, 'temp': 61.0} (first GPU)."""
    line = (out or "").strip().splitlines()[:1]
    if not line:
        return None
    parts = [p.strip() for p in line[0].split(",")]
    try:
        util = float(parts[0])
        temp = float(parts[1]) if len(parts) > 1 else None
    except (ValueError, IndexError):
        return None
    return {"util": util, "temp": temp}


def parse_weather(data: dict[str, Any]) -> dict[str, Any] | None:
    cur = (data or {}).get("current") or {}
    if cur.get("temperature_2m") is None:
        return None
    try:
        from .brief import WEATHER_CODES  # noqa: PLC0415 - shared words for weather codes
    except Exception:  # noqa: BLE001
        WEATHER_CODES = {}  # noqa: N806
    try:
        code = int(cur.get("weather_code", -1))
    except (TypeError, ValueError):
        code = -1
    return {"temp": float(cur["temperature_2m"]), "desc": WEATHER_CODES.get(code, "")}


class CpuReader:
    """CPU percent: psutil when present, else /proc/stat between two calls."""

    def __init__(self, stat_path: str = "/proc/stat") -> None:
        self.stat_path = stat_path
        self.prev: tuple[int, int] | None = None

    def read(self) -> float | None:
        try:
            import psutil  # noqa: PLC0415

            return float(psutil.cpu_percent(interval=None))
        except Exception:  # noqa: BLE001 - not installed, or no permission
            pass
        try:
            cur = parse_proc_stat(Path(self.stat_path).read_text())
        except OSError:
            return None
        value = cpu_percent_between(self.prev, cur)
        self.prev = cur
        return value


def read_battery() -> dict[str, Any] | None:
    try:
        import psutil  # noqa: PLC0415

        b = psutil.sensors_battery()
        if b is not None:
            return {"percent": float(b.percent), "plugged": bool(b.power_plugged)}
        return None
    except Exception:  # noqa: BLE001
        pass
    for base in sorted(glob.glob("/sys/class/power_supply/BAT*")):
        try:
            pct = float(Path(base, "capacity").read_text().strip())
            status = Path(base, "status").read_text().strip().lower()
        except (OSError, ValueError):
            continue
        return {"percent": pct, "plugged": status in ("charging", "full", "not charging")}
    return None


def read_sys_gpu() -> dict[str, Any] | None:
    """AMD / Intel GPUs through /sys (no extra programs)."""
    for dev in sorted(glob.glob("/sys/class/drm/card[0-9]/device")):
        util = temp = None
        try:
            util = float(Path(dev, "gpu_busy_percent").read_text().strip())
        except (OSError, ValueError):
            pass
        for t in sorted(glob.glob(f"{dev}/hwmon/hwmon*/temp1_input")):
            try:
                temp = float(Path(t).read_text().strip()) / 1000
                break
            except (OSError, ValueError):
                continue
        if util is not None or temp is not None:
            return {"util": util, "temp": temp}
    return None


class GpuReader:
    """nvidia-smi (every few seconds at most), else /sys, else None."""

    def __init__(self, every: float = 5.0) -> None:
        self.every = every
        self.cached: dict[str, Any] | None = None
        self.at = 0.0
        self.nvidia = shutil.which("nvidia-smi") is not None

    async def read(self) -> dict[str, Any] | None:
        if time.monotonic() - self.at < self.every:
            return self.cached
        self.at = time.monotonic()
        value = None
        if self.nvidia:
            from ..desktop.base import run  # noqa: PLC0415

            try:
                code, out, _ = await run("nvidia-smi", "--query-gpu=utilization.gpu,temperature.gpu",
                                         "--format=csv,noheader,nounits", timeout=2)
            except Exception:  # noqa: BLE001
                code, out = 1, ""
            value = parse_nvidia_smi(out) if code == 0 else None
            if value is None:
                self.nvidia = False  # don't keep starting a broken program
        if value is None:
            value = read_sys_gpu()
        self.cached = value
        return value


class WeatherCache:
    """open-meteo current weather, fetched at most every 15 minutes."""

    def __init__(self, every: float = 900.0) -> None:
        self.every = every
        self.value: dict[str, Any] | None = None
        self.at = -1e9
        self.busy = False

    def due(self) -> bool:
        return not self.busy and time.monotonic() - self.at >= self.every

    async def refresh(self, lat: float, lon: float) -> dict[str, Any] | None:
        self.busy = True
        try:
            import httpx  # noqa: PLC0415

            async with httpx.AsyncClient(timeout=8) as c:
                r = await c.get("https://api.open-meteo.com/v1/forecast", params={
                    "latitude": lat, "longitude": lon, "current": "temperature_2m,weather_code",
                    "timezone": "auto"})
                value = parse_weather(r.json())
            if value:
                self.value = value
        except Exception:  # noqa: BLE001 - offline is fine, the ring just shows --
            pass
        finally:
            self.at = time.monotonic()
            self.busy = False
        return self.value


# -- speaking outside a conversation ----------------------------------------------------


async def speak_aside(ctx: Any, text: str, wait: float = 20.0) -> bool:
    """Say one line when Rose isn't busy, then put her voice state back as it was.

    Waits (up to ``wait`` seconds) while she's thinking or speaking, never talks while muted,
    and doesn't leave her stuck in "speaking" after a line nobody asked a question for.
    """
    from ..core.state import Mode  # noqa: PLC0415

    deadline = time.monotonic() + wait
    while ctx.state.mode in (Mode.THINKING, Mode.SPEAKING) and time.monotonic() < deadline:
        await asyncio.sleep(0.25)
    before = ctx.state.mode
    if before not in (Mode.ASLEEP, Mode.LISTENING):
        return False
    await ctx.say(text)
    if ctx.state.mode is Mode.SPEAKING:
        try:
            ctx.state.to(before, "aside done")
            ctx.show(before.value, "")
        except Exception:  # noqa: BLE001, S110
            pass
    return True


def missed_details(notices: list[dict[str, Any]], limit: int = 3) -> list[str]:
    """Short English lines about what came in, newest first: reminders and alerts by their text,
    messages only by who sent them (their words stay on the screen and in the inbox)."""
    from ..core.english import is_english  # noqa: PLC0415

    out = []
    for n in sorted(notices, key=lambda n: n.get("ts", 0), reverse=True):
        kind = str(n.get("kind", "system"))
        if kind == "message" or n.get("sender"):
            who = str(n.get("sender") or "someone")[:40]
            app = str(n.get("app") or "")
            line = f"A message from {who}" + (f" on {app}" if app else "") + "."
        else:
            text = " ".join(str(n.get("text", "")).split())
            if not text or not is_english(text):
                continue
            line = text if len(text) <= 90 else text[:87].rsplit(" ", 1)[0] + "..."
        if line not in out:
            out.append(line)
        if len(out) >= limit:
            break
    return out

"""The PC's health, watched so you hear about trouble before it bites: a disk filling up, memory running out.

A disk past 90% is mentioned once (and again past 97%), with what is taking the space and a cleanup plan. Nothing
is deleted here: the plan lists caches and build folders with their sizes, and removing any of them goes through
the usual approval. Memory nearly exhausted is mentioned too. One warning per problem per day.
"""
import asyncio
import json
import logging
import os
import shutil
import subprocess
import time
from pathlib import Path

import config

log = logging.getLogger("rose.health")
STATE = Path(os.environ.get("ROSE_HEALTH_STATE") or config.STATE_DIR / "health.json")
DISK_WARN, DISK_CRIT = 90, 97          # percent used
MEM_WARN = 95                          # percent of memory in use (counting what the kernel could free)
LOOP_S = 300
CPU_HOT, GPU_HOT = 92, 85                 # degrees C, held for two checks in a row before a warning
BATTERY_WORN = 80                         # percent of its design capacity left
HOME = Path.home()
# Caches that only cost a re-download or a rebuild when removed: (label, path, why it is safe)
CACHES = [
    ("package caches", HOME / ".cache", "apps re-create their caches"),
    ("npm cache", HOME / ".npm" / "_cacache", "npm downloads packages again when needed"),
    ("Cargo registry cache", HOME / ".cargo" / "registry" / "cache", "Cargo downloads crates again when needed"),
    ("pip cache", HOME / ".cache" / "pip", "pip downloads packages again when needed"),
    ("Trash", HOME / ".local" / "share" / "Trash", "files you already deleted"),
    ("old journal logs", Path("/var/log/journal"), "journalctl --vacuum-time=2weeks keeps recent logs (needs sudo)"),
]


def disks() -> list[dict]:
    """The disks his files live on (home, and / when it is another one)."""
    out, seen = [], set()
    for p in (HOME, Path("/")):
        try:
            st = os.statvfs(p)
            dev = os.stat(p).st_dev
        except OSError:
            continue
        if dev in seen:
            continue
        seen.add(dev)
        total = st.f_blocks * st.f_frsize
        free = st.f_bavail * st.f_frsize
        used = total - st.f_bfree * st.f_frsize
        out.append({"path": str(p), "total": total, "free": free, "pct": round(100 * used / total) if total else 0})
    return out


def memory_pct() -> int | None:
    try:
        info = dict(line.split(":", 1) for line in Path("/proc/meminfo").read_text().splitlines() if ":" in line)
        total = int(info["MemTotal"].split()[0])
        avail = int(info["MemAvailable"].split()[0])
        return round(100 * (total - avail) / total)
    except (OSError, KeyError, ValueError):
        return None


def gb(b: float) -> str:
    return f"{b / 1e9:.1f} GB" if b >= 1e9 else f"{b / 1e6:.0f} MB"


def du(path: Path, timeout: float = 30) -> int:
    try:
        r = subprocess.run(["du", "-sxb", str(path)], capture_output=True, text=True, timeout=timeout)
        return int(r.stdout.split()[0]) if r.stdout else 0
    except (OSError, subprocess.TimeoutExpired, ValueError, IndexError):
        return 0


def largest(path: Path = HOME, n: int = 8, timeout: float = 60) -> list[tuple[int, str]]:
    """The biggest folders directly inside `path` (read-only)."""
    try:
        r = subprocess.run(["du", "-xb", "--max-depth=1", str(path)], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return []
    rows = []
    for line in r.stdout.splitlines():
        size, _, p = line.partition("\t")
        if p and p != str(path) and size.isdigit():
            rows.append((int(size), p))
    return sorted(rows, reverse=True)[:n]


def build_folders(root: Path = HOME / "Projects", limit: int = 8) -> list[tuple[int, str]]:
    """Rust `target/` and similar build output in his projects: rebuilt by the next build."""
    found = []
    if not root.is_dir():
        return found
    for name in ("target", "node_modules", "dist", ".next", "build"):
        try:
            r = subprocess.run(["find", str(root), "-maxdepth", "4", "-type", "d", "-name", name, "-prune"],
                               capture_output=True, text=True, timeout=20)
        except (OSError, subprocess.TimeoutExpired):
            continue
        for p in r.stdout.splitlines()[:20]:
            found.append((du(Path(p), 20), p))
    return sorted((x for x in found if x[0] > 50e6), reverse=True)[:limit]


def cleanup_plan() -> str:
    """What could be removed to free space, biggest first, each with why it is safe. Nothing is removed here."""
    rows = []
    for label, p, why in CACHES:
        if p.exists():
            size = du(p)
            if size > 100e6:
                rows.append((size, f"{label} ({p}): {gb(size)} - {why}"))
    for size, p in build_folders():
        rows.append((size, f"build output {p}: {gb(size)} - the next build makes it again"))
    rows.sort(reverse=True)
    if not rows:
        return "I found no caches or build folders worth removing."
    total = sum(s for s, _ in rows)
    return (f"Could free about {gb(total)} (nothing removed yet; each needs your yes):\n"
            + "\n".join(f"- {r}" for _, r in rows[:10]))


def status_text(details: bool = False) -> str:
    parts = []
    for d in disks():
        parts.append(f"{d['path']}: {d['pct']}% used, {gb(d['free'])} free")
    m = memory_pct()
    if m is not None:
        parts.append(f"memory {m}% in use")
    t = temps()
    if t:
        parts.append(", ".join(f"{k.upper()} {v:.0f}°C" for k, v in t.items()))
    bh = battery_health()
    if bh is not None:
        parts.append(f"battery health {bh}%")
    out = "; ".join(parts) + "."
    if details:
        big = largest()
        if big:
            out += "\nBiggest folders in your home: " + ", ".join(f"{Path(p).name} {gb(s)}" for s, p in big[:6]) + "."
        out += "\n" + cleanup_plan()
    return out


def temps() -> dict:
    """{'cpu': C, 'gpu': C} where they can be read (lm-sensors, nvidia-smi)."""
    out = {}
    try:
        r = subprocess.run(["sensors", "-j"], capture_output=True, text=True, timeout=5)
        for chip, v in json.loads(r.stdout or "{}").items():
            if chip.startswith(("k10temp", "coretemp", "zenpower")):
                for name, x in v.items():
                    if isinstance(x, dict) and name in ("Tctl", "Tdie", "Package id 0"):
                        out["cpu"] = max(out.get("cpu", 0), next(float(t) for k, t in x.items() if k.endswith("_input")))
    except (OSError, ValueError, StopIteration, subprocess.TimeoutExpired):
        pass
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=temperature.gpu", "--format=csv,noheader"],
                           capture_output=True, text=True, timeout=5)
        if r.returncode == 0 and r.stdout.strip():
            out["gpu"] = float(r.stdout.split()[0])
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return out


def battery_health() -> int | None:
    """Percent of its design capacity the battery still holds (None without a battery)."""
    for b in Path("/sys/class/power_supply").glob("BAT*"):
        for full, design in (("energy_full", "energy_full_design"), ("charge_full", "charge_full_design")):
            try:
                f, d = int((b / full).read_text()), int((b / design).read_text())
                if d > 0:
                    return min(100, round(100 * f / d))
            except (OSError, ValueError):
                continue
    return None


def top_cpu() -> str:
    """The process using the most CPU right now, e.g. 'chrome (180%)'."""
    try:
        r = subprocess.run(["ps", "-eo", "comm,%cpu", "--sort=-%cpu", "--no-headers"], capture_output=True, text=True, timeout=5)
        name, pct = r.stdout.splitlines()[0].rsplit(None, 1)
        return f"{name.strip()} ({float(pct):.0f}%)"
    except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
        return ""


_hot = {"cpu": 0, "gpu": 0}


def problems() -> list[tuple[str, str]]:
    """(key, sentence) for each thing worth a warning now. The key says which warning, so each is given once a day."""
    out = []
    for d in disks():
        if d["pct"] >= DISK_CRIT:
            out.append((f"disk:{d['path']}:crit", f"The disk with {d['path']} is {d['pct']}% full: only {gb(d['free'])} left. "
                                                   "Builds and saving files will fail soon."))
        elif d["pct"] >= DISK_WARN:
            out.append((f"disk:{d['path']}:warn", f"The disk with {d['path']} is {d['pct']}% full ({gb(d['free'])} left)."))
    m = memory_pct()
    if m is not None and m >= MEM_WARN:
        out.append(("memory", f"Memory is {m}% in use; apps may slow down or be closed."))
    t = temps()
    for part, limit in (("cpu", CPU_HOT), ("gpu", GPU_HOT)):
        _hot[part] = _hot[part] + 1 if t.get(part, 0) >= limit else 0
        if _hot[part] >= 2:                                   # hot for two checks in a row, not a moment's spike
            busy = top_cpu()
            out.append((f"hot:{part}", f"The {part.upper()} has been running hot ({t[part]:.0f}°C)"
                        + (f"; the busiest program is {busy}, closing it would help" if busy else "") + "."))
    bh = battery_health()
    if bh is not None and bh < BATTERY_WORN:
        out.append(("battery", f"The battery holds {bh}% of what it did when new; it's wearing out (a replacement would help, "
                               "and keeping it between 20% and 80% slows this)."))
    return out


def due(found: list[tuple[str, str]], state: dict, today: str) -> list[tuple[str, str]]:
    return [(k, s) for k, s in found if state.get(k) != today]


def _load() -> dict:
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {}


def _save(d: dict):
    try:
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps(d))
    except OSError:
        pass                                              # a full disk can't take this either: warn again, that's all


async def run(a):
    await asyncio.sleep(120)
    while True:
        try:
            found = await asyncio.to_thread(problems)
            state, today = _load(), time.strftime("%Y-%m-%d")
            new = due(found, state, today)
            if new:
                for k, _ in new:
                    state[k] = today
                _save(state)
                import analytics
                analytics.record("notice", "health", True, 0, ", ".join(k for k, _ in new))
                plan = await asyncio.to_thread(cleanup_plan) if any(k.startswith("disk") for k, _ in new) else ""
                await a.notify("[System health, not a request] " + " ".join(s for _, s in new)
                               + (f"\n{plan}\nTell him in one or two short sentences and offer to clean up; remove nothing "
                                  "unless he says which, and only through the usual approval." if plan else
                                  " Tell him in one short sentence."))
        except Exception as e:                            # noqa: BLE001
            log.warning("health check: %s", str(e)[:120])
        await asyncio.sleep(LOOP_S)

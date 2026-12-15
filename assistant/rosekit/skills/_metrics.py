"""Shared helpers for the metrics recorder, voice charts, power bill and
battery forecast: a compact CSV of samples in Rose's data folder, readers
for this computer's sensors, and the pure maths (energy, slopes, periods).

No Skill subclass lives here, so the skill loader skips this file.
"""

from __future__ import annotations

import csv
import glob
import io
import re
import shutil
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterable

from ..core.paths import data_dir

# New columns go at the end: older files (and their header) stay readable, a
# missing column just means no data for it.
FIELDS = ["ts", "cpu", "ram", "gpu_temp", "battery", "plugged", "laptop_w", "anton_w", "cpu_temp"]


# -- the CSV store ------------------------------------------------------------------------
def metrics_path() -> Path:
    return data_dir() / "metrics.csv"


def format_row(sample: dict) -> str:
    """One compact CSV line; missing values stay empty."""
    out = []
    for f in FIELDS:
        v = sample.get(f)
        if v is None or v == "":
            out.append("")
        elif f == "ts":
            out.append(str(int(v)))
        elif isinstance(v, bool):
            out.append("1" if v else "0")
        else:
            out.append(f"{float(v):.1f}".rstrip("0").rstrip("."))
    return ",".join(out)


def parse_rows(text: str) -> list[dict]:
    """Rows of the metrics CSV as dicts of floats (None for empty)."""
    rows = []
    reader = csv.reader(io.StringIO(text))
    header = None
    for parts in reader:
        if not parts:
            continue
        if parts[0] == "ts":
            header = parts
            continue
        names = header or FIELDS
        if len(parts) > len(names) and FIELDS[: len(names)] == list(names):
            names = FIELDS  # rows appended after an upgrade to a file with an older header
        row: dict = {}
        try:
            for name, val in zip(names, parts):
                row[name] = float(val) if val != "" else None
        except ValueError:
            continue
        if row.get("ts") is None:
            continue
        rows.append(row)
    return rows


def append_sample(sample: dict, path: Path | None = None) -> None:
    path = path or metrics_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists() or path.stat().st_size == 0
    with path.open("a", encoding="utf-8", newline="") as f:
        if new:
            f.write(",".join(FIELDS) + "\n")
        f.write(format_row(sample) + "\n")


def load_rows(start: float = 0.0, end: float | None = None, path: Path | None = None) -> list[dict]:
    path = path or metrics_path()
    if not path.exists():
        return []
    rows = parse_rows(path.read_text(encoding="utf-8", errors="ignore"))
    return [r for r in rows if r["ts"] >= start and (end is None or r["ts"] <= end)]


def keep_recent(text: str, cutoff: float) -> str:
    """The CSV text without rows older than cutoff (pure)."""
    lines = text.splitlines()
    out = [",".join(FIELDS)]
    for line in lines:
        if not line or line.startswith("ts"):
            continue
        head = line.split(",", 1)[0]
        try:
            if float(head) >= cutoff:
                out.append(line)
        except ValueError:
            continue
    return "\n".join(out) + "\n"


def rotate(keep_days: int = 30, path: Path | None = None, now: float | None = None) -> int:
    """Drop samples older than keep_days. Returns how many rows were dropped."""
    path = path or metrics_path()
    if not path.exists():
        return 0
    text = path.read_text(encoding="utf-8", errors="ignore")
    kept = keep_recent(text, (now or time.time()) - keep_days * 86400)
    dropped = (len([ln for ln in text.splitlines() if ln and not ln.startswith("ts")])
               - len(kept.splitlines()) + 1)
    if dropped > 0:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(kept, encoding="utf-8")
        tmp.replace(path)
    return max(0, dropped)


# -- pure parsers for /proc and /sys ------------------------------------------------------
def parse_proc_stat(text: str) -> tuple[int, int] | None:
    """(busy, total) jiffies from the first line of /proc/stat."""
    for line in text.splitlines():
        if line.startswith("cpu "):
            nums = [int(x) for x in line.split()[1:] if x.isdigit()]
            if len(nums) < 4:
                return None
            idle = nums[3] + (nums[4] if len(nums) > 4 else 0)
            total = sum(nums[:8])
            return total - idle, total
    return None


def cpu_percent_between(a: tuple[int, int], b: tuple[int, int]) -> float | None:
    dt = b[1] - a[1]
    if dt <= 0:
        return None
    return max(0.0, min(100.0, 100.0 * (b[0] - a[0]) / dt))


def parse_meminfo(text: str) -> float | None:
    """RAM use in percent from /proc/meminfo."""
    vals = {}
    for line in text.splitlines():
        m = re.match(r"(\w+):\s+(\d+)", line)
        if m:
            vals[m.group(1)] = int(m.group(2))
    total, avail = vals.get("MemTotal"), vals.get("MemAvailable")
    if not total or avail is None:
        return None
    return round(100.0 * (total - avail) / total, 1)


def watts_from_supply(power_now: str = "", current_now: str = "", voltage_now: str = "") -> float | None:
    """Battery draw in watts from /sys power_supply values (micro-units)."""
    try:
        if power_now.strip():
            w = int(power_now) / 1e6
            return w if w > 0 else None
        if current_now.strip() and voltage_now.strip():
            w = int(current_now) * int(voltage_now) / 1e12
            return w if w > 0 else None
    except ValueError:
        return None
    return None


def estimate_watts(load_pct: float | None, full_watts: float, idle_share: float = 0.3) -> float:
    """Rough draw from CPU load: an idle floor plus a share that grows with load."""
    load = max(0.0, min(100.0, load_pct or 0.0)) / 100.0
    return round(full_watts * (idle_share + (1 - idle_share) * load), 1)


def parse_anton_power(text: str) -> dict:
    """Parse the output of ANTON_POWER_CMD: RAPL energy, its wrap range, load and CPU count."""
    out: dict = {"energy_uj": None, "max_uj": None, "load": None}
    for line in text.splitlines():
        key, _, val = line.partition("=")
        val = val.strip()
        if key == "E" and val.isdigit():
            out["energy_uj"] = int(val)
        elif key == "M" and val.isdigit():
            out["max_uj"] = int(val)
        elif key == "L":
            parts = val.split()
            try:
                load1, ncpu = float(parts[0]), int(parts[-1])
                out["load"] = max(0.0, min(100.0, 100.0 * load1 / max(1, ncpu)))
            except (ValueError, IndexError):
                pass
    return out


ANTON_POWER_CMD = (
    "echo E=$(cat /sys/class/powercap/intel-rapl:0/energy_uj 2>/dev/null); "
    "echo M=$(cat /sys/class/powercap/intel-rapl:0/max_energy_range_uj 2>/dev/null); "
    "echo L=$(cut -d' ' -f1 /proc/loadavg) $(nproc)"
)


def rapl_watts(prev: tuple[float, int] | None, now: tuple[float, int], max_uj: int | None = None) -> float | None:
    """Average watts between two (time, energy_uj) RAPL readings, handling the counter wrap."""
    if prev is None:
        return None
    dt = now[0] - prev[0]
    if dt <= 0:
        return None
    de = now[1] - prev[1]
    if de < 0:
        if not max_uj:
            return None
        de += max_uj
    return round(de / 1e6 / dt, 1)


# -- energy and projections ---------------------------------------------------------------
def integrate_kwh(samples: Iterable[tuple[float, float]], max_gap: float = 1800.0) -> tuple[float, float]:
    """Trapezoid energy in kWh from (time, watts) samples, and the seconds covered.

    Gaps longer than max_gap (sleep, Rose off) are not bridged.
    """
    pts = sorted((t, w) for t, w in samples if w is not None)
    wh, covered = 0.0, 0.0
    for (t0, w0), (t1, w1) in zip(pts, pts[1:]):
        dt = t1 - t0
        if 0 < dt <= max_gap:
            wh += (w0 + w1) / 2 * dt / 3600
            covered += dt
    return wh / 1000, covered


def month_bounds(now: datetime) -> tuple[datetime, datetime]:
    start = datetime(now.year, now.month, 1)
    end = datetime(now.year + (now.month == 12), now.month % 12 + 1, 1)
    return start, end


def project_month(kwh: float, covered: float, elapsed: float, month_len: float, always_on: bool) -> tuple[float, float]:
    """(kWh so far, kWh for the whole month).

    always_on (a server): the average draw while measured fills the gaps.
    Otherwise (a laptop): gaps count as off, and the month scales by time elapsed.
    """
    if elapsed <= 0 or month_len <= 0:
        return kwh, kwh
    if always_on:
        if covered <= 0:
            return kwh, kwh
        avg_kw = kwh / (covered / 3600)
        return avg_kw * elapsed / 3600, avg_kw * month_len / 3600
    return kwh, kwh * month_len / elapsed


CURRENCY_WORDS = {"₹": "rupees", "rs": "rupees", "inr": "rupees", "$": "dollars", "usd": "dollars",
                  "€": "euros", "eur": "euros", "£": "pounds", "gbp": "pounds", "¥": "yen"}


def currency_word(currency: str) -> str:
    """How to say a currency symbol: "₹" is "rupees"."""
    return CURRENCY_WORDS.get(currency.strip().lower(), currency.strip())


def money_words(amount: float, currency: str) -> str:
    return f"{amount:,.0f} {currency_word(currency)}".strip()


# -- battery --------------------------------------------------------------------------------
def discharge_slope(points: Iterable[tuple[float, float]]) -> float | None:
    """Least-squares battery slope in percent per hour from (time, percent); None if not falling."""
    pts = [(t, p) for t, p in points if p is not None]
    if len(pts) < 2:
        return None
    n = len(pts)
    mt = sum(t for t, _ in pts) / n
    mp = sum(p for _, p in pts) / n
    var = sum((t - mt) ** 2 for t, _ in pts)
    if var <= 0:
        return None
    slope = sum((t - mt) * (p - mp) for t, p in pts) / var * 3600
    return slope if slope < 0 else None


def recent_discharge(rows: list[dict], now: float, window: float = 5400) -> list[tuple[float, float]]:
    """The latest unbroken run of on-battery samples within the window."""
    run: list[tuple[float, float]] = []
    for r in sorted(rows, key=lambda r: r["ts"]):
        if r["ts"] < now - window:
            continue
        if r.get("battery") is None:
            continue
        if r.get("plugged") == 1:
            run = []
            continue
        run.append((r["ts"], r["battery"]))
    return run


def hours_words(hours: float) -> str:
    total = max(0, round(hours * 60))
    h, m = divmod(total, 60)
    if h and m:
        return f"{h} hour{'s' * (h != 1)} {m} minute{'s' * (m != 1)}"
    if h:
        return f"{h} hour{'s' * (h != 1)}"
    return f"{m} minute{'s' * (m != 1)}"


# -- processes --------------------------------------------------------------------------------
def parse_ps(text: str, n: int = 3) -> list[tuple[str, float]]:
    """Top programs from `ps -eo comm,%cpu --sort=-%cpu`, merged by name."""
    totals: dict[str, float] = {}
    for line in text.splitlines():
        parts = line.strip().rsplit(None, 1)
        if len(parts) != 2:
            continue
        try:
            totals[parts[0]] = totals.get(parts[0], 0.0) + float(parts[1])
        except ValueError:
            continue
    return sorted(totals.items(), key=lambda kv: -kv[1])[:n]


def parse_tasklist(text: str, n: int = 3) -> list[tuple[str, float]]:
    """Top programs by memory (MB) from `tasklist /fo csv /nh`, merged by name."""
    totals: dict[str, float] = {}
    for parts in csv.reader(io.StringIO(text)):
        if len(parts) < 5:
            continue
        digits = re.sub(r"[^\d]", "", parts[4])
        if not digits:
            continue
        name = re.sub(r"\.exe$", "", parts[0], flags=re.IGNORECASE)
        totals[name] = totals.get(name, 0.0) + int(digits) / 1024
    return sorted(totals.items(), key=lambda kv: -kv[1])[:n]


# -- power plans ----------------------------------------------------------------------------
@dataclass
class PowerPlan:
    guid: str
    name: str
    active: bool


def parse_powercfg_list(text: str) -> list[PowerPlan]:
    """Plans from `powercfg /list` (the active one ends with *)."""
    plans = []
    for line in text.splitlines():
        m = re.search(r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})"
                      r"\s*\(([^)]*)\)\s*(\*)?", line)
        if m:
            plans.append(PowerPlan(m.group(1).lower(), m.group(2).strip(), bool(m.group(3))))
    return plans


SAVER_GUID = "a1841308-3541-4fab-bc81-f71556f20b4a"
BALANCED_GUID = "381b4222-f694-41f0-9685-ff5bb260df2e"


def pick_plan(plans: list[PowerPlan], saver: bool) -> PowerPlan | None:
    want_guid = SAVER_GUID if saver else BALANCED_GUID
    words = ("saver", "power saving", "battery") if saver else ("balanced",)
    for p in plans:
        if p.guid == want_guid:
            return p
    for p in plans:
        if any(w in p.name.lower() for w in words):
            return p
    return None


# -- period phrases -------------------------------------------------------------------------
_NUM_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "ten": 10,
              "twelve": 12, "fourteen": 14, "thirty": 30, "a": 1, "an": 1}


def parse_period(phrase: str, now: datetime, default: str = "today") -> tuple[datetime, datetime, str]:
    """(start, end, spoken label) for phrases like today, this week, last 3 days, this month."""
    p = (phrase or default).lower().strip()
    midnight = datetime(now.year, now.month, now.day)
    m = re.search(r"(?:last|past|previous)\s+(\d+|[a-z]+)\s+(hour|day|week|month)s?", p)
    if m:
        n = int(m.group(1)) if m.group(1).isdigit() else _NUM_WORDS.get(m.group(1))
        if n:
            unit = {"hour": timedelta(hours=1), "day": timedelta(days=1), "week": timedelta(weeks=1),
                    "month": timedelta(days=30)}[m.group(2)]
            return now - n * unit, now, f"the last {n} {m.group(2)}{'s' * (n != 1)}"
    if re.search(r"\b(last|past|previous)\s+(hour|day|week|month)\b", p):
        unit = re.search(r"(hour|day|week|month)", p).group(1)  # type: ignore[union-attr]
        span = {"hour": timedelta(hours=1), "day": timedelta(days=1), "week": timedelta(weeks=1),
                "month": timedelta(days=30)}[unit]
        return now - span, now, f"the last {unit}"
    if "yesterday" in p:
        return midnight - timedelta(days=1), midnight, "yesterday"
    if "week" in p:
        start = midnight - timedelta(days=now.weekday())
        return start, now, "this week"
    if "month" in p:
        return datetime(now.year, now.month, 1), now, "this month"
    if "24 hours" in p:
        return now - timedelta(hours=24), now, "the last 24 hours"
    return midnight, now, "today"


METRICS = {
    "gpu_temp": ("GPU temperature", "degrees", ("gpu", "graphics", "temperature", "temp", "heat")),
    "cpu_temp": ("CPU temperature", "degrees", ("cpu temp", "processor temp", "cpu heat")),
    "cpu": ("CPU use", "percent", ("cpu", "processor", "load")),
    "ram": ("RAM use", "percent", ("ram", "memory")),
    "battery": ("battery", "percent", ("battery", "charge")),
    "laptop_w": ("laptop power draw", "watts", ("laptop power", "power draw", "watts", "laptop watt")),
    "anton_w": ("anton's power draw", "watts", ("anton", "server", "homelab")),
    "spending": ("spending", "", ("spend", "spent", "spending", "expense", "money")),
}


TEMP_WORDS = ("temperature", "temp", "heat", "hot", "thermal")


def names_gpu(what: str) -> bool:
    w = (what or "").lower()
    return bool(re.search(r"\b(gpu|graphics)\b", w))


def pick_metric(what: str) -> str | None:
    """The metric key for a spoken phrase. Plain "temperature" gives gpu_temp; the chart
    falls back to cpu_temp when there's no GPU data (see voice_charts)."""
    w = (what or "").lower()
    if (any(t in w for t in TEMP_WORDS) and re.search(r"\b(cpu|processor)\b", w)
            and not names_gpu(w)):
        return "cpu_temp"
    # Order matters: "anton power" is anton, "gpu temperature" is gpu.
    for key in ("spending", "anton_w", "laptop_w", "gpu_temp", "battery", "ram", "cpu"):
        if any(word in w for word in METRICS[key][2]):
            return key
    if "power" in w:
        return "laptop_w"
    return None


def series(rows: list[dict], field: str) -> list[tuple[float, float]]:
    return [(r["ts"], r[field]) for r in rows if r.get(field) is not None]


def stats(points: list[tuple[float, float]]) -> tuple[float, float, float] | None:
    vals = [v for _, v in points]
    if not vals:
        return None
    return min(vals), max(vals), sum(vals) / len(vals)


def daily_totals(items: Iterable[tuple[float, float]], start: datetime, end: datetime) -> list[tuple[float, float]]:
    """Sum amounts per local day from start up to (not including) end, one point per day
    (zeros included). The end is exclusive, like the spending query (at < end), so a period
    that ends at midnight ("yesterday") doesn't get an extra empty day."""
    day = datetime(start.year, start.month, start.day)
    sums: dict[datetime, float] = {}
    while day < end:
        sums[day] = 0.0
        day += timedelta(days=1)
    for at, amount in items:
        d = datetime.fromtimestamp(at)
        key = datetime(d.year, d.month, d.day)
        if key in sums:
            sums[key] += amount
    return [(k.timestamp(), v) for k, v in sorted(sums.items())]


# -- live readers (thin I/O) ------------------------------------------------------------------
def read_text(path: str) -> str:
    try:
        return Path(path).read_text().strip()
    except OSError:
        return ""


def hwmon_max_temp() -> float | None:
    best = None
    for f in glob.glob("/sys/class/hwmon/hwmon*/temp*_input"):
        v = read_text(f)
        if v.lstrip("-").isdigit():
            t = int(v) / 1000
            if 0 < t < 150:
                best = max(best or 0.0, t)
    return best


CPU_SENSORS = ("coretemp", "k10temp", "zenpower", "cpu_thermal", "cpu-thermal")
CPU_LABELS = ("package id 0", "tctl", "tdie", "cpu")


def pick_cpu_temp(temps: dict) -> float | None:
    """CPU temperature from psutil.sensors_temperatures(): the package / Tctl reading of
    coretemp, k10temp or cpu_thermal, else the hottest core of those sensors."""
    for name in CPU_SENSORS:
        entries = [e for e in (temps or {}).get(name) or [] if getattr(e, "current", None) is not None]
        vals = [(str(getattr(e, "label", "") or "").lower(), float(e.current)) for e in entries]
        vals = [(lab, v) for lab, v in vals if 0 < v < 150]
        if not vals:
            continue
        for want in CPU_LABELS:
            for lab, v in vals:
                if lab.startswith(want):
                    return v
        return max(v for _, v in vals)
    return None


def thermal_zone_cpu_temp(base: str = "/sys/class/thermal") -> float | None:
    """CPU temperature from /sys/class/thermal zones of type x86_pkg_temp or a cpu zone."""
    found = []
    for zone in sorted(glob.glob(f"{base}/thermal_zone*")):
        kind = read_text(f"{zone}/type").lower()
        if kind != "x86_pkg_temp" and "cpu" not in kind:
            continue
        v = read_text(f"{zone}/temp")
        if v.lstrip("-").isdigit():
            t = int(v) / 1000
            if 0 < t < 150:
                found.append((kind == "x86_pkg_temp", t))
    return max(found)[1] if found else None  # the package sensor first, else the hottest cpu zone


def battery_sysfs() -> dict | None:
    """Battery percent, plugged state and draw in watts from /sys (Linux)."""
    for b in sorted(glob.glob("/sys/class/power_supply/BAT*")):
        cap = read_text(f"{b}/capacity")
        if not cap.isdigit():
            continue
        status = read_text(f"{b}/status")
        plugged = status in ("Charging", "Full", "Not charging")
        watts = None
        if status == "Discharging":
            watts = watts_from_supply(read_text(f"{b}/power_now"), read_text(f"{b}/current_now"),
                                      read_text(f"{b}/voltage_now"))
        return {"battery": int(cap), "plugged": plugged, "watts": watts}
    return None


def has(cmd: str) -> bool:
    return shutil.which(cmd) is not None

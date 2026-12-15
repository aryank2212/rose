"""Where his screen time goes: the focused window, sampled every 15 s (Hyprland), counted by app or, in a browser, by
site (Instagram, YouTube, WhatsApp, GitHub…) and sorted into fun / work / talk. Time while he's away isn't counted.

One line each night at 22:30 ("4 h 10 m today: Instagram 2 h, coding 1 h 30 m"), no judgement. A soft limit for an
app ("Instagram 60 minutes") is mentioned once when it's passed. In ~/.local/state/rose/screentime.json (30 days).
"""
import asyncio
import datetime
import json
import logging
import os
import re
import subprocess
import threading
import time
from pathlib import Path

import config

log = logging.getLogger("rose.screentime")
PATH = Path(os.environ.get("ROSE_SCREENTIME") or config.STATE_DIR / "screentime.json")
EVERY_S = 15
KEEP_DAYS = 30
NIGHT_AT = (22, 30)
_lock = threading.Lock()

SITES = [("Instagram", r"instagram"), ("YouTube", r"youtube"), ("WhatsApp", r"whatsapp"), ("Netflix", r"netflix"),
         ("Reddit", r"reddit"), ("X", r"\bx\.com\b|twitter"), ("GitHub", r"github"), ("LeetCode", r"leetcode"),
         ("Claude", r"\bclaude\b"), ("ChatGPT", r"chatgpt"), ("Gmail", r"gmail|inbox"), ("Google Meet", r"\bmeet\b"),
         ("Spotify", r"spotify"), ("Discord", r"discord"), ("Prime Video", r"prime video"), ("Hotstar", r"hotstar")]
BROWSERS = re.compile(r"chrome|chromium|firefox|brave|zen|vivaldi|edge", re.I)
APPS = {"code": "VS Code", "cursor": "Cursor", "zed": "Zed", "kitty": "Terminal", "alacritty": "Terminal",
        "ghostty": "Terminal", "foot": "Terminal", "com.anthropic.claude": "Claude", "steam": "Steam", "obsidian": "Obsidian",
        "spotify": "Spotify", "discord": "Discord", "vlc": "VLC", "mpv": "mpv", "folio": "Folio", "rose-notch": ""}
KIND = {"Instagram": "fun", "YouTube": "fun", "Netflix": "fun", "Reddit": "fun", "X": "fun", "Prime Video": "fun",
        "Hotstar": "fun", "Steam": "fun", "VLC": "fun", "mpv": "fun", "Spotify": "fun", "WhatsApp": "talk",
        "Discord": "talk", "Gmail": "talk", "Google Meet": "talk", "VS Code": "work", "Cursor": "work", "Zed": "work",
        "Terminal": "work", "GitHub": "work", "LeetCode": "work", "Claude": "work", "ChatGPT": "work", "Obsidian": "work",
        "Folio": "work"}


def label(cls: str, title: str) -> str:
    """'google-chrome' + 'Reels • Instagram - Google Chrome' -> 'Instagram'."""
    c = (cls or "").lower()
    if BROWSERS.search(c):
        for name, pat in SITES:
            if re.search(pat, title or "", re.I):
                return name
        return "Browser"
    return APPS.get(c, (cls or "").split(".")[-1].title() or "")


def _load() -> dict:
    try:
        d = json.loads(PATH.read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(d: dict):
    PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(d))
    tmp.replace(PATH)


def add(app: str, secs: float, day: str | None = None):
    if not app:
        return
    day = day or datetime.date.today().isoformat()
    with _lock:
        d = _load()
        days = d.setdefault("days", {})
        days.setdefault(day, {})
        days[day][app] = days[day].get(app, 0) + secs
        for old in sorted(days)[:-KEEP_DAYS]:
            days.pop(old)
        _save(d)


def hm(secs: float) -> str:
    m = int(secs // 60)
    return f"{m // 60} h {m % 60} m" if m >= 60 else f"{m} m"


def today(day: str | None = None) -> str:
    day = day or datetime.date.today().isoformat()
    apps = _load().get("days", {}).get(day, {})
    total = sum(apps.values())
    if total < 60:
        return "Hardly any screen time counted today."
    kinds: dict[str, float] = {}
    for app, s in apps.items():
        kinds[KIND.get(app, "other")] = kinds.get(KIND.get(app, "other"), 0) + s
    top = sorted(apps.items(), key=lambda x: -x[1])[:4]
    return (f"{hm(total)} today: " + ", ".join(f"{a} {hm(s)}" for a, s in top) + ". By kind: "
            + ", ".join(f"{k} {hm(s)}" for k, s in sorted(kinds.items(), key=lambda x: -x[1])) + ".")


def week() -> str:
    days = _load().get("days", {})
    last = sorted(days)[-7:]
    if not last:
        return "No screen time counted yet."
    tot: dict[str, float] = {}
    for dd in last:
        for app, s in days[dd].items():
            tot[app] = tot.get(app, 0) + s
    allsec = sum(tot.values())
    return (f"Last {len(last)} days: {hm(allsec / len(last))} a day. Most: "
            + ", ".join(f"{a} {hm(s / len(last))}/day" for a, s in sorted(tot.items(), key=lambda x: -x[1])[:5]) + ".")


def set_limit(app: str, minutes) -> str:
    app = (app or "").strip()
    try:
        m = int(minutes)
    except (TypeError, ValueError):
        return "error: how many minutes a day?"
    name = next((n for n, _ in SITES if n.lower() == app.lower()), None) or next(
        (v for v in APPS.values() if v.lower() == app.lower()), app.title())
    with _lock:
        d = _load()
        if m <= 0:
            d.setdefault("limits", {}).pop(name, None)
        else:
            d.setdefault("limits", {})[name] = m
        _save(d)
    return f"I'll mention it once when {name} passes {m} minutes a day." if m > 0 else f"No limit on {name}."


def over_limits(day: str | None = None) -> list[str]:
    day = day or datetime.date.today().isoformat()
    d = _load()
    apps = d.get("days", {}).get(day, {})
    told = d.get("told", {}).get(day, [])
    return [f"{a} ({hm(apps.get(a, 0))}, limit {m} m)" for a, m in d.get("limits", {}).items()
            if apps.get(a, 0) >= m * 60 and a not in told]


def mark_told(apps: list[str], day: str | None = None):
    day = day or datetime.date.today().isoformat()
    with _lock:
        d = _load()
        d["told"] = {day: d.get("told", {}).get(day, []) + [x.split(" (")[0] for x in apps]}
        _save(d)


def focused() -> tuple[str, str]:
    r = subprocess.run(["hyprctl", "activewindow", "-j"], capture_output=True, text=True, timeout=3)
    w = json.loads(r.stdout or "{}") if r.returncode == 0 else {}
    return str(w.get("class") or ""), str(w.get("title") or "")


async def run(a):
    import predict
    await asyncio.sleep(20)
    night = ""
    while True:
        try:
            away = getattr(getattr(a, "away", None), "away", False)
            if not away:
                cls, title = await asyncio.to_thread(focused)
                add(label(cls, title), EVERY_S)
            over = over_limits()
            if over and predict.present(a):
                mark_told(over)
                await a.notify("[Screen time, not a request] He asked to hear when these pass his daily limit; say it once, "
                               "in a few friendly words, no lecture: " + "; ".join(over))
            now = datetime.datetime.now()
            if (now.hour, now.minute) >= NIGHT_AT and night != now.date().isoformat() and predict.present(a):
                night = now.date().isoformat()
                await a.notify("[Screen time today, not a request] Tell him in one line, no judgement: " + today())
        except (OSError, ValueError, subprocess.TimeoutExpired) as e:
            log.debug("screen time: %s", e)
        except Exception as e:                                       # noqa: BLE001
            log.warning("screen time: %s", str(e)[:120])
        await asyncio.sleep(EVERY_S)

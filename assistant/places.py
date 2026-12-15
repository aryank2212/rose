"""Places, and reminders for when you get there: "remind me to water the plants when I get home".

A place is known by the Wi-Fi network you are on there ("this is home" remembers the current network). When the PC
joins that network (you got home, or to the office), the reminders waiting for that place are told, once. Nothing
about where you are leaves the PC.
"""
import asyncio
import json
import logging
import os
import subprocess
import time
from pathlib import Path

import config

log = logging.getLogger("rose.places")
STATE = Path(os.environ.get("ROSE_PLACES") or config.STATE_DIR / "places.json")
LOOP_S = 30


def current_ssid() -> str:
    try:
        r = subprocess.run(["nmcli", "-t", "-f", "ACTIVE,SSID", "dev", "wifi"], capture_output=True, text=True, timeout=8)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    for line in r.stdout.splitlines():
        if line.startswith("yes:"):
            return line[4:].replace("\\:", ":")
    return ""


def _load() -> dict:
    try:
        d = json.loads(STATE.read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(d: dict):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1))
    tmp.replace(STATE)


def _place(name: str) -> str:
    n = (name or "").strip().lower()
    return {"my place": "home", "house": "home", "flat": "home", "the office": "office", "work": "office"}.get(n, n)[:30]


def remember_here(name: str, ssid: str | None = None) -> str:
    ssid = current_ssid() if ssid is None else ssid
    if not ssid:
        return "error: the PC isn't on a Wi-Fi network, so I can't tell this place apart"
    d = _load()
    d.setdefault("places", {})[_place(name)] = ssid
    _save(d)
    return f"Got it: being on \"{ssid}\" means you're at {_place(name)}."


def remind(place: str, text: str) -> str:
    place, text = _place(place), (text or "").strip()[:200]
    if not place or not text:
        return "error: what, and where?"
    d = _load()
    known = place in d.get("places", {})
    d.setdefault("reminders", []).append({"place": place, "text": text, "at": time.time()})
    _save(d)
    return (f"I'll remind you to {text} when you get to {place}." if known else
            f"I'll remind you to {text} when you get to {place}. I don't know {place} yet: when you're there, say \"this is {place}\".")


def where() -> str:
    ssid = current_ssid()
    for name, s in _load().get("places", {}).items():
        if s == ssid and ssid:
            return name
    return ""


def listing() -> str:
    d = _load()
    places = ", ".join(f"{k} ({v})" for k, v in d.get("places", {}).items()) or "none"
    rem = "; ".join(f"{r['text']} at {r['place']}" for r in d.get("reminders", [])) or "none"
    return f"Places: {places}. Waiting reminders: {rem}."


def arrived(ssid: str, previous: str) -> list[dict]:
    """The reminders due because the network changed from `previous` to `ssid` (and removes them)."""
    if not ssid or ssid == previous:
        return []
    d = _load()
    names = [n for n, s in d.get("places", {}).items() if s == ssid]
    if not names:
        return []
    due = [r for r in d.get("reminders", []) if r["place"] in names]
    if due:
        d["reminders"] = [r for r in d.get("reminders", []) if r not in due]
        _save(d)
    return due


def cancel(match: str) -> str:
    d = _load()
    m = (match or "").lower()
    keep = [r for r in d.get("reminders", []) if m not in r["text"].lower()]
    n = len(d.get("reminders", [])) - len(keep)
    d["reminders"] = keep
    _save(d)
    return f"Removed {n} place reminder(s)." if n else "No place reminder matched."


async def run(a):
    prev = await asyncio.to_thread(current_ssid)
    while True:
        await asyncio.sleep(LOOP_S)
        try:
            now = await asyncio.to_thread(current_ssid)
            for r in arrived(now, prev):
                log.info("arrived at %s: %s", r["place"], r["text"])
                await a.notify(f"[Reminder, not a request] He just got to {r['place']}. Remind him in one short sentence to {r['text']}.")
            prev = now or prev
        except Exception as e:                                       # noqa: BLE001
            log.warning("places: %s", str(e)[:120])

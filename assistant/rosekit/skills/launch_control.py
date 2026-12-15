"""Launch control: countdowns to the next ISRO and SpaceX launches (or any
provider in settings launches.agencies), from The Space Devs' Launch Library 2.

The free tier allows about 15 requests an hour, so results are kept in a
small JSON file for launches.cache_minutes. Rose tells you 1 hour and 10
minutes before a watched launch when launches.alerts is on.

Launch names and descriptions are data from the web: they are only read out,
never acted on.
"""

from __future__ import annotations

import asyncio
import re
import time
from datetime import datetime, timezone
from typing import Any

import httpx

from ..core import paths
from ..core.skills import Skill
from ..core.textio import JsonFile
from ..core.tools import tool

API = "https://ll.thespacedevs.com/2.2.0/launch/upcoming/"
ALERT_SECONDS = (3600, 600)

# Other names a provider goes by in Launch Library.
ALIASES = {
    "isro": ["indian space research organization", "indian space research organisation", "isro"],
    "spacex": ["spacex", "space exploration technologies"],
    "nasa": ["national aeronautics and space administration", "nasa"],
    "rocket lab": ["rocket lab"],
    "esa": ["european space agency", "arianespace"],
    "jaxa": ["japan aerospace exploration agency", "mitsubishi heavy industries"],
    "blue origin": ["blue origin"],
    "cnsa": ["china aerospace science and technology corporation", "casc"],
}


def _clean(text: Any, limit: int = 200) -> str:
    s = re.sub(r"<[^>]+>", " ", str(text or ""))
    s = re.sub(r"\s+", " ", s).strip()
    return s[:limit]


def parse_time(value: str) -> datetime | None:
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def normalize(raw: dict) -> dict:
    """One Launch Library result as a small plain dict."""
    lsp = raw.get("launch_service_provider") or {}
    provider = raw.get("lsp_name") or (lsp.get("name") if isinstance(lsp, dict) else "") or ""
    rocket = ""
    r = raw.get("rocket")
    if isinstance(r, dict):
        rocket = (r.get("configuration") or {}).get("name", "") or ""
    mission = raw.get("mission") if isinstance(raw.get("mission"), dict) else {}
    pad = raw.get("pad") if isinstance(raw.get("pad"), dict) else {}
    status = raw.get("status") if isinstance(raw.get("status"), dict) else {}
    return {
        "id": str(raw.get("id", "")),
        "name": _clean(raw.get("name"), 120),
        "net": str(raw.get("net", "")),
        "provider": _clean(provider, 80),
        "rocket": _clean(rocket, 60),
        "mission": _clean(mission.get("name", ""), 80),
        "pad": _clean(pad.get("name", ""), 80),
        "location": _clean((pad.get("location") or {}).get("name", "") if pad else raw.get("location", ""), 80),
        "status": _clean(status.get("abbrev", "") or status.get("name", ""), 20),
    }


def provider_matches(provider: str, agency: str) -> bool:
    p, a = provider.lower(), agency.lower().strip()
    if not a:
        return False
    names = ALIASES.get(a, [a])
    return a in p or any(n in p for n in names)


def filter_launches(launches: list[dict], agencies: list[str], now: datetime | None = None,
                    include_past_minutes: int = 0) -> list[dict]:
    """Launches by any of the agencies, still to come, soonest first."""
    now = now or datetime.now(timezone.utc)
    out = []
    for launch in launches:
        if agencies and not any(provider_matches(launch.get("provider", ""), a) for a in agencies):
            continue
        t = parse_time(launch.get("net", ""))
        if t is None or (t - now).total_seconds() < -60 * include_past_minutes:
            continue
        out.append(launch)
    return sorted(out, key=lambda x: parse_time(x["net"]) or now)


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def format_countdown(seconds: float) -> str:
    """'T-minus 2 days, 3 hours', 'T-minus 1 hour 5 minutes', 'T-minus 40 seconds', 'T-plus 3 minutes'."""
    sign = "T-minus" if seconds >= 0 else "T-plus"
    s = int(abs(seconds))
    days, rem = divmod(s, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    if days:
        body = _plural(days, "day") + (f", {_plural(hours, 'hour')}" if hours else "")
    elif hours:
        body = _plural(hours, "hour") + (f" {_plural(minutes, 'minute')}" if minutes else "")
    elif minutes:
        body = _plural(minutes, "minute")
    else:
        body = _plural(secs, "second")
    return f"{sign} {body}"


def clock(dt: datetime) -> str:
    return f"{dt.hour % 12 or 12}:{dt.minute:02d} {'AM' if dt.hour < 12 else 'PM'}"


def when_text(t: datetime, now: datetime) -> str:
    local, today = t.astimezone(), now.astimezone().date()
    days = (local.date() - today).days
    day = "today" if days == 0 else "tomorrow" if days == 1 else f"on {local:%A %d %B}"
    return f"{day} at {clock(local)}"


def describe(launch: dict, now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    t = parse_time(launch["net"])
    if t is None:
        return launch["name"]
    who = short_provider(launch.get("provider", ""))
    sure = " The time isn't confirmed yet." if launch.get("status", "").upper() in ("TBD", "TBC") else ""
    where = f" from {launch['pad']}" if launch.get("pad") else ""
    return (f"{who}'s {launch['name']}{where}, {when_text(t, now)}, "
            f"{format_countdown((t - now).total_seconds())}.{sure}")


def day_word(t: datetime, now: datetime) -> str:
    """The word for t's day: today, tomorrow or its weekday, by local calendar date (not a 24-hour window)."""
    local, today = t.astimezone(), now.astimezone().date()
    days = (local.date() - today).days
    return "today" if days == 0 else "tomorrow" if days == 1 else f"{local:%A}"


def brief_text(launches: list[dict], now: datetime) -> str:
    """The morning brief line: the first watched launch in the next 24 hours, labeled by its
    local date ("Launch today", "Launch tomorrow", else the weekday), or nothing."""
    for launch in launches:
        t = parse_time(launch.get("net", ""))
        if t is not None and (t - now).total_seconds() < 86400:
            return f"Launch {day_word(t, now)}: {describe(launch, now)}"
    return ""


def short_provider(provider: str) -> str:
    if provider_matches(provider, "isro"):
        return "ISRO"
    if provider_matches(provider, "spacex"):
        return "SpaceX"
    return provider or "An unknown provider"


def due_alerts(launches: list[dict], now: datetime, told: set[str],
               thresholds: tuple[int, ...] = ALERT_SECONDS) -> list[tuple[str, str]]:
    """(key, text) for launches crossing 1 hour or 10 minutes to go that weren't told yet.
    The key holds the launch time, so a delayed launch is told again."""
    out = []
    for launch in launches:
        t = parse_time(launch.get("net", ""))
        if t is None:
            continue
        left = (t - now).total_seconds()
        for i, limit in enumerate(sorted(thresholds)):
            lower = sorted(thresholds)[i - 1] if i else 0
            key = f"{launch['id']}|{launch['net']}|{limit}"
            if lower < left <= limit and key not in told:
                mins = round(left / 60)
                text = (f"Launch alert: {short_provider(launch.get('provider', ''))}'s {launch['name']} "
                        f"lifts off in {_plural(mins, 'minute')}.")
                out.append((key, text))
    return out


class LaunchControl(Skill):
    name = "launch_control"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.cache = JsonFile(paths.data_dir() / "launches_cache.json", {"fetched_at": 0, "launches": []})
        self.told_file = JsonFile(paths.data_dir() / "launches_told.json", [])
        self.task: asyncio.Task | None = None
        self._lock = asyncio.Lock()

    async def start(self) -> None:
        self.task = self.ctx.task(self._alerts())
        self.ctx.extras.setdefault("brief_hooks", {})["launch_control"] = self.brief_line

    async def stop(self) -> None:
        if self.task:
            self.task.cancel()
        hooks = self.ctx.extras.get("brief_hooks", {})
        if hooks.get("launch_control") == self.brief_line:
            hooks.pop("launch_control", None)

    def _agencies(self) -> list[str]:
        return [str(a) for a in self.ctx.settings.get("launches", "agencies")]

    async def _download(self) -> list[dict]:
        async with httpx.AsyncClient(timeout=20, headers={"User-Agent": "Rose/0.3"}) as c:
            r = await c.get(API, params={"limit": 20})
            r.raise_for_status()
            data = r.json()
        return [normalize(x) for x in data.get("results", []) if isinstance(x, dict)]

    async def launches(self) -> list[dict]:
        """Upcoming launches (all providers), from the cache while it's fresh."""
        async with self._lock:
            cached = self.cache.load()
            age = time.time() - float(cached.get("fetched_at", 0))
            if age < 60 * int(self.ctx.settings.get("launches", "cache_minutes")) and cached.get("launches"):
                return cached["launches"]
            try:
                fresh = await self._download()
            except (httpx.HTTPError, ValueError):
                if cached.get("launches"):
                    return cached["launches"]  # stale is better than nothing
                raise
            self.cache.save({"fetched_at": time.time(), "launches": fresh})
            return fresh

    async def _watched(self, agency: str = "") -> list[dict]:
        agencies = [agency] if agency else self._agencies()
        return filter_launches(await self.launches(), agencies)

    @tool("next_launch", "The next rocket launch with a spoken T-minus countdown, for ISRO and SpaceX by "
                         "default or one agency you name.",
          {"agency": {"type": "string", "description": "Optional provider, e.g. ISRO, SpaceX, Rocket Lab."}})
    async def next_launch(self, agency: str = "") -> str:
        try:
            found = await self._watched(agency.strip())
        except (httpx.HTTPError, ValueError):
            return "I couldn't reach Launch Library right now. Try again in a while."
        if not found:
            who = agency or " or ".join(self._agencies())
            return f"I don't see an upcoming launch for {who} in the next twenty on the schedule."
        text = describe(found[0])
        self.ctx.show("launch", text)
        return text

    @tool("launch_tminus", "Just the short T-minus countdown to the next watched launch (or one agency's).",
          {"agency": {"type": "string", "description": "Optional provider, e.g. ISRO or SpaceX."}})
    async def launch_tminus(self, agency: str = "") -> str:
        try:
            found = await self._watched(agency.strip())
        except (httpx.HTTPError, ValueError):
            return "I couldn't reach Launch Library right now."
        if not found:
            return "No watched launch is on the schedule."
        launch = found[0]
        left = (parse_time(launch["net"]) - datetime.now(timezone.utc)).total_seconds()
        text = f"{format_countdown(left)} to {short_provider(launch['provider'])}'s {launch['name']}."
        self.ctx.show("launch", text)
        return text

    @tool("launch_list", "Upcoming launches by the watched agencies (ISRO, SpaceX by default), soonest first.")
    async def launch_list(self) -> str:
        try:
            found = await self._watched()
        except (httpx.HTTPError, ValueError):
            return "I couldn't reach Launch Library right now. Try again in a while."
        if not found:
            return "No upcoming launches for " + " or ".join(self._agencies()) + " on the schedule."
        now = datetime.now(timezone.utc)
        lines = []
        for launch in found[:5]:
            t = parse_time(launch["net"])
            lines.append(f"{short_provider(launch['provider'])} {launch['name']}, {when_text(t, now)}")
        self.ctx.show("launch", "\n".join(lines))
        more = f" and {len(found) - 3} more on screen" if len(found) > 3 else ""
        return f"{len(found)} coming up. " + "; ".join(lines[:3]) + more + "."

    async def brief_line(self) -> str:
        """For the morning brief: a watched launch in the next 24 hours, else nothing."""
        try:
            found = await self._watched()
        except Exception:  # noqa: BLE001
            return ""
        return brief_text(found, datetime.now(timezone.utc))

    async def _alerts(self) -> None:
        told_order = [str(k) for k in self.told_file.load()]
        told = set(told_order)
        while True:
            await asyncio.sleep(30)
            try:
                if self.ctx.settings.get("launches", "alerts"):
                    now = datetime.now(timezone.utc)
                    due = due_alerts(await self._watched(), now, told)
                    for key, text in due:
                        told.add(key)
                        told_order.append(key)
                        self.ctx.show("launch", text)
                        await self.ctx.notice(text, priority="high", kind="launch")
                    if len(told_order) > 200:
                        told_order = told_order[-200:]
                        told = set(told_order)
                    if due:
                        self.told_file.save(told_order)
            except Exception:  # noqa: BLE001
                pass

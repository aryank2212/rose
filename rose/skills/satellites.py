"""Satellites overhead: what is flying above the owner right now, a polar sky
map page, and the next ISS pass.

Orbits (TLEs) come from CelesTrak and are kept for satellites.cache_hours.
Positions need the ephem package (pip install ephem). Without it, Rose still
finds the ISS through the wheretheiss.at API, and says the package is needed
for the rest.
"""

from __future__ import annotations

import asyncio
import math
import re
import time
from datetime import datetime, timezone

import httpx

from ..core import paths
from ..core.pages import POLL_SCRIPT, get_pages
from ..core.skills import Skill
from ..core.textio import JsonFile
from ..core.tools import tool

CELESTRAK = "https://celestrak.org/NORAD/elements/gp.php"
ISS_API = "https://api.wheretheiss.at/v1/satellites/25544"
ISS_ID = 25544
EARTH_KM = 6371.0
NEED_EPHEM = "I need the ephem package for that: pip install ephem."
NEED_REST = "I need the ephem package: pip install ephem."

# NORAD id: spoken name, in order of interest.
NOTABLE = {
    25544: "the ISS",
    48274: "China's Tiangong station",
    20580: "the Hubble Space Telescope",
}


# -- pure helpers -------------------------------------------------------------------------
def tle_checksum(line: str) -> int:
    """Modulo-10 checksum of a TLE line's first 68 characters (digits count, '-' counts 1)."""
    total = 0
    for ch in line[:68]:
        if ch.isdigit():
            total += int(ch)
        elif ch == "-":
            total += 1
    return total % 10


def tle_line_ok(line: str) -> bool:
    return len(line) >= 69 and line[68].isdigit() and int(line[68]) == tle_checksum(line)


def parse_tle(text: str, check: bool = True) -> list[dict]:
    """Three-line TLE text to [{'name', 'line1', 'line2', 'norad'}]; bad entries are skipped."""
    lines = [ln.rstrip() for ln in text.replace("\r", "").split("\n") if ln.strip()]
    out, i = [], 0
    while i < len(lines) - 1:
        if lines[i].startswith("1 ") and lines[i + 1].startswith("2 "):
            name, l1, l2, step = "", lines[i], lines[i + 1], 2
        elif i + 2 < len(lines) and lines[i + 1].startswith("1 ") and lines[i + 2].startswith("2 "):
            name, l1, l2, step = lines[i].strip(), lines[i + 1], lines[i + 2], 3
        else:
            i += 1
            continue
        i += step
        if check and not (tle_line_ok(l1) and tle_line_ok(l2)):
            continue
        try:
            norad = int(l1[2:7])
        except ValueError:
            continue
        if name.startswith("0 "):
            name = name[2:]
        out.append({"name": name or f"Satellite {norad}", "line1": l1, "line2": l2, "norad": norad})
    return out


def azel_to_xy(az: float, el: float, radius: float = 1.0, mirror: bool = True) -> tuple[float, float]:
    """Polar sky map position (screen coordinates, y down, centre 0,0): the zenith in the
    middle, the horizon on the rim, north at the top. With mirror (a star chart held
    overhead) east is on the left; without it east is on the right like a map."""
    el = max(-90.0, min(90.0, el))
    r = radius * (90.0 - el) / 90.0
    a = math.radians(az)
    x = r * math.sin(a)
    return (-x if mirror else x, -r * math.cos(a))


def look_angles(obs_lat: float, obs_lon: float, obs_alt_km: float,
                sat_lat: float, sat_lon: float, sat_alt_km: float) -> tuple[float, float, float]:
    """(azimuth deg, elevation deg, range km) of a point above the Earth seen from the
    observer, on a spherical Earth (plenty for 'where is the ISS from here')."""
    def ecef(lat: float, lon: float, alt: float) -> tuple[float, float, float]:
        la, lo, r = math.radians(lat), math.radians(lon), EARTH_KM + alt
        return (r * math.cos(la) * math.cos(lo), r * math.cos(la) * math.sin(lo), r * math.sin(la))

    ox, oy, oz = ecef(obs_lat, obs_lon, obs_alt_km)
    sx, sy, sz = ecef(sat_lat, sat_lon, sat_alt_km)
    dx, dy, dz = sx - ox, sy - oy, sz - oz
    la, lo = math.radians(obs_lat), math.radians(obs_lon)
    east = -math.sin(lo) * dx + math.cos(lo) * dy
    north = -math.sin(la) * math.cos(lo) * dx - math.sin(la) * math.sin(lo) * dy + math.cos(la) * dz
    up = math.cos(la) * math.cos(lo) * dx + math.cos(la) * math.sin(lo) * dy + math.sin(la) * dz
    az = math.degrees(math.atan2(east, north)) % 360
    el = math.degrees(math.atan2(up, math.hypot(east, north)))
    return az, el, math.sqrt(dx * dx + dy * dy + dz * dz)


def direction(az: float) -> str:
    names = ["north", "north-east", "east", "south-east", "south", "south-west", "west", "north-west"]
    return names[int((az % 360 + 22.5) // 45) % 8]


def spoken_name(name: str, norad: int) -> str:
    if norad in NOTABLE:
        return NOTABLE[norad]
    n = re.sub(r"\s+", " ", name).strip()
    if "R/B" in n.upper():
        return f"an old {n.upper().replace('R/B', '').strip()} rocket stage"
    return n.title() if n.isupper() else n


def rank_overhead(sats: list[dict]) -> list[dict]:
    """Notable ones first, then ones you can see with your eyes, then the highest."""
    order = list(NOTABLE)

    def key(s: dict) -> tuple:
        notable = order.index(s["norad"]) if s.get("norad") in NOTABLE else len(order)
        return (notable, 0 if s.get("visible") else 1, -float(s.get("el", 0)))

    return sorted(sats, key=key)


def spoken_overhead(sats: list[dict], min_el: float) -> str:
    if not sats:
        return f"Nothing I track is more than {min_el:g} degrees above you right now."
    top = []
    for s in sats[:3]:
        seen = ", and you can see it" if s.get("visible") else ""
        top.append(f"{spoken_name(s['name'], s['norad'])} in the {direction(s['az'])}, {s['el']:.0f} degrees up{seen}")
    head = (f"{len(sats)} satellites are above {min_el:g} degrees. " if len(sats) > 1
            else "One satellite is up. ")
    body = "; ".join(top)
    return head + body[:1].upper() + body[1:] + "."


def map_points(sats: list[dict]) -> list[dict]:
    pts = []
    for s in sats:
        x, y = azel_to_xy(s["az"], s["el"])
        pts.append({"name": spoken_name(s["name"], s["norad"]), "az": round(s["az"], 1), "el": round(s["el"], 1),
                    "x": round(x, 4), "y": round(y, 4), "visible": bool(s.get("visible")),
                    "notable": s["norad"] in NOTABLE})
    return pts


def _ephem():
    try:
        import ephem  # noqa: PLC0415

        return ephem
    except ImportError:
        return None


class Satellites(Skill):
    name = "satellites"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.cache = JsonFile(paths.data_dir() / "satellites_tle.json", {"fetched_at": 0, "groups": {}})
        self.live_until = 0.0
        self.live_task: asyncio.Task | None = None

    async def start(self) -> None:
        from ._skymap_html import SKYMAP_HTML  # noqa: PLC0415

        pages = get_pages(self.ctx)
        pages.add("skymap", SKYMAP_HTML.replace("__POLL__", POLL_SCRIPT), "Sky map", phone_ok=True)
        st = pages.state("skymap")
        st.setdefault("points", [])
        st["place"] = str(self.ctx.settings.get("space", "place"))

    async def stop(self) -> None:
        if self.live_task:
            self.live_task.cancel()

    # -- data -------------------------------------------------------------------------
    def _home(self) -> tuple[float, float]:
        return float(self.ctx.settings.get("space", "latitude")), float(self.ctx.settings.get("space", "longitude"))

    def _min_el(self) -> float:
        return float(self.ctx.settings.get("satellites", "min_elevation"))

    async def tles(self) -> list[dict]:
        cached = self.cache.load()
        groups = [str(g) for g in self.ctx.settings.get("satellites", "groups")]
        fresh = time.time() - float(cached.get("fetched_at", 0)) < 3600 * int(
            self.ctx.settings.get("satellites", "cache_hours"))
        texts = dict(cached.get("groups", {}))
        if not fresh or any(g not in texts for g in groups):
            try:
                async with httpx.AsyncClient(timeout=20, headers={"User-Agent": "Rose/0.3"}) as c:
                    for g in groups:
                        r = await c.get(CELESTRAK, params={"GROUP": g, "FORMAT": "tle"})
                        r.raise_for_status()
                        texts[g] = r.text[:2_000_000]
                self.cache.save({"fetched_at": time.time(), "groups": texts})
            except httpx.HTTPError:
                if not texts:
                    raise
        seen, out = set(), []
        for g in groups:
            for t in parse_tle(texts.get(g, "")):
                if t["norad"] not in seen:
                    seen.add(t["norad"])
                    out.append(t)
        return out

    def _observer(self, ephem):  # noqa: ANN001, ANN202
        lat, lon = self._home()
        o = ephem.Observer()
        o.lat, o.lon, o.elevation = str(lat), str(lon), 200
        o.date = ephem.now()
        return o

    async def overhead(self, min_el: float | None = None) -> tuple[list[dict], str]:
        """(satellites above min_el ranked, note). Uses ephem, or the ISS API without it."""
        min_el = self._min_el() if min_el is None else min_el
        ephem = _ephem()
        if ephem is None:
            async with httpx.AsyncClient(timeout=15, headers={"User-Agent": "Rose/0.3"}) as c:
                r = await c.get(ISS_API)
                r.raise_for_status()
                d = r.json()
            lat, lon = self._home()
            az, el, rng = look_angles(lat, lon, 0.2, float(d["latitude"]), float(d["longitude"]),
                                      float(d["altitude"]))
            iss = {"name": "ISS (ZARYA)", "norad": ISS_ID, "az": az, "el": el, "range": rng,
                   "visible": False}
            return ([iss] if el >= min_el else []), "no_ephem"
        tles = await self.tles()
        o = self._observer(ephem)
        sun = ephem.Sun()
        sun.compute(o)
        dark = math.degrees(sun.alt) < -6
        out = []
        for t in tles:
            try:
                sat = ephem.readtle(t["name"], t["line1"], t["line2"])
                sat.compute(o)
            except Exception:  # noqa: BLE001 - an old or odd TLE
                continue
            el = math.degrees(sat.alt)
            if el >= min_el:
                out.append({"name": t["name"], "norad": t["norad"], "az": math.degrees(sat.az), "el": el,
                            "range": sat.range / 1000, "visible": dark and not sat.eclipsed})
        return rank_overhead(out), ""

    def _update_map(self, sats: list[dict], note: str) -> None:
        st = get_pages(self.ctx).state("skymap")
        st["points"] = map_points(sats)
        st["updated"] = datetime.now().astimezone().isoformat(timespec="seconds")
        st["place"] = str(self.ctx.settings.get("space", "place"))
        st["note"] = "Only the ISS is shown: install the ephem package to see the rest." if note == "no_ephem" else ""

    # -- tools ------------------------------------------------------------------------
    @tool("satellites_overhead", "Which satellites are flying above the owner right now (notable and "
                                 "brightest first).")
    async def satellites_overhead(self) -> str:
        min_el = self._min_el()
        try:
            sats, note = await self.overhead(min_el)
        except (httpx.HTTPError, ValueError, KeyError):
            return "I couldn't get satellite data right now."
        self._update_map(sats, note)
        if note == "no_ephem":
            if sats:
                s = sats[0]
                return (f"The ISS is up in the {direction(s['az'])}, {s['el']:.0f} degrees high. "
                        f"For the other satellites {NEED_REST}")
            return f"The ISS isn't above you right now. For the other satellites {NEED_REST}"
        return spoken_overhead(sats, min_el)

    async def iss_passes(self, hours: float = 72, limit: int = 12) -> list[dict]:
        ephem = _ephem()
        if ephem is None:
            return []
        iss_tle = next((t for t in await self.tles() if t["norad"] == ISS_ID), None)
        if iss_tle is None:
            async with httpx.AsyncClient(timeout=15, headers={"User-Agent": "Rose/0.3"}) as c:
                r = await c.get(CELESTRAK, params={"CATNR": ISS_ID, "FORMAT": "tle"})
                r.raise_for_status()
            found = parse_tle(r.text)
            if not found:
                return []
            iss_tle = found[0]
        iss = ephem.readtle(iss_tle["name"], iss_tle["line1"], iss_tle["line2"])
        o = self._observer(ephem)
        end = ephem.Date(o.date + hours * ephem.hour)
        out: list[dict] = []
        while o.date < end and len(out) < limit:
            try:
                rise, rise_az, top, top_alt, setting, _set_az = o.next_pass(iss)
            except Exception:  # noqa: BLE001
                break
            if rise is None or setting is None or top is None:
                break
            o2 = o.copy()
            o2.date = top
            sun = ephem.Sun()
            sun.compute(o2)
            iss.compute(o2)
            if math.degrees(top_alt) >= self._min_el():
                out.append({"rise": ephem.localtime(rise), "alt": math.degrees(top_alt),
                            "from": direction(math.degrees(rise_az)),
                            "visible": math.degrees(sun.alt) < -6 and not iss.eclipsed})
            o.date = setting + ephem.minute
        return out

    @tool("next_iss_pass", "When the ISS next passes over the owner, and whether it will be visible.")
    async def next_iss_pass(self) -> str:
        if _ephem() is None:
            return NEED_EPHEM
        try:
            passes = await self.iss_passes()
        except (httpx.HTTPError, ValueError):
            return "I couldn't get the ISS orbit right now."
        if not passes:
            return "No ISS pass above the horizon in the next three days."
        p = passes[0]

        def when(d: datetime) -> str:
            day = "today" if d.date() == datetime.now().date() else f"{d:%A}"
            return f"{day} at {d.hour % 12 or 12}:{d.minute:02d} {'AM' if d.hour < 12 else 'PM'}"

        text = f"The ISS next rises {when(p['rise'])} from the {p['from']}, reaching {p['alt']:.0f} degrees"
        if p["visible"]:
            return text + ", and you'll be able to see it."
        seen = next((q for q in passes if q["visible"]), None)
        if seen:
            return (text + ", but it won't be visible. The next one you can see is "
                    f"{when(seen['rise'])} from the {seen['from']}, {seen['alt']:.0f} degrees up.")
        return text + ". It won't be visible to the eye, and no visible pass in the next three days."

    @tool("skymap_open", "Open the live polar sky map of satellites above the owner (works on the phone HUD too).")
    async def skymap_open(self) -> str:
        self.live_until = time.time() + 1800
        if self.live_task is None or self.live_task.done():
            self.live_task = self.ctx.task(self._live())
        url = get_pages(self.ctx).url("skymap")
        try:
            from ..desktop.extras import open_path  # noqa: PLC0415

            open_path(url)
        except Exception:  # noqa: BLE001
            return f"The sky map is at {url}."
        return "Here's the sky above you. It updates every 15 seconds for the next half hour."

    async def _live(self) -> None:
        while time.time() < self.live_until:
            try:
                sats, note = await self.overhead()
                self._update_map(sats, note)
            except Exception:  # noqa: BLE001
                pass
            await asyncio.sleep(15)

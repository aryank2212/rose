"""Sky tonight: what's worth looking at from your city tonight. Planets
above the horizon, the Moon, the ISS passing over, and meteor showers, with
a nudge before the good moments.

Uses the ephem package when it's installed (pip install ephem) for the
planets and ISS passes; the meteor shower dates work without it.
"""

from __future__ import annotations

import asyncio
import math
from datetime import date, datetime, timedelta

import httpx

from ..core.skills import Skill
from ..core.tools import tool

# (name, start month-day, peak month-day, end month-day, best hourly rate)
SHOWERS = [
    ("Quadrantids", (12, 28), (1, 3), (1, 12), 110),
    ("Lyrids", (4, 14), (4, 22), (4, 30), 18),
    ("Eta Aquariids", (4, 19), (5, 6), (5, 28), 50),
    ("Perseids", (7, 17), (8, 12), (8, 24), 100),
    ("Orionids", (10, 2), (10, 21), (11, 7), 20),
    ("Leonids", (11, 6), (11, 17), (11, 30), 15),
    ("Geminids", (12, 4), (12, 14), (12, 20), 150),
    ("Ursids", (12, 17), (12, 22), (12, 26), 10),
]


def shower_tonight(today: date) -> tuple[str, int, int] | None:
    """(name, days to peak, rate) for an active shower, or None."""
    for name, start, peak, end, rate in SHOWERS:
        for year in (today.year - 1, today.year, today.year + 1):
            s = date(year, *start)
            p = date(year if peak >= start else year + 1, *peak)
            e = date(year if end >= start else year + 1, *end)
            if s <= today <= e:
                return name, (p - today).days, rate
    return None


def _ephem():
    try:
        import ephem  # noqa: PLC0415

        return ephem
    except ImportError:
        return None


class Sky(Skill):
    name = "sky"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.task: asyncio.Task | None = None

    async def start(self) -> None:
        self.task = self.ctx.task(self._nudges())

    async def stop(self) -> None:
        if self.task:
            self.task.cancel()

    def _observer(self):  # noqa: ANN202
        ephem = _ephem()
        if ephem is None:
            return None
        lat, lon = self.ctx.settings.get("space", "latitude"), self.ctx.settings.get("space", "longitude")
        o = ephem.Observer()
        o.lat, o.lon = str(lat), str(lon)
        o.date = ephem.now()
        return o

    def planets_up(self, when: datetime | None = None) -> list[str]:
        ephem = _ephem()
        o = self._observer()
        if o is None:
            return []
        if when:
            o.date = ephem.Date(when)
        up = []
        for name, body in (("Mercury", ephem.Mercury()), ("Venus", ephem.Venus()), ("Mars", ephem.Mars()),
                           ("Jupiter", ephem.Jupiter()), ("Saturn", ephem.Saturn())):
            body.compute(o)
            alt = math.degrees(body.alt)
            if alt > 10:
                up.append(f"{name} ({_direction(math.degrees(body.az))}, {alt:.0f} degrees up)")
        return up

    async def iss_passes(self, hours: int = 24) -> list[tuple[datetime, float, str]]:
        ephem = _ephem()
        o = self._observer()
        if o is None:
            return []
        async with httpx.AsyncClient(timeout=15) as c:
            r = await c.get("https://celestrak.org/NORAD/elements/gp.php", params={"CATNR": 25544, "FORMAT": "tle"})
            r.raise_for_status()
        lines = [ln.strip() for ln in r.text.strip().splitlines() if ln.strip()]
        iss = ephem.readtle(*lines[:3])
        out = []
        end = ephem.Date(o.date + hours * ephem.hour)
        while o.date < end and len(out) < 4:
            info = o.next_pass(iss)
            rise, max_alt, setting = info[0], info[3], info[4]
            if rise is None or setting is None:
                break
            sun = ephem.Sun()
            o2 = o.copy()
            o2.date = info[2]
            sun.compute(o2)
            iss.compute(o2)
            visible = math.degrees(sun.alt) < -6 and not iss.eclipsed
            if math.degrees(max_alt) > 20 and visible:
                local = ephem.localtime(rise)
                out.append((local, math.degrees(max_alt), _direction(math.degrees(info[1]))))
            o.date = setting + ephem.minute
        return out

    @tool("sky_tonight", "What's worth seeing in the night sky tonight from the owner's city.")
    async def sky_tonight(self) -> str:
        parts = []
        tonight = datetime.now().replace(hour=21, minute=0, second=0, microsecond=0)
        planets = self.planets_up(tonight)
        if planets:
            parts.append("At 9 tonight you can see " + ", ".join(planets) + ".")
        ephem = _ephem()
        if ephem is not None:
            m = ephem.Moon()
            m.compute(ephem.Date(tonight))
            parts.append(f"The Moon is {m.phase:.0f}% lit.")
        shower = shower_tonight(date.today())
        if shower:
            name, days, rate = shower
            when = "peaks tonight" if days == 0 else (f"peaks in {days} days" if days > 0 else f"peaked {-days} days ago")
            parts.append(f"The {name} meteor shower {when}, up to about {rate} an hour from a dark place.")
        try:
            passes = await self.iss_passes(24)
            if passes:
                t, alt, direction = passes[0]
                parts.append(f"The ISS passes over at {t:%H:%M}, rising in the {direction}, {alt:.0f} degrees high.")
        except Exception:  # noqa: BLE001
            pass
        if ephem is None:
            parts.append("Install the ephem package and I can tell you planets and ISS passes too.")
        return " ".join(parts) or "Nothing special tonight."

    async def _nudges(self) -> None:
        """Remind 10 minutes before a good ISS pass, and on a shower's peak evening."""
        told: set[str] = set()
        while True:
            try:
                shower = shower_tonight(date.today())
                key = f"shower-{date.today()}"
                if shower and shower[1] == 0 and datetime.now().hour >= 20 and key not in told:
                    told.add(key)
                    await self.ctx.notice(f"The {shower[0]} meteor shower peaks tonight. Look up after midnight.",
                                          kind="space")
                for t, alt, direction in await self.iss_passes(2):
                    key = f"iss-{t:%Y%m%d%H%M}"
                    wait = (t - datetime.now()).total_seconds() - 600
                    if 0 < wait < 3600 and key not in told:
                        told.add(key)
                        self.ctx.later(wait, f"The ISS rises in the {direction} in 10 minutes, {alt:.0f} degrees high.")
            except Exception:  # noqa: BLE001
                pass
            await asyncio.sleep(3600)


def _direction(az: float) -> str:
    names = ["north", "north-east", "east", "south-east", "south", "south-west", "west", "north-west"]
    return names[int((az % 360 + 22.5) // 45) % 8]

"""Orbit simulator: a live 3D solar system page.

Planet positions come from the J2000 Keplerian elements and their rates per
century in JPL's "Approximate Positions of the Planets" (Standish, table 1,
valid 1800 to 2050, good to a fraction of a degree for the inner planets).
The page computes the same positions in JavaScript from the very same table,
which is written into the page from ``ELEMENTS`` below.
"""

from __future__ import annotations

import json
import math
import time
from datetime import datetime, timezone

from ..core.pages import POLL_SCRIPT, get_pages
from ..core.skills import Skill
from ..core.tools import tool

# name: ((a AU, e, I deg, L deg, long. perihelion deg, long. ascending node deg),
#        (rates per Julian century, same order))
ELEMENTS: dict[str, tuple[tuple[float, ...], tuple[float, ...]]] = {
    "Mercury": ((0.38709927, 0.20563593, 7.00497902, 252.25032350, 77.45779628, 48.33076593),
                (0.00000037, 0.00001906, -0.00594749, 149472.67411175, 0.16047689, -0.12534081)),
    "Venus": ((0.72333566, 0.00677672, 3.39467605, 181.97909950, 131.60246718, 76.67984255),
              (0.00000390, -0.00004107, -0.00078890, 58517.81538729, 0.00268329, -0.27769418)),
    "Earth": ((1.00000261, 0.01671123, -0.00001531, 100.46457166, 102.93768193, 0.0),
              (0.00000562, -0.00004392, -0.01294668, 35999.37244981, 0.32327364, 0.0)),
    "Mars": ((1.52371034, 0.09339410, 1.84969142, -4.55343205, -23.94362959, 49.55953891),
             (0.00001847, 0.00007882, -0.00813131, 19140.30268499, 0.44441088, -0.29257343)),
    "Jupiter": ((5.20288700, 0.04838624, 1.30439695, 34.39644051, 14.72847983, 100.47390909),
                (-0.00011607, -0.00013253, -0.00183714, 3034.74612775, 0.21252668, 0.20469106)),
    "Saturn": ((9.53667594, 0.05386179, 2.48599187, 49.95424423, 92.59887831, 113.66242448),
               (-0.00125060, -0.00050991, 0.00193609, 1222.49362201, -0.41897216, -0.28867794)),
    "Uranus": ((19.18916464, 0.04725744, 0.77263783, 313.23810451, 170.95427630, 74.01692503),
               (-0.00196176, -0.00004397, -0.00242939, 428.48202785, 0.40805281, 0.04240589)),
    "Neptune": ((30.06992276, 0.00859048, 1.77004347, -55.12002969, 44.96476227, 131.78422574),
                (0.00026291, 0.00005105, 0.00035372, 218.45945325, -0.32241464, -0.00508664)),
}

PLANETS = list(ELEMENTS)
AU_KM = 149_597_870.7
LIGHT_KM_S = 299_792.458
J2000 = 2451545.0


def julian_date(when: datetime) -> float:
    """Julian date of an aware (or UTC naive) datetime."""
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when.timestamp() / 86400.0 + 2440587.5


def date_from_jd(jd: float) -> datetime:
    return datetime.fromtimestamp((jd - 2440587.5) * 86400.0, tz=timezone.utc)


def find_planet(name: str) -> str | None:
    key = (name or "").strip().lower()
    if key in ("sun", "the sun"):
        return "Sun"
    if key in ("earth", "home", "the earth", "here"):
        return "Earth"
    for p in PLANETS:
        if p.lower() == key or (len(key) >= 3 and p.lower().startswith(key)):
            return p
    return None


def solve_kepler(m_rad: float, e: float) -> float:
    """Eccentric anomaly E for mean anomaly M (radians), by Newton's method."""
    big_e = m_rad + e * math.sin(m_rad)
    for _ in range(30):
        delta = (big_e - e * math.sin(big_e) - m_rad) / (1 - e * math.cos(big_e))
        big_e -= delta
        if abs(delta) < 1e-12:
            break
    return big_e


def planet_position(name: str, julian_date: float) -> tuple[float, float, float]:
    """Heliocentric ecliptic (J2000) x, y, z in AU of a planet at a Julian date."""
    planet = find_planet(name)
    if planet is None or planet == "Sun":
        if planet == "Sun":
            return (0.0, 0.0, 0.0)
        raise ValueError(f"I don't know a planet called {name}.")
    base, rate = ELEMENTS[planet]
    t = (julian_date - J2000) / 36525.0
    a, e, inc, mean_long, peri, node = (b + r * t for b, r in zip(base, rate))
    omega = math.radians(peri - node)  # argument of perihelion
    m = (mean_long - peri + 180.0) % 360.0 - 180.0
    big_e = solve_kepler(math.radians(m), e)
    xp = a * (math.cos(big_e) - e)
    yp = a * math.sqrt(1 - e * e) * math.sin(big_e)
    co, so = math.cos(omega), math.sin(omega)
    cn, sn = math.cos(math.radians(node)), math.sin(math.radians(node))
    ci, si = math.cos(math.radians(inc)), math.sin(math.radians(inc))
    x = (co * cn - so * sn * ci) * xp + (-so * cn - co * sn * ci) * yp
    y = (co * sn + so * cn * ci) * xp + (-so * sn + co * cn * ci) * yp
    z = (so * si) * xp + (co * si) * yp
    return (x, y, z)


def distance_au(p: tuple[float, float, float], q: tuple[float, float, float]) -> float:
    return math.dist(p, q)


def distance_from_earth(name: str, jd: float) -> float:
    """Distance in AU between Earth and a planet (or the Sun) at a Julian date."""
    return distance_au(planet_position(name, jd), planet_position("Earth", jd))


def where_text(name: str, jd: float) -> str:
    planet = find_planet(name)
    if planet is None:
        return f"I don't know a planet called {name}."
    if planet == "Earth":
        r = distance_au(planet_position("Earth", jd), (0, 0, 0))
        return f"We're {r:.3f} AU from the Sun right now, about {r * AU_KM / 1e6:.1f} million kilometres."
    d = distance_from_earth(planet, jd)
    km = d * AU_KM
    light_min = km / LIGHT_KM_S / 60
    what = "The Sun" if planet == "Sun" else planet
    light = (f"light takes {light_min:.0f} minutes to cross that" if light_min < 120
             else f"light takes {light_min / 60:.1f} hours to cross that")
    return f"{what} is {d:.2f} AU from Earth right now, about {km / 1e6:,.0f} million kilometres; {light}."


def sim_jd(state: dict, now: float | None = None) -> float:
    """The page's simulated date: it starts at state['jd'] at state['set_at'] and runs at the set speed."""
    now = time.time() if now is None else now
    return float(state.get("jd", J2000)) + (now - float(state.get("set_at", now))) * float(
        state.get("speed_days_per_sec", 0.0))


class Orbits(Skill):
    name = "orbits"

    async def start(self) -> None:
        from ._orbits_html import page_html  # noqa: PLC0415

        pages = get_pages(self.ctx)
        pages.add("orbits", page_html(json.dumps(ELEMENTS), POLL_SCRIPT), "Orbit simulator")
        st = pages.state("orbits")
        if "jd" not in st:
            self._set_clock(st, julian_date(datetime.now(timezone.utc)), 1.0)
            st["focus"] = "Sun"

    def _state(self) -> dict:
        return get_pages(self.ctx).state("orbits")

    @staticmethod
    def _set_clock(st: dict, jd: float, speed: float) -> None:
        now = time.time()
        st["jd"], st["set_at"], st["speed_days_per_sec"] = jd, now, speed
        st["date"] = date_from_jd(jd).isoformat(timespec="seconds")

    @tool("orbits_open", "Open the live 3D solar system (orbit simulator) page, starting at today's date.")
    async def orbits_open(self) -> str:
        st = self._state()
        self._set_clock(st, julian_date(datetime.now(timezone.utc)), float(st.get("speed_days_per_sec", 1.0)))
        url = get_pages(self.ctx).url("orbits")
        try:
            from ..desktop.extras import open_path  # noqa: PLC0415

            open_path(url)
        except Exception:  # noqa: BLE001
            return f"The solar system is ready at {url}, but I couldn't open the browser."
        return "Here's the solar system, as it is right now."

    @tool("orbits_speed", "Set how fast time runs in the orbit simulator, in days per second (0 pauses, "
                          "negative runs backwards, 365 is a year a second).",
          {"days_per_second": {"type": "number", "description": "Simulated days per real second."}},
          ["days_per_second"])
    async def orbits_speed(self, days_per_second: float) -> str:
        try:
            speed = max(-36500.0, min(36500.0, float(days_per_second)))
        except (TypeError, ValueError):
            return "Tell me the speed as a number of days per second."
        st = self._state()
        self._set_clock(st, sim_jd(st), speed)
        if speed == 0:
            return "Paused the solar system."
        if abs(speed) >= 365:
            return f"Time now runs at {speed / 365.25:.1f} years a second."
        return f"Time now runs at {speed:g} days a second."

    @tool("orbits_focus", "Point the orbit simulator's camera at a planet or the Sun.",
          {"planet": {"type": "string", "description": "Mercury to Neptune, or Sun."}}, ["planet"])
    async def orbits_focus(self, planet: str) -> str:
        p = find_planet(planet)
        if p is None:
            return f"I don't know a planet called {planet}."
        self._state()["focus"] = p
        return f"Looking at {'the Sun' if p == 'Sun' else p}."

    @tool("orbits_where", "How far a planet (or the Sun) is from Earth right now.",
          {"planet": {"type": "string", "description": "Mercury to Neptune, or Sun."}}, ["planet"])
    async def orbits_where(self, planet: str) -> str:
        return where_text(planet, julian_date(datetime.now(timezone.utc)))

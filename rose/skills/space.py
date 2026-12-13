"""Space corner: NASA's picture of the day, where the ISS is right now, and
who is in space."""

from __future__ import annotations

import math

import httpx

from ..core.skills import Skill
from ..core.tools import tool


def distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


class Space(Skill):
    name = "space"

    async def _get(self, url: str, **params) -> dict:  # noqa: ANN003
        async with httpx.AsyncClient(timeout=15) as c:
            r = await c.get(url, params=params)
            r.raise_for_status()
            return r.json()

    @tool("space_picture", "NASA's astronomy picture of the day: title and a short explanation.")
    async def space_picture(self) -> str:
        key = self.ctx.settings.secret("NASA_API_KEY") or "DEMO_KEY"
        d = await self._get("https://api.nasa.gov/planetary/apod", api_key=key)
        self.ctx.show("space", f"{d.get('title')}\n{d.get('url')}")
        if d.get("media_type", "image") == "image":
            self.ctx.extras["space_picture"] = {"url": d.get("url", ""), "title": d.get("title", "")}
        text = str(d.get("explanation", ""))
        first = ". ".join(text.split(". ")[:2])
        return f"Today's picture: {d.get('title')}. {first}"

    @tool("where_is_iss", "Where the International Space Station is right now and how far from the owner.")
    async def where_is_iss(self) -> str:
        d = await self._get("https://api.wheretheiss.at/v1/satellites/25544")
        lat, lon = float(d["latitude"]), float(d["longitude"])
        home_lat = float(self.ctx.settings.get("space", "latitude"))
        home_lon = float(self.ctx.settings.get("space", "longitude"))
        far = distance_km(lat, lon, home_lat, home_lon)
        return (f"The ISS is at latitude {lat:.1f}, longitude {lon:.1f}, {int(d['altitude'])} km up, "
                f"moving at {int(d['velocity']):,} km per hour. It's about {int(far):,} km from you.")

    @tool("who_is_in_space", "How many people are in space right now and on which craft.")
    async def who_is_in_space(self) -> str:
        d = await self._get("http://api.open-notify.org/astros.json")
        crafts: dict[str, list[str]] = {}
        for p in d.get("people", []):
            crafts.setdefault(p["craft"], []).append(p["name"])
        return f"{d.get('number')} people are in space: " + "; ".join(
            f"{len(v)} on the {k}" for k, v in crafts.items())

    @tool("space_fact", "A short space or astrophysics fact (a new one each day).")
    async def space_fact(self) -> str:
        return fact_for_day()


SPACE_FACTS = [
    "A day on Venus is longer than its year: it turns once every 243 Earth days but goes round the Sun in 225.",
    "Neutron stars are so dense that a teaspoon of one would weigh about a billion tonnes on Earth.",
    "The light from the Sun is about 8 minutes and 20 seconds old when it reaches you.",
    "Olympus Mons on Mars is about 22 kilometres high, more than twice the height of Everest.",
    "The ISS goes round the Earth about every 90 minutes, so its crew see 16 sunrises a day.",
    "Jupiter's Great Red Spot is a storm wider than the Earth, and it has been seen for over 350 years.",
    "The Voyager 1 probe, launched in 1977, is the most distant human-made object, more than 24 billion kilometres away.",
    "Saturn's rings are mostly ice, and they're only about 10 metres thick in many places.",
    "The Andromeda galaxy is heading towards us and should merge with the Milky Way in about 4.5 billion years.",
    "Chandrayaan-3 made India the first country to land near the Moon's south pole, in August 2023.",
    "A black hole's event horizon for the Sun's mass would be only about 3 kilometres across.",
    "The cosmic microwave background is light left over from about 380,000 years after the Big Bang.",
    "On Mars, sunsets look blue, because fine dust scatters blue light forward towards your eyes.",
    "The James Webb Space Telescope sits about 1.5 million kilometres from Earth, at a point called L2.",
    "Pulsars spin so regularly that some keep time as well as atomic clocks.",
    "There are more stars in the observable universe than grains of sand on all of Earth's beaches.",
    "The Moon drifts about 3.8 centimetres further from Earth every year.",
    "Europa, a moon of Jupiter, likely has a salty ocean under its ice with more water than all Earth's oceans.",
    "Aditya-L1, India's solar observatory, watches the Sun from the L1 point, 1.5 million kilometres sunwards.",
    "The footprints left on the Moon by Apollo astronauts can last millions of years, as there's no wind to erase them.",
    "Gravitational waves from two merging black holes were first detected in 2015, stretching LIGO's arms by less than a proton's width.",
    "Uranus spins on its side, tilted about 98 degrees, probably after a giant collision long ago.",
    "The Sun makes up about 99.8 percent of all the mass in the solar system.",
    "Mercury has almost no air, so its temperature swings from about 430 degrees in the day to minus 180 at night.",
    "Light from the most distant galaxies Webb has seen left them over 13 billion years ago.",
    "Titan, Saturn's largest moon, has rivers and lakes, but they're made of liquid methane and ethane.",
    "A teaspoon of a white dwarf star would weigh about 5 tonnes.",
    "Mars has the largest canyon in the solar system, Valles Marineris, about 4,000 kilometres long.",
    "The first image of a black hole, M87 star, was released in 2019 by the Event Horizon Telescope.",
    "Space isn't completely silent for plasma waves: spacecraft have recorded them and turned them into sound.",
    "Comets' tails always point away from the Sun, pushed by the solar wind and sunlight.",
]


def fact_for_day(day: "date | None" = None) -> str:
    from datetime import date as _date  # noqa: PLC0415

    d = day or _date.today()
    return SPACE_FACTS[d.toordinal() % len(SPACE_FACTS)]

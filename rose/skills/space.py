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

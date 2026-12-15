"""Satellites overhead: TLE parsing, sky map geometry and the no-ephem path."""

from __future__ import annotations

import pytest

from rosekit.core.context import Context
from rosekit.core.pages import get_pages
from rosekit.core.settings import Settings
from rosekit.skills import satellites as sat

L1 = "1 25544U 98067A   08264.51782528 -.00002182  00000-0 -11606-4 0  2927"
L2 = "2 25544  51.6416 247.4627 0006703 130.5360 325.0288 15.72125391563537"


def test_tle_checksum():
    assert sat.tle_checksum(L1) == 7 and sat.tle_line_ok(L1)
    assert sat.tle_line_ok(L2)
    assert not sat.tle_line_ok(L1[:68] + "3")
    assert not sat.tle_line_ok("1 short")


def test_parse_tle_with_and_without_names():
    bad = L2[:68] + "0"
    text = f"ISS (ZARYA)             \r\n{L1}\r\n{L2}\r\n\r\nBROKEN\n{L1}\n{bad}\n{L1}\n{L2}\n"
    got = sat.parse_tle(text)
    assert [g["name"] for g in got] == ["ISS (ZARYA)", "Satellite 25544"]
    assert got[0]["norad"] == 25544 and got[0]["line1"] == L1
    assert len(sat.parse_tle(text, check=False)) == 3
    assert sat.parse_tle("") == [] and sat.parse_tle("garbage\nmore") == []


def test_azel_to_xy_polar_projection():
    assert sat.azel_to_xy(123, 90) == pytest.approx((0.0, 0.0))
    assert sat.azel_to_xy(0, 0) == pytest.approx((0.0, -1.0))  # north on top
    assert sat.azel_to_xy(180, 0) == pytest.approx((0.0, 1.0))
    assert sat.azel_to_xy(90, 0) == pytest.approx((-1.0, 0.0))  # east on the left, like a star chart overhead
    assert sat.azel_to_xy(90, 0, mirror=False) == pytest.approx((1.0, 0.0))
    assert sat.azel_to_xy(180, 45, radius=200) == pytest.approx((0.0, 100.0))
    assert sat.azel_to_xy(270, 60) == pytest.approx((1 / 3, 0.0))


def test_look_angles():
    az, el, rng = sat.look_angles(28.6, 77.2, 0, 28.6, 77.2, 420)
    assert el == pytest.approx(90, abs=0.01) and rng == pytest.approx(420, abs=0.5)
    az, el, _ = sat.look_angles(28.6, 77.2, 0, 31.6, 77.2, 420)
    assert min(az, 360 - az) < 0.5 and 10 < el < 60
    az, el, _ = sat.look_angles(28.6, 77.2, 0, 28.6, 80.2, 420)
    assert az == pytest.approx(90, abs=3)
    _, el, _ = sat.look_angles(28.6, 77.2, 0, -28.6, -102.8, 420)
    assert el < 0  # other side of the Earth


def test_ranking_and_speech():
    sats = [
        {"name": "STARLINK-1007", "norad": 44713, "az": 10, "el": 70, "visible": False},
        {"name": "SL-16 R/B", "norad": 22285, "az": 200, "el": 30, "visible": True},
        {"name": "ISS (ZARYA)", "norad": 25544, "az": 225, "el": 15, "visible": False},
    ]
    ranked = sat.rank_overhead(sats)
    assert [s["norad"] for s in ranked] == [25544, 22285, 44713]
    text = sat.spoken_overhead(ranked, 10)
    assert text.startswith("3 satellites are above 10 degrees. The ISS in the south-west, 15 degrees up")
    assert "an old SL-16 rocket stage in the south, 30 degrees up, and you can see it" in text
    assert "Starlink-1007" in text
    assert "Nothing I track" in sat.spoken_overhead([], 10)
    pts = sat.map_points(ranked)
    assert pts[0]["notable"] and pts[0]["name"] == "the ISS"
    assert pts[1]["visible"]


class FakeResp:
    def __init__(self, data):
        self.data = data
        self.text = ""

    def raise_for_status(self):
        return None

    def json(self):
        return self.data


class FakeClient:
    payload: dict = {}
    urls: list = []

    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def get(self, url, params=None):
        FakeClient.urls.append(url)
        return FakeResp(FakeClient.payload)


async def test_without_ephem_falls_back_to_iss(monkeypatch):
    monkeypatch.setattr(sat, "_ephem", lambda: None)
    monkeypatch.setattr(sat.httpx, "AsyncClient", FakeClient)
    ctx = Context(settings=Settings.load())
    skill = sat.Satellites(ctx)
    await skill.start()
    lat, lon = ctx.settings.get("space", "latitude"), ctx.settings.get("space", "longitude")
    FakeClient.payload = {"latitude": lat + 2, "longitude": lon, "altitude": 420, "visibility": "daylight"}
    text = await skill.satellites_overhead()
    assert text.startswith("The ISS is up in the north") and "pip install ephem" in text
    st = get_pages(ctx).state("skymap")
    assert st["points"][0]["name"] == "the ISS" and "ephem" in st["note"]
    assert get_pages(ctx).pages["skymap"].phone_ok is True

    FakeClient.payload = {"latitude": -lat, "longitude": lon + 180, "altitude": 420}
    text = await skill.satellites_overhead()
    assert text.startswith("The ISS isn't above you") and get_pages(ctx).state("skymap")["points"] == []
    assert await skill.next_iss_pass() == sat.NEED_EPHEM
    assert all("wheretheiss" in u for u in FakeClient.urls)


async def test_tle_cache_is_reused(monkeypatch):
    ctx = Context(settings=Settings.load())
    skill = sat.Satellites(ctx)
    calls = []

    class Client(FakeClient):
        async def get(self, url, params=None):
            calls.append(params["GROUP"])
            r = FakeResp({})
            r.text = f"ISS (ZARYA)\n{L1}\n{L2}\n"
            return r

    monkeypatch.setattr(sat.httpx, "AsyncClient", Client)
    first = await skill.tles()
    second = await skill.tles()
    assert [t["norad"] for t in first] == [25544] == [t["norad"] for t in second]  # deduped across groups
    assert calls == ["visual", "stations"]

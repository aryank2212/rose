"""Orbit simulator: the JPL approximation and the page state."""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

import pytest

from rosekit.core.context import Context
from rosekit.core.pages import get_pages
from rosekit.core.settings import Settings
from rosekit.skills import orbits as orb


def jd(y: int, m: int, d: int, h: int = 0) -> float:
    return orb.julian_date(datetime(y, m, d, h, tzinfo=timezone.utc))


def test_julian_date_of_j2000():
    assert orb.julian_date(datetime(2000, 1, 1, 12, tzinfo=timezone.utc)) == pytest.approx(2451545.0)
    assert orb.date_from_jd(2451545.0) == datetime(2000, 1, 1, 12, tzinfo=timezone.utc)


def test_earth_at_j2000_matches_known_position():
    x, y, z = orb.planet_position("Earth", 2451545.0)
    assert x == pytest.approx(-0.1771, abs=0.01)
    assert y == pytest.approx(0.9672, abs=0.01)
    assert abs(z) < 1e-4


def test_earth_stays_about_one_au_and_is_closest_in_january():
    for k in range(0, 40 * 365, 37):
        r = math.dist(orb.planet_position("Earth", 2451545.0 + k), (0, 0, 0))
        assert 0.982 < r < 1.018
    jan = math.dist(orb.planet_position("Earth", jd(2026, 1, 3)), (0, 0, 0))
    jul = math.dist(orb.planet_position("Earth", jd(2026, 7, 4)), (0, 0, 0))
    assert jan < 0.985 < 1.015 < jul


def test_mars_distance_range():
    for k in range(0, 30 * 365, 23):
        r = math.dist(orb.planet_position("Mars", 2451545.0 + k), (0, 0, 0))
        assert 1.38 <= r <= 1.67
        d = orb.distance_from_earth("Mars", 2451545.0 + k)
        assert 0.37 <= d <= 2.69


def test_known_close_approaches():
    # Mars was 0.415 AU away on 6 October 2020; Jupiter about 3.95 AU at its 2022 opposition.
    assert orb.distance_from_earth("Mars", jd(2020, 10, 6)) == pytest.approx(0.415, abs=0.01)
    assert orb.distance_from_earth("Jupiter", jd(2022, 9, 26)) == pytest.approx(3.95, abs=0.03)


def test_all_planets_sit_near_their_semi_major_axis():
    for name, (base, _rate) in orb.ELEMENTS.items():
        r = math.dist(orb.planet_position(name, jd(2026, 12, 13)), (0, 0, 0))
        a, e = base[0], base[1]
        assert a * (1 - e) - 0.01 <= r <= a * (1 + e) + 0.01, name


def test_kepler_solution_satisfies_the_equation():
    for m in (0.1, 1.0, 2.5, -2.0):
        for e in (0.0, 0.2, 0.9):
            big_e = orb.solve_kepler(m, e)
            assert big_e - e * math.sin(big_e) == pytest.approx(m, abs=1e-10)


def test_find_planet_and_unknown():
    assert orb.find_planet("mars") == "Mars"
    assert orb.find_planet("Jup") == "Jupiter"
    assert orb.find_planet("the sun") == "Sun"
    assert orb.find_planet("Pluto") is None
    assert orb.planet_position("sun", 2451545.0) == (0.0, 0.0, 0.0)
    with pytest.raises(ValueError):
        orb.planet_position("Pluto", 2451545.0)
    assert "don't know" in orb.where_text("Vulcan", 2451545.0)


def test_where_text_speaks_distance():
    text = orb.where_text("Mars", jd(2020, 10, 6))
    assert text.startswith("Mars is 0.41 AU from Earth")
    assert "million kilometres" in text
    assert "*" not in text


def test_sim_jd_runs_at_speed():
    st = {"jd": 2451545.0, "set_at": 1000.0, "speed_days_per_sec": 10.0}
    assert orb.sim_jd(st, now=1003.0) == pytest.approx(2451575.0)


async def test_skill_state_page_and_tools(monkeypatch):
    ctx = Context(settings=Settings.load())
    skill = orb.Orbits(ctx)
    await skill.start()
    pages = get_pages(ctx)
    page = pages.pages["orbits"]
    assert "cdn.jsdelivr.net/npm/three" in page.html
    assert "252.2503235" in page.html  # the same element table is in the page
    st = pages.state("orbits")
    assert st["focus"] == "Sun" and st["speed_days_per_sec"] == 1.0 and "date" in st

    before = orb.sim_jd(st)
    assert "a second" in await skill.orbits_speed(365.25)
    assert st["speed_days_per_sec"] == 365.25
    assert orb.sim_jd(st) == pytest.approx(before, abs=0.5)  # the clock carries on from where it was
    assert "Paused" in await skill.orbits_speed(0)
    assert "number" in await skill.orbits_speed("fast")

    assert await skill.orbits_focus("saturn") == "Looking at Saturn."
    assert st["focus"] == "Saturn"
    assert "don't know" in await skill.orbits_focus("Pluto")

    assert "AU from Earth" in await skill.orbits_where("Venus")

    opened = []
    monkeypatch.setattr("rosekit.desktop.extras.open_path", lambda u: opened.append(u))
    assert "solar system" in await skill.orbits_open()
    assert opened == [pages.url("orbits")]
    now_jd = orb.julian_date(datetime.now(timezone.utc))
    assert abs(st["jd"] - now_jd) < 0.01


def test_dates_near_today_are_stable():
    today = datetime.now(timezone.utc)
    for k in range(0, 400, 50):
        x, y, z = orb.planet_position("Neptune", orb.julian_date(today + timedelta(days=k)))
        assert 29.7 < math.dist((x, y, z), (0, 0, 0)) < 30.4

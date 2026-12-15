"""Emergency phrase: location helpers, the single yes, and never sending without it."""

from __future__ import annotations

import asyncio

import pytest

from rosekit.core.context import Context
from rosekit.core.settings import OwnerPass, Settings
from rosekit.skills.emergency import (
    NOT_SET, Emergency, emergency_text, maps_link, parse_coords, parse_ipapi, phrase_matches, place_from_text,
)


def test_location_helpers():
    p = parse_ipapi({"city": "Pune", "region": "Maharashtra", "country_name": "India",
                     "latitude": 18.52, "longitude": 73.85})
    assert p.label == "near Pune, Maharashtra, India" and p.approximate
    assert p.link == maps_link(18.52, 73.85) == "https://www.google.com/maps/search/?api=1&query=18.52000,73.85000"
    assert parse_ipapi({"error": True, "reason": "RateLimited"}) is None
    assert parse_ipapi({"latitude": "x"}) is None
    assert parse_coords("18.52, 73.85") == (18.52, 73.85)
    assert parse_coords("100, 10") is None
    fixed = place_from_text("12 Example Road, Pune")
    assert fixed.lat is None and "query=12+Example+Road%2C+Pune" in fixed.link
    assert place_from_text("18.5,73.8").lat == 18.5
    text = emergency_text("Sam", p)
    assert "Sam" in text and "approximate" in text and p.link in text
    assert "couldn't find a location" in emergency_text("Sam", None)


def test_phrase_match_is_exact():
    assert phrase_matches("Red alert protocol.", "red alert protocol")
    assert phrase_matches("  RED   ALERT  protocol!", "red alert protocol")
    assert not phrase_matches("what is the red alert protocol", "red alert protocol")
    assert not phrase_matches("red alert protocol", "")


@pytest.fixture
def ctx(monkeypatch):
    c = Context(settings=Settings.load())
    return c


def _set_contact(ctx, value="123456"):
    ctx.settings.set("owner_only", "emergency_contact", value, owner=OwnerPass("settings-window"))


def _skill(ctx):
    skill = Emergency(ctx)
    calls = []

    async def fake_tg(method, **params):
        calls.append((method, params))
        return {}

    async def fake_json(url):
        return {"city": "Pune", "country_name": "India", "latitude": 18.52, "longitude": 73.85}

    skill._telegram = fake_tg
    skill._get_json = fake_json
    return skill, calls


async def test_not_set(ctx):
    skill, calls = _skill(ctx)
    assert await skill.emergency() == NOT_SET
    _set_contact(ctx)
    assert "token isn't set" in await skill.emergency()
    assert calls == []


async def test_sends_after_one_yes(ctx, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "test-token")
    _set_contact(ctx)
    asked = []

    async def yes(action):
        asked.append(action)
        return True

    ctx.guard.add_approver(yes)
    skill, calls = _skill(ctx)
    result = await skill.emergency()
    assert result.startswith("Sent.")
    assert len(asked) == 1 and asked[0].kind == "send_message"
    assert asked[0].summary == "Send your location to your emergency contact"
    assert [m for m, _ in calls] == ["sendMessage", "sendLocation"]
    assert calls[0][1]["chat_id"] == "123456" and "Pune" in calls[0][1]["text"]
    assert calls[1][1]["latitude"] == 18.52


async def test_no_yes_no_send(ctx, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "test-token")
    _set_contact(ctx)

    async def no(action):
        return False

    ctx.guard.add_approver(no)
    skill, calls = _skill(ctx)
    assert "Not sent" in await skill.emergency()
    assert calls == []


async def test_fixed_place_and_send_failure(ctx, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "test-token")
    _set_contact(ctx)
    ctx.settings.set("emergency", "fixed_place", "12 Example Road")

    async def yes(action):
        return True

    ctx.guard.add_approver(yes)
    skill, _ = _skill(ctx)

    async def failing(method, **params):
        raise RuntimeError("Telegram said: chat not found")

    async def no_lookup(url):
        raise AssertionError("must not look up the IP when a fixed place is set")

    skill._telegram = failing
    skill._get_json = no_lookup
    result = await skill.emergency()
    assert result.startswith("Not sent: Telegram said: chat not found")


async def test_voice_phrase_triggers_tool(ctx, monkeypatch):
    skill, _ = _skill(ctx)
    ran, said = [], []

    async def fake_emergency():
        ran.append(1)
        return "Sent."

    async def fake_say(text):
        said.append(text)

    skill.emergency = fake_emergency
    ctx.say = fake_say
    await skill.start()
    await ctx.bus.emit("voice.command", source="voice", text="what's the weather")
    await ctx.bus.emit("voice.command", source="voice", text="red alert protocol", guest=True)
    await ctx.bus.emit("voice.command", source="voice", text="Red alert protocol")
    for _ in range(5):
        await asyncio.sleep(0)
    await skill.stop()
    assert ran == [1] and said == ["Sent."]

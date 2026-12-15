"""Smart home link: matching, safety rules and the skill against a mocked Home Assistant."""

from __future__ import annotations

import json

import httpx
import pytest

from rosekit.core.context import Context
from rosekit.core.settings import Settings
from rosekit.skills.smart_home import (
    SmartHome, describe, is_forbidden, match_entity, needs_ask, parse_level,
)

STATES = [
    {"entity_id": "light.bedroom", "state": "on", "attributes": {"friendly_name": "Bedroom Light", "brightness": 153}},
    {"entity_id": "light.kitchen_ceiling", "state": "off", "attributes": {"friendly_name": "Kitchen Ceiling"}},
    {"entity_id": "fan.bedroom_fan", "state": "off", "attributes": {"friendly_name": "Bedroom Fan",
                                                                    "preset_modes": ["sleep"]}},
    {"entity_id": "switch.heater_plug", "state": "off", "attributes": {"friendly_name": "Heater Plug"}},
    {"entity_id": "switch.desk_plug", "state": "off", "attributes": {"friendly_name": "Desk Plug"}},
    {"entity_id": "climate.living_ac", "state": "cool",
     "attributes": {"friendly_name": "Living Room AC", "temperature": 24, "current_temperature": 27}},
    {"entity_id": "lock.front_door", "state": "locked", "attributes": {"friendly_name": "Front Door"}},
    {"entity_id": "cover.garage", "state": "closed", "attributes": {"friendly_name": "Garage Door"}},
    {"entity_id": "alarm_control_panel.home", "state": "armed_away", "attributes": {"friendly_name": "Home Alarm"}},
    {"entity_id": "sensor.cpu", "state": "12", "attributes": {"friendly_name": "CPU"}},
]


def eid(m):
    return m.entity["entity_id"] if m.entity else None


# -- pure helpers --------------------------------------------------------------------------
def test_match_entity_by_name_and_hint():
    assert eid(match_entity(STATES, "bedroom light")) == "light.bedroom"
    assert eid(match_entity(STATES, "the bedroom fan")) == "fan.bedroom_fan"
    assert eid(match_entity(STATES, "heater")) == "switch.heater_plug"
    assert eid(match_entity(STATES, "kitchen lights")) == "light.kitchen_ceiling"
    assert eid(match_entity(STATES, "the AC")) == "climate.living_ac"
    assert eid(match_entity(STATES, "garage")) == "cover.garage"
    assert eid(match_entity(STATES, "spaceship")) is None
    assert eid(match_entity(STATES, "cpu")) is None  # sensors aren't in the domain list


def test_match_entity_uses_areas_and_reports_ties():
    states = [{"entity_id": "light.lamp_1", "state": "off", "attributes": {"friendly_name": "Lamp"}},
              {"entity_id": "light.lamp_2", "state": "off", "attributes": {"friendly_name": "Lamp"}}]
    m = match_entity(states, "study lamp", areas={"light.lamp_2": "Study"})
    assert eid(m) == "light.lamp_2" and not m.others
    tie = match_entity(states, "lamp")
    assert tie.entity is not None and tie.others


def test_safety_rules():
    by = {e["entity_id"]: e for e in STATES}
    assert is_forbidden(by["lock.front_door"])
    assert is_forbidden(by["cover.garage"])
    assert is_forbidden(by["alarm_control_panel.home"])
    assert not is_forbidden(by["switch.desk_plug"])
    ask = ["heater", "geyser", "iron", "oven", "lock", "switch.desk_plug"]
    assert needs_ask(by["switch.heater_plug"], ask)
    assert needs_ask(by["switch.desk_plug"], ask)
    assert not needs_ask(by["light.bedroom"], ask)
    assert not needs_ask({"entity_id": "light.environment", "attributes": {"friendly_name": "Environment"}}, ["iron"])


@pytest.mark.parametrize("text,value", [("40", 40), ("40%", 40), ("half", 50), ("high", 100), ("low", 33),
                                        ("150", 100), ("off", 0), ("purple", None)])
def test_parse_level(text, value):
    assert parse_level(text) == value


def test_describe():
    by = {e["entity_id"]: e for e in STATES}
    assert describe(by["light.bedroom"]) == "Bedroom Light is on at 60%."
    assert describe(by["climate.living_ac"]) == "Living Room AC is set to cool at 24 degrees, and it's 27 in the room."
    assert describe({"entity_id": "fan.x", "state": "unavailable", "attributes": {}}) == "X is unavailable right now."


# -- the skill ----------------------------------------------------------------------------
class FakeHA:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.auth: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.auth.append(request.headers.get("authorization", ""))
        if request.url.path == "/api/states":
            return httpx.Response(200, json=STATES)
        if request.url.path == "/api/template":
            return httpx.Response(200, text=json.dumps([["light.bedroom", "Bedroom"]]))
        if request.url.path.startswith("/api/services/"):
            self.calls.append((request.url.path, json.loads(request.content)))
            return httpx.Response(200, json=[])
        return httpx.Response(404)


def make(monkeypatch, allow: bool | None = True):
    monkeypatch.setenv("HOME_ASSISTANT_TOKEN", "test-token")
    ctx = Context(settings=Settings.load())
    asked = []

    async def approver(action):
        asked.append(action)
        return allow

    ctx.guard.add_approver(approver)
    skill = SmartHome(ctx)
    ha = FakeHA()
    skill.transport = httpx.MockTransport(ha.handler)
    return ctx, skill, ha, asked


async def test_missing_token_is_explained(monkeypatch):
    monkeypatch.delenv("HOME_ASSISTANT_TOKEN", raising=False)
    skill = SmartHome(Context(settings=Settings.load()))
    assert "HOME_ASSISTANT_TOKEN" in await skill.home_devices()


async def test_turn_light_off_without_asking_and_undo(monkeypatch):
    ctx, skill, ha, asked = make(monkeypatch)
    assert await skill.home_turn("bedroom light", "off") == "Bedroom Light is off."
    assert ha.calls == [("/api/services/light/turn_off", {"entity_id": "light.bedroom"})]
    assert not asked
    assert ha.auth[0] == "Bearer test-token"
    await ctx.undo.undo()
    assert ha.calls[-1] == ("/api/services/light/turn_on", {"entity_id": "light.bedroom", "brightness_pct": 60})


async def test_heater_plug_asks_first(monkeypatch):
    ctx, skill, ha, asked = make(monkeypatch, allow=False)
    reply = await skill.home_turn("heater", "on")
    assert "left Heater Plug" in reply
    assert asked and asked[0].kind == "power"
    assert ha.calls == []


async def test_heater_plug_runs_when_allowed(monkeypatch):
    ctx, skill, ha, asked = make(monkeypatch, allow=True)
    assert await skill.home_turn("heater plug", "on") == "Heater Plug is on."
    assert ha.calls == [("/api/services/switch/turn_on", {"entity_id": "switch.heater_plug"})]


@pytest.mark.parametrize("device", ["front door", "garage door", "home alarm"])
async def test_never_touches_locks_covers_alarms(monkeypatch, device):
    ctx, skill, ha, asked = make(monkeypatch)
    reply = await skill.home_turn(device, "off")
    assert "I don't" in reply
    assert ha.calls == [] and not asked
    assert "I don't" in await skill.home_set(device, "50")


async def test_climate_is_read_only(monkeypatch):
    ctx, skill, ha, asked = make(monkeypatch)
    reply = await skill.home_turn("the AC", "off")
    assert "don't change it" in reply and ha.calls == []
    assert "24 degrees" in await skill.home_state("ac")


async def test_set_brightness_and_fan(monkeypatch):
    ctx, skill, ha, asked = make(monkeypatch)
    assert await skill.home_set("bedroom light", "40%") == "Bedroom Light is at 40%."
    assert ha.calls[-1] == ("/api/services/light/turn_on", {"entity_id": "light.bedroom", "brightness_pct": 40})
    assert await skill.home_set("bedroom fan", "high") == "Bedroom Fan is at 100%."
    assert ha.calls[-1] == ("/api/services/fan/set_percentage", {"entity_id": "fan.bedroom_fan", "percentage": 100})
    assert await skill.home_set("bedroom fan", "sleep") == "Bedroom Fan is on sleep."
    assert "Say a brightness" in await skill.home_set("bedroom light", "purple")


async def test_devices_list_and_already(monkeypatch):
    ctx, skill, ha, asked = make(monkeypatch)
    listing = await skill.home_devices()
    assert "Lights: Bedroom Light, Kitchen Ceiling." in listing and "Plugs:" in listing
    assert "Front Door" not in listing
    assert await skill.home_devices("fans") == "Fans: Bedroom Fan."
    assert await skill.home_turn("bedroom light", "on") == "Bedroom Light is already on."


async def test_unreachable_and_bad_token(monkeypatch):
    ctx, skill, ha, asked = make(monkeypatch)

    def down(request):
        raise httpx.ConnectError("no route", request=request)

    skill.transport = httpx.MockTransport(down)
    assert await skill.home_state("bedroom light") == "I couldn't reach Home Assistant at anton."
    skill.transport = httpx.MockTransport(lambda r: httpx.Response(401))
    assert "turned down the token" in await skill.home_state("bedroom light")

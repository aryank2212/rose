"""Personality dial: parsing, the prompt line, presets and storage."""

from __future__ import annotations

from rosekit.core.context import Context
from rosekit.core.settings import Settings
from rosekit.skills.personality import (
    PRESETS,
    Personality,
    matching_preset,
    parse_level,
    parse_preset,
    parse_trait,
    personality_prompt,
)


def test_parse_trait_aliases():
    assert parse_trait("Humour") == "wit"
    assert parse_trait("how formal") == "formality"
    assert parse_trait("talkative") == "chattiness"
    assert parse_trait("volume") is None


def test_parse_level_numbers_words_and_steps():
    assert parse_level(7) == 7
    assert parse_level("15") == 10
    assert parse_level("-3") == 2  # relative to the default current of 5
    assert parse_level("seven") == 7
    assert parse_level("high") == 8
    assert parse_level("more", current=6) == 8
    assert parse_level("less", current=1) == 0
    assert parse_level("8 out of 10") == 8
    assert parse_level("banana") is None
    assert parse_level(True) is None


def test_parse_preset():
    assert parse_preset("Jarvis") == "jarvis"
    assert parse_preset("be like a butler") == "jarvis"
    assert parse_preset("buddy mode") == "buddy"
    assert parse_preset("pirate") is None


def test_prompt_is_pure_and_keeps_the_rules():
    line = personality_prompt(PRESETS["jarvis"])
    assert "formality 8, wit 6, chattiness 3" in line
    assert "English only" in line and "never overrides" in line
    assert personality_prompt(PRESETS["jarvis"]) == line
    assert personality_prompt(PRESETS["buddy"]) != line
    assert personality_prompt(PRESETS["buddy"], on=False) == ""
    assert "Don't joke" in personality_prompt({"wit": 0, "formality": 5, "chattiness": 5})
    # Out-of-range or junk values are clamped, never passed through.
    assert "wit 10" in personality_prompt({"wit": 99, "formality": -4, "chattiness": "x"})


def test_matching_preset():
    assert matching_preset(PRESETS["buddy"]) == "buddy"
    assert matching_preset({"wit": 1, "formality": 1, "chattiness": 1}) == ""


async def test_skill_sets_publishes_and_remembers():
    ctx = Context(settings=Settings.load())
    events = []
    ctx.bus.on("personality.changed", lambda e: events.append(e["prompt"]))
    skill = Personality(ctx)
    await skill.start()
    assert "formality 4, wit 4, chattiness 4" in ctx.extras["personality_prompt"]
    assert await skill.set_personality("humor", "9") == "Wit is now 9 out of ten."
    assert "wit 9" in ctx.extras["personality_prompt"]
    assert "Which one" in await skill.set_personality("loudness", 3)
    assert "What level" in await skill.set_personality("wit", "lots and lots")
    reply = await skill.personality_preset("Jarvis")
    assert reply.startswith("Switched to the Jarvis style.")
    assert "formality 8, wit 6, chattiness 3" in ctx.extras["personality_prompt"]
    assert "Jarvis" in await skill.personality_status()
    # Saved: a new instance (after a restart) has the same levels.
    again = Personality(ctx)
    assert again.levels == PRESETS["jarvis"]
    import asyncio

    await asyncio.sleep(0.01)
    assert events and "wit 6" in events[-1]
    await skill.stop()
    assert "personality_prompt" not in ctx.extras


async def test_switched_off_in_settings():
    ctx = Context(settings=Settings.load())
    ctx.settings.set("personality", "on", False)
    skill = Personality(ctx)
    await skill.start()
    assert ctx.extras["personality_prompt"] == ""
    assert "off" in await skill.personality_status()
    assert "won't show" in await skill.set_personality("wit", 2)

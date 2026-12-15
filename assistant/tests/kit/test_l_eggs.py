"""Easter eggs: phrases, quotes, rarity and the achievement hooks."""

from __future__ import annotations

import asyncio
import random
import time

import pytest

from rosekit.core.context import Context
from rosekit.core.jobs import get_jobs
from rosekit.core.settings import Settings
from rosekit.skills.easter_eggs import (
    QUOTES,
    EasterEggs,
    EggGate,
    achievement_from_tool,
    format_quote,
    match_phrase,
    pick_quote,
)


@pytest.mark.parametrize("said", ["I am Iron Man", "i am iron man!", "Rose, are you there?", "are you there",
                                  "What is the answer to everything?", "what's the answer to everything",
                                  "Make it so.", "Open the pod bay doors, HAL", "hey rose open the pod bay doors please"])
def test_phrases_match(said):
    assert match_phrase(said)


@pytest.mark.parametrize("said", ["make it so the volume is 20", "open the door", "", "what is the answer",
                                  "is iron man a good movie"])
def test_ordinary_requests_dont_match(said):
    assert match_phrase(said) is None


def test_quotes_are_attributed_to_the_named_scientists():
    assert len(QUOTES) >= 25
    authors = {q[1] for q in QUOTES}
    assert authors == {"Richard Feynman", "Carl Sagan", "Marie Curie", "A. P. J. Abdul Kalam", "Srinivasa Ramanujan",
                       "Subrahmanyan Chandrasekhar", "Vikram Sarabhai", "Nikola Tesla", "Albert Einstein",
                       "Stephen Hawking"}
    assert all(q[0] and q[2] for q in QUOTES)
    assert len({q[0] for q in QUOTES}) == len(QUOTES)
    line = format_quote(QUOTES[1], "Done. ")
    assert line == 'Done. As Richard Feynman put it: "What I cannot create, I do not understand."'
    assert pick_quote("focus", random.Random(1))[1] in ("Richard Feynman", "Albert Einstein",
                                                         "Subrahmanyan Chandrasekhar", "Nikola Tesla")


def test_gate_chance_and_cooldown():
    now = [0.0]

    class Rng:
        values = [0.1, 0.5, 0.2]

        def random(self):
            return self.values.pop(0)

    gate = EggGate(chance=0.3, cooldown=600, rng=Rng(), clock=lambda: now[0])
    assert gate.allow()            # 0.1 < 0.3
    now[0] = 100
    assert not gate.allow()        # cooldown (no roll used)
    now[0] = 700
    assert not gate.allow()        # 0.5 >= 0.3
    assert gate.allow()            # 0.2


def test_achievements_from_tools():
    assert achievement_from_tool("habit_done", {}, "Nice, run done. That's 7 days in a row.") == "habit"
    assert achievement_from_tool("habit_done", {}, "Nice, run done. That's 8 days in a row.") is None
    assert achievement_from_tool("end_focus", {}, "Focus off.", focus_minutes=95) == "focus"
    assert achievement_from_tool("end_focus", {}, "Focus off.", focus_minutes=50) is None
    assert achievement_from_tool("run_command", {"command": "git commit -m 'x'"}, "[main 1a2b] x") == "commit"
    assert achievement_from_tool("run_command", {"command": "git commit"}, "nothing to commit") is None
    assert achievement_from_tool("run_command", {"command": "git commit"}, "Not done: you didn't allow it.") is None


async def _settle():
    for _ in range(5):
        await asyncio.sleep(0)


async def test_hooks_say_a_quote_rarely():
    ctx = Context(settings=Settings.load())
    ctx.settings.values["eggs"]["chance"] = 1.0
    notices = []
    ctx.bus.on("notice", lambda e: notices.append(e.data) if e.get("kind") == "eggs" else None)
    skill = EasterEggs(ctx)
    await skill.start()
    assert ctx.extras["easter_egg_match"] is match_phrase
    for listener in ctx.tools.listeners:
        listener("habit_done", {"habit": "run"}, "Nice, run done. That's 30 days in a row.")
    await _settle()
    assert len(notices) == 1 and "put it" in notices[0]["text"] and notices[0]["priority"] == "high"
    await ctx.bus.emit("git.commit")                       # within the cooldown: quiet
    assert len(notices) == 1
    skill.gate.last = -1e18
    board = get_jobs(ctx)
    job = board.add("Build the deck")
    job.started = time.time() - 300
    board.finish(job.id, "done")
    await _settle()
    assert len(notices) == 2
    await skill.stop()
    assert "easter_egg_match" not in ctx.extras and not ctx.tools.listeners


async def test_disabled_and_tool():
    ctx = Context(settings=Settings.load())
    ctx.settings.values["eggs"]["enabled"] = False
    ctx.settings.values["eggs"]["chance"] = 1.0
    skill = EasterEggs(ctx)
    assert not await skill.celebrate("big")
    assert "put it" in await skill.easter_egg()

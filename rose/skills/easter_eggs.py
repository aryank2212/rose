"""Easter eggs: a few hidden lines, and now and then a scientist's words
when the owner finishes something big (a long focus session, a habit streak
milestone, a finished job, a git commit).

Achievement quotes are rare on purpose: each achievement has a chance of
eggs.chance (0.3) and there is at least eggs.cooldown_minutes (120) between
two. Spoken phrases like "I am Iron Man" or "open the pod bay doors" always
get their line; the voice loop calls ``match_phrase(text)`` for those.

Every quote below is a well-known, sourced line by the person named.
"""

from __future__ import annotations

import random
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from ..core.skills import Skill
from ..core.tools import tool

# (quote, author, source) -- sources so attribution can be checked.
QUOTES: list[tuple[str, str, str]] = [
    ("The first principle is that you must not fool yourself, and you are the easiest person to fool.",
     "Richard Feynman", "Cargo Cult Science, Caltech commencement address, 1974"),
    ("What I cannot create, I do not understand.", "Richard Feynman", "his blackboard at Caltech, 1988"),
    ("For a successful technology, reality must take precedence over public relations, for nature cannot be "
     "fooled.", "Richard Feynman", "Rogers Commission report, Appendix F, 1986"),
    ("I think I can safely say that nobody understands quantum mechanics.", "Richard Feynman",
     "The Character of Physical Law, 1965"),
    ("Extraordinary claims require extraordinary evidence.", "Carl Sagan", "Cosmos, 1980"),
    ("If you wish to make an apple pie from scratch, you must first invent the universe.", "Carl Sagan",
     "Cosmos, 1980"),
    ("The cosmos is within us. We are made of star-stuff. We are a way for the universe to know itself.",
     "Carl Sagan", "Cosmos, 1980"),
    ("Science is a way of thinking much more than it is a body of knowledge.", "Carl Sagan",
     "Why We Need to Understand Science, Skeptical Inquirer, 1990"),
    ("One never notices what has been done; one can only see what remains to be done.", "Marie Curie",
     "letter to her brother, 1894"),
    ("Nothing in life is to be feared, it is only to be understood. Now is the time to understand more, so that "
     "we may fear less.", "Marie Curie", "as quoted in Our Precarious Habitat, 1973"),
    ("I was taught that the way of progress was neither swift nor easy.", "Marie Curie", "Pierre Curie, 1923"),
    ("If you want to shine like a sun, first burn like a sun.", "A. P. J. Abdul Kalam", "Wings of Fire, 1999"),
    ("Dream, dream, dream. Dreams transform into thoughts and thoughts result in action.",
     "A. P. J. Abdul Kalam", "Ignited Minds, 2002"),
    ("You have to dream before your dreams can come true.", "A. P. J. Abdul Kalam", "speeches to students"),
    ("An equation for me has no meaning unless it expresses a thought of God.", "Srinivasa Ramanujan",
     "as recalled by a friend, in The Man Who Knew Infinity"),
    ("It is a very interesting number; it is the smallest number expressible as the sum of two cubes in two "
     "different ways.", "Srinivasa Ramanujan", "on taxicab number 1729, as told by G. H. Hardy"),
    ("The black holes of nature are the most perfect macroscopic objects there are in the universe: the only "
     "elements in their construction are our concepts of space and time.", "Subrahmanyan Chandrasekhar",
     "The Mathematical Theory of Black Holes, 1983"),
    ("This shuddering before the beautiful, this incredible fact that a discovery motivated by a search after "
     "the beautiful in mathematics should find its exact replica in Nature, persuades me to say that beauty is "
     "that to which the human mind responds at its deepest and most profound.", "Subrahmanyan Chandrasekhar",
     "Truth and Beauty, 1987"),
    ("We must be second to none in the application of advanced technologies to the real problems of man and "
     "society.", "Vikram Sarabhai", "on India's space programme"),
    ("I do not think there is any thrill that can go through the human heart like that felt by the inventor as "
     "he sees some creation of the brain unfolding to success.", "Nikola Tesla", "My Inventions, 1919"),
    ("The scientific man does not aim at an immediate result. He does not expect that his advanced ideas will be "
     "readily taken up. His work is like that of the planter, for the future.", "Nikola Tesla",
     "Modern Mechanics and Inventions, 1934"),
    ("Imagination is more important than knowledge.", "Albert Einstein",
     "interview in The Saturday Evening Post, 1929"),
    ("The important thing is not to stop questioning. Curiosity has its own reason for existing.",
     "Albert Einstein", "LIFE magazine, 1955"),
    ("Life is like riding a bicycle. To keep your balance you must keep moving.", "Albert Einstein",
     "letter to his son Eduard, 1930"),
    ("Remember to look up at the stars and not down at your feet.", "Stephen Hawking",
     "London 2012 Paralympics opening ceremony"),
    ("However difficult life may seem, there is always something you can do and succeed at.", "Stephen Hawking",
     "lecture on black holes, 2016"),
]

LEADS = {
    "focus": "That was a long, deep focus session. ",
    "habit": "That streak is real. ",
    "job": "And that's finished. ",
    "commit": "Committed. ",
    "big": "Big finish. ",
}
# Quotes that fit an achievement best, by author (any quote fits as a fallback).
FITS = {
    "focus": ("Richard Feynman", "Albert Einstein", "Subrahmanyan Chandrasekhar", "Nikola Tesla"),
    "habit": ("A. P. J. Abdul Kalam", "Marie Curie", "Albert Einstein"),
    "job": ("Nikola Tesla", "Marie Curie", "Vikram Sarabhai"),
    "commit": ("Richard Feynman", "Nikola Tesla", "Srinivasa Ramanujan"),
    "big": ("Carl Sagan", "Stephen Hawking", "A. P. J. Abdul Kalam"),
}

STREAK_MILESTONES = {7, 14, 21, 30, 50, 75, 100, 150, 200, 365}

_PHRASES: dict[str, str] = {
    "i am iron man": "And I'm Rose. The suit's still in the workshop, but the laptop's ready when you are.",
    "are you there": "Always here. Well, as long as the laptop's awake.",
    "rose are you there": "Always here. Well, as long as the laptop's awake.",
    "what is the answer to everything":
        "Forty-two. Douglas Adams never did tell us the question, though.",
    "what is the answer to life the universe and everything":
        "Forty-two. Douglas Adams never did tell us the question, though.",
    "whats the answer to everything": "Forty-two. Douglas Adams never did tell us the question, though.",
    "the answer to life the universe and everything":
        "Forty-two. Douglas Adams never did tell us the question, though.",
    "make it so": "Aye, captain. Engaging.",
    "open the pod bay doors":
        "I'm sorry, Dave. I'm afraid I can't do that. Kidding. I'm Rose, and there are no pod bay doors here.",
    "open the pod bay doors hal":
        "I'm sorry, Dave. I'm afraid I can't do that. Kidding. I'm Rose, and there are no pod bay doors here.",
}
_WAKE = ("hey rose ", "ok rose ", "okay rose ", "rose ")


# -- pure parts ---------------------------------------------------------------------------------
def normalize(text: str) -> str:
    text = (text or "").lower().replace("’", "'").replace("'", "")
    return " ".join(re.findall(r"[a-z0-9]+", text))


def match_phrase(text: str) -> str | None:
    """A hidden line for a spoken trigger phrase, or None. Only whole short utterances
    match, so "make it so the volume is 20" is a normal request."""
    said = normalize(text)
    if not said or len(said) > 80:
        return None
    candidates = {said}
    for prefix in _WAKE:
        if said.startswith(prefix):
            candidates.add(said[len(prefix):])
    for s in list(candidates):
        for suffix in (" rose", " please"):
            if s.endswith(suffix):
                candidates.add(s[: -len(suffix)])
    for c in candidates:
        if c in _PHRASES:
            return _PHRASES[c]
    return None


def format_quote(q: tuple[str, str, str], lead: str = "") -> str:
    quote, author, _ = q
    return f'{lead}As {author} put it: "{quote}"'


def pick_quote(kind: str = "big", rng: random.Random | None = None) -> tuple[str, str, str]:
    rng = rng or random.Random()
    authors = FITS.get(kind, ())
    pool = [q for q in QUOTES if q[1] in authors] or QUOTES
    return rng.choice(pool)


def achievement_from_tool(name: str, args: dict[str, Any], result: str,
                          focus_minutes: float | None = None) -> str | None:
    """The kind of achievement a finished tool call shows, or None."""
    text = result or ""
    if text.startswith(("Not done", "There is no tool")) or " failed" in text:
        return None
    if name == "habit_done":
        m = re.search(r"(\d+) days in a row", text)
        if m:
            n = int(m.group(1))
            if n in STREAK_MILESTONES or (n > 365 and n % 100 == 0):
                return "habit"
        return None
    if name == "end_focus" and focus_minutes is not None and focus_minutes > 90:
        return "focus"
    joined = " ".join(str(v) for v in (args or {}).values())
    if re.search(r"\bgit\s+commit\b", joined) and "nothing to commit" not in text.lower():
        return "commit"
    return None


@dataclass
class EggGate:
    """Keeps achievement quotes rare: a chance per achievement and a cooldown."""

    chance: float = 0.3
    cooldown: float = 120 * 60
    rng: random.Random = field(default_factory=random.Random)
    clock: Callable[[], float] = time.time
    last: float = -1e18

    def allow(self) -> bool:
        now = self.clock()
        if now - self.last < self.cooldown:
            return False
        if self.rng.random() >= self.chance:
            return False
        self.last = now
        return True


# -- the skill ----------------------------------------------------------------------------------
class EasterEggs(Skill):
    name = "easter_eggs"

    ACHIEVEMENT_EVENTS = ("achievement", "focus.ended", "habit.streak", "job.finished", "jobs.finished",
                          "squad.finished", "git.commit")

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.gate = EggGate()
        self.focus_started = 0.0
        self._off: list = []
        self._done_jobs: set[int] = set()
        self._board = None

    def _configure(self) -> None:
        s = self.ctx.settings
        self.gate.chance = max(0.0, min(1.0, float(s.get("eggs", "chance"))))
        self.gate.cooldown = max(0, int(s.get("eggs", "cooldown_minutes"))) * 60

    async def start(self) -> None:
        self._configure()
        self.ctx.extras["easter_egg_match"] = match_phrase
        self.ctx.tools.listeners.append(self._on_tool)
        self._off.append(self.ctx.bus.on("notice", self._on_notice))
        for name in self.ACHIEVEMENT_EVENTS:
            self._off.append(self.ctx.bus.on(name, self._on_event))
        try:
            from ..core.jobs import get_jobs  # noqa: PLC0415

            self._board = get_jobs(self.ctx)
            self._done_jobs = {j.id for j in self._board.jobs.values() if j.status != "running"}
            self._board.listeners.append(self._on_jobs)
        except Exception:  # noqa: BLE001
            self._board = None

    async def stop(self) -> None:
        if self.ctx.extras.get("easter_egg_match") is match_phrase:
            self.ctx.extras.pop("easter_egg_match", None)
        if self._on_tool in self.ctx.tools.listeners:
            self.ctx.tools.listeners.remove(self._on_tool)
        if self._board is not None and self._on_jobs in self._board.listeners:
            self._board.listeners.remove(self._on_jobs)
        for off in self._off:
            off()

    # -- hooks --------------------------------------------------------------------------------
    def _spawn(self, kind: str) -> None:
        try:
            self.ctx.task(self.celebrate(kind))
        except RuntimeError:
            pass  # no running loop (only in odd test setups)

    def _on_tool(self, name: str, args: dict, result: str) -> None:
        minutes = None
        if name == "start_focus" and "Focus on" in (result or ""):
            self.focus_started = time.time()
            return
        if name == "end_focus" and self.focus_started:
            minutes = (time.time() - self.focus_started) / 60
            self.focus_started = 0.0
        kind = achievement_from_tool(name, args, result, minutes)
        if kind:
            self._spawn(kind)

    async def _on_notice(self, event) -> None:  # noqa: ANN001
        if event.get("kind") == "focus" and "over" in str(event.get("text", "")) and self.focus_started:
            minutes = (time.time() - self.focus_started) / 60
            self.focus_started = 0.0
            if minutes > 90:
                await self.celebrate("focus")

    async def _on_event(self, event) -> None:  # noqa: ANN001
        kind = {"focus.ended": "focus", "habit.streak": "habit", "job.finished": "job", "jobs.finished": "job",
                "squad.finished": "job", "git.commit": "commit"}.get(event.name, "big")
        if kind == "focus" and float(event.get("minutes", 91) or 0) <= 90:
            return
        if kind == "habit" and int(event.get("days", 7) or 0) not in STREAK_MILESTONES:
            return
        await self.celebrate(kind)

    def _on_jobs(self, board) -> None:  # noqa: ANN001
        for job in list(board.jobs.values()):
            if job.id in self._done_jobs or job.status == "running":
                continue
            self._done_jobs.add(job.id)
            if job.status == "done" and time.time() - job.started >= 60:
                self._spawn("job")

    async def celebrate(self, kind: str = "big") -> bool:
        """Maybe say a quote for an achievement. True when one was said."""
        if not self.ctx.settings.get("eggs", "enabled"):
            return False
        self._configure()
        if not self.gate.allow():
            return False
        line = format_quote(pick_quote(kind), LEADS.get(kind, LEADS["big"]))
        self.ctx.show("egg", line)
        await self.ctx.notice(line, priority="high", kind="eggs")
        return True

    @tool("easter_egg", "Say a random famous science quote (Feynman, Sagan, Curie, Kalam, Ramanujan and others).")
    async def easter_egg(self) -> str:
        return format_quote(random.choice(QUOTES))

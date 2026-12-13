"""Finding the right person from what you said.

"Riya" finds "Riya Sharma". If two people fit ("Riya Sharma" and "Riya
Kapoor"), Rose asks which one instead of guessing.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass

from .store import Contact, Store


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", "", text.lower()).strip()


@dataclass
class Match:
    contact: Contact
    score: float


def score(query: str, c: Contact) -> float:
    q = _norm(query)
    if not q:
        return 0.0
    names = [c.name, c.username, *c.aliases]
    best = 0.0
    for n in names:
        n = _norm(n)
        if not n:
            continue
        if n == q:
            return 1.0
        words = n.split()
        if q == words[0]:
            best = max(best, 0.92)  # first name
        elif q in words:
            best = max(best, 0.85)  # last name or middle name
        elif n.startswith(q) and len(q) >= 3:
            best = max(best, 0.8)
        else:
            best = max(best, difflib.SequenceMatcher(None, q, n).ratio() * 0.8,
                       max((difflib.SequenceMatcher(None, q, w).ratio() * 0.85 for w in words), default=0))
    return best


def find(store: Store, query: str, app: str | None = None, min_score: float = 0.7) -> list[Match]:
    """Best matches first. Ties at the top mean Rose should ask which one."""
    matches = [Match(c, score(query, c)) for c in store.contacts(app)]
    matches = [m for m in matches if m.score >= min_score]
    matches.sort(key=lambda m: (-m.score, not m.contact.important))
    return matches


def pick(matches: list[Match]) -> tuple[Contact | None, list[Contact]]:
    """Returns (the one, []) or (None, the people to choose between)."""
    if not matches:
        return None, []
    top = matches[0].score
    tied = [m.contact for m in matches if top - m.score < 0.05]
    if len(tied) == 1:
        return tied[0], []
    # The same contact showing up twice is not a real tie. Two different
    # handles that share a display name are different people (one may be a
    # stranger whose WhatsApp name got saved), so Rose asks.
    if len({(c.app, c.handle) for c in tied}) == 1:
        return tied[0], []
    return None, tied

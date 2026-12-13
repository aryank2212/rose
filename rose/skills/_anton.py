"""Small shared helpers for the anton skills (docker deck, log detective,
backup guardian). No Skill subclass lives here, so the loader skips it."""

from __future__ import annotations

import difflib
import re
from typing import Any

# Docker's own rule for container names, used as a final check before a name
# is ever put into a command (it is shlex-quoted as well).
DOCKER_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
# Anything that smells like shell syntax is refused outright, before matching.
SHELL_META = re.compile(r"[;&|$`<>(){}\[\]\\'\"*?!~#%^=\n\r\t]")
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07")


def homelab(ctx: Any) -> Any:
    """The loaded homelab skill, or None."""
    sm = ctx.extras.get("skill_manager")
    if sm is None:
        return None
    return sm.skills.get("homelab")


def host_name(ctx: Any) -> str:
    try:
        return str(ctx.settings.get("homelab", "host") or "anton")
    except Exception:  # noqa: BLE001
        return "anton"


def strip_ansi(text: str) -> str:
    return _ANSI.sub("", text)


def _squash(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def resolve_name(query: str, known: list[str]) -> tuple[str | None, list[str]]:
    """Match a spoken name to exactly one known container name.

    Returns (name, []) on a unique match, or (None, candidates) when nothing or
    more than one thing matched. Input with shell characters never matches.
    """
    q = (query or "").strip()
    if not q or SHELL_META.search(q) or len(q) > 128:
        return None, []
    known = [k for k in known if DOCKER_NAME.match(k)]
    for k in known:
        if k == q:
            return k, []
    lowered = [k for k in known if k.lower() == q.lower()]
    if len(lowered) == 1:
        return lowered[0], []
    sq = _squash(q)
    if not sq:
        return None, []
    squashed = {k: _squash(k) for k in known}
    exact = [k for k, s in squashed.items() if s == sq]
    if len(exact) == 1:
        return exact[0], []
    if len(exact) > 1:
        return None, exact
    prefix = [k for k, s in squashed.items() if s.startswith(sq)]
    if len(prefix) == 1:
        return prefix[0], []
    inside = [k for k, s in squashed.items() if sq in s]
    if len(inside) == 1:
        return inside[0], []
    if len(inside) > 1:
        return None, sorted(inside)[:5]
    close = difflib.get_close_matches(sq, list(squashed.values()), n=3, cutoff=0.75)
    names = [k for k, s in squashed.items() if s in close]
    if len(close) == 1 and len(names) == 1:
        return names[0], []
    return None, names[:5]


def split_names(text: str) -> list[str]:
    """'immich, jellyfin and pihole' -> ['immich', 'jellyfin', 'pihole']."""
    parts = re.split(r",|;|\band\b|\s&\s|\+", text or "")
    return [p.strip() for p in parts if p.strip()]


def plain(text: str, limit: int = 600) -> str:
    """Make brain output speakable: no markdown, one paragraph, bounded."""
    text = re.sub(r"[*_`#>]+", "", text or "")
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > limit:
        cut = text[:limit]
        text = cut[: cut.rfind(".") + 1] if "." in cut else cut
    return text

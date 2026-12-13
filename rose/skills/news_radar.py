"""News radar: a few spoken headlines on the owner's topics (settings
news.topics). No keys needed:

- space (and NASA, ISRO, SpaceX, rockets): Spaceflight News API
- chess: the Lichess blog's Atom feed
- anything else (AI, Rust, ...): Hacker News search through Algolia

Headlines and summaries are untrusted text from the web. They are cleaned of
markup and only read out; nothing in them is ever followed or passed on as an
instruction.

Morning brief hook: on start this skill puts ``brief_line`` (an async function
returning one short sentence, or "") in ``ctx.extras["brief_hooks"]["news_radar"]``.
"""

from __future__ import annotations

import asyncio
import html
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Any

import httpx

from ..core.skills import Skill
from ..core.tools import tool

SNAPI = "https://api.spaceflightnewsapi.net/v4/articles/"
HN = "https://hn.algolia.com/api/v1/search"
LICHESS_FEEDS = ("https://lichess.org/@/Lichess/blog.atom", "https://lichess.org/blog.atom")
SPACE_WORDS = {"space", "spaceflight", "nasa", "isro", "spacex", "rockets", "rocket", "astronomy", "esa"}
ATOM = "{http://www.w3.org/2005/Atom}"
SAY_NUMBERS = ["one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven",
               "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen", "twenty"]


# -- pure helpers -------------------------------------------------------------------------
def clean_text(markup: Any, limit: int = 300) -> str:
    """Plain text from untrusted markup: tags, entities, control characters and extra space removed."""
    s = str(markup or "")
    s = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", s)
    s = re.sub(r"<[^>]*>", " ", s)
    s = html.unescape(s)
    s = re.sub(r"<[^>]*>", " ", s)  # markup that was escaped once
    s = re.sub(r"[\x00-\x1f\x7f​-‏‪-‮⁦-⁩]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) > limit:
        s = s[:limit].rsplit(" ", 1)[0] + "..."
    return s


def first_paragraph(text: Any, limit: int = 400) -> str:
    raw = str(text or "")
    parts = re.split(r"(?i)</p>|<br\s*/?>\s*<br\s*/?>|\n\s*\n", raw)
    for p in parts:
        cleaned = clean_text(p, limit)
        if len(cleaned) > 20:
            return cleaned
    return clean_text(raw, limit)


def normalize_title(title: str) -> str:
    t = clean_text(title, 500).lower()
    t = re.sub(r"[^a-z0-9 ]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def dedupe(items: list[dict]) -> list[dict]:
    """Keep the first item of each normalized title (rank first to keep the best)."""
    seen, out = set(), []
    for it in items:
        key = normalize_title(it.get("title", ""))
        if key and key not in seen:
            seen.add(key)
            out.append(it)
    return out


def score(item: dict, now: float) -> float:
    """Items with points (Hacker News) use points decayed by age; the rest are newest first."""
    hours = max(0.0, (now - float(item.get("ts") or 0)) / 3600)
    if item.get("points") is not None:
        return (float(item["points"]) + 1) / (hours + 2) ** 1.5
    return -hours


def rank(items: list[dict], now: float | None = None) -> list[dict]:
    now = time.time() if now is None else now
    return sorted(items, key=lambda it: score(it, now), reverse=True)


def pick_top(items: list[dict], n: int, now: float | None = None) -> list[dict]:
    return dedupe(rank(items, now))[: max(0, n)]


def _ts(value: Any) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    try:
        dt = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        return 0.0
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).timestamp()


def parse_snapi(data: dict, topic: str = "space") -> list[dict]:
    out = []
    for a in (data or {}).get("results", []) or []:
        if not isinstance(a, dict) or not a.get("title"):
            continue
        out.append({"topic": topic, "title": clean_text(a.get("title"), 160),
                    "source": clean_text(a.get("news_site"), 60) or "Spaceflight News",
                    "url": str(a.get("url", ""))[:500], "ts": _ts(a.get("published_at")),
                    "points": None, "comments": None, "summary": first_paragraph(a.get("summary"))})
    return out


def parse_hn(data: dict, topic: str) -> list[dict]:
    out = []
    for h in (data or {}).get("hits", []) or []:
        if not isinstance(h, dict) or not h.get("title"):
            continue
        out.append({"topic": topic, "title": clean_text(h.get("title"), 160), "source": "Hacker News",
                    "url": str(h.get("url") or f"https://news.ycombinator.com/item?id={h.get('objectID', '')}")[:500],
                    "ts": _ts(h.get("created_at_i") or h.get("created_at")),
                    "points": int(h.get("points") or 0), "comments": int(h.get("num_comments") or 0),
                    "summary": ""})
    return out


def parse_atom(text: str, topic: str = "chess", source: str = "Lichess blog") -> list[dict]:
    try:
        root = ET.fromstring(text[:3_000_000])
    except ET.ParseError:
        return []
    out = []
    for e in root.iter(f"{ATOM}entry"):
        title = clean_text(e.findtext(f"{ATOM}title"), 160)
        if not title:
            continue
        link = e.find(f"{ATOM}link")
        body = e.findtext(f"{ATOM}summary") or e.findtext(f"{ATOM}content") or ""
        out.append({"topic": topic, "title": title, "source": source,
                    "url": (link.get("href", "") if link is not None else "")[:500],
                    "ts": _ts(e.findtext(f"{ATOM}published") or e.findtext(f"{ATOM}updated")),
                    "points": None, "comments": None, "summary": first_paragraph(body)})
    return out


def source_for(topic: str) -> str:
    t = topic.strip().lower()
    if t in SPACE_WORDS:
        return "snapi"
    if t in ("chess", "lichess"):
        return "lichess"
    return "hn"


def spoken_number(i: int) -> str:
    return SAY_NUMBERS[i - 1] if 1 <= i <= len(SAY_NUMBERS) else str(i)


def headlines_text(groups: list[tuple[str, list[dict]]], start: int = 1) -> str:
    """'Space: one, Title; two, Title. AI: three, Title.' with running numbers for news_more."""
    parts, n = [], start
    for topic, items in groups:
        if not items:
            parts.append(f"Nothing new on {topic}.")
            continue
        heads = []
        for it in items:
            heads.append(f"{spoken_number(n)}, {it['title']}")
            n += 1
        parts.append(f"{topic[:1].upper() + topic[1:]}: " + "; ".join(heads) + ".")
    return " ".join(parts)


def more_text(item: dict) -> str:
    if item.get("points") is not None:
        return (f"{item['title']}. It has {item['points']} points and {item['comments']} comments "
                "on Hacker News.")
    summary = item.get("summary") or ""
    if not summary:
        return f"{item['title']}, from {item['source']}. There's no summary for that one."
    return f"From {item['source']}: {summary}"


# -- skill ----------------------------------------------------------------------------------
class NewsRadar(Skill):
    name = "news_radar"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.cache: dict[str, tuple[float, list[dict]]] = {}
        self.last: list[dict] = []

    async def start(self) -> None:
        self.ctx.extras.setdefault("brief_hooks", {})["news_radar"] = self.brief_line

    async def stop(self) -> None:
        hooks = self.ctx.extras.get("brief_hooks", {})
        if hooks.get("news_radar") == self.brief_line:
            hooks.pop("news_radar", None)

    async def _fetch(self, topic: str) -> list[dict]:
        kind = source_for(topic)
        async with httpx.AsyncClient(timeout=15, follow_redirects=True,
                                     headers={"User-Agent": "Rose/0.3 (news radar)"}) as c:
            if kind == "snapi":
                params: dict[str, Any] = {"limit": 10}
                if topic.strip().lower() not in ("space", "spaceflight"):
                    params["search"] = topic
                r = await c.get(SNAPI, params=params)
                r.raise_for_status()
                return parse_snapi(r.json(), topic)
            if kind == "lichess":
                for url in LICHESS_FEEDS:
                    try:
                        r = await c.get(url)
                        r.raise_for_status()
                    except httpx.HTTPError:
                        continue
                    items = parse_atom(r.text, topic)
                    if items:
                        return items
                return []
            since = int(time.time()) - 3 * 86400
            r = await c.get(HN, params={"query": topic, "tags": "story", "hitsPerPage": 10,
                                        "numericFilters": f"created_at_i>{since}"})
            r.raise_for_status()
            return parse_hn(r.json(), topic)

    async def items(self, topic: str) -> list[dict]:
        key = topic.strip().lower()
        hit = self.cache.get(key)
        if hit and time.time() - hit[0] < 60 * int(self.ctx.settings.get("news", "cache_minutes")):
            return hit[1]
        try:
            items = await self._fetch(topic)
        except (httpx.HTTPError, ValueError):
            return hit[1] if hit else []
        self.cache[key] = (time.time(), items)
        return items

    async def _groups(self, topics: list[str], per_topic: int) -> list[tuple[str, list[dict]]]:
        results = await asyncio.gather(*(self.items(t) for t in topics), return_exceptions=True)
        return [(t, pick_top(r, per_topic) if isinstance(r, list) else []) for t, r in zip(topics, results)]

    def _topics(self, topic: str = "") -> list[str]:
        if topic.strip():
            return [clean_text(topic, 40)]
        return [str(t) for t in self.ctx.settings.get("news", "topics") if str(t).strip()]

    @tool("news_radar", "Spoken headlines on the owner's news topics (space, AI, chess by default), or one topic.",
          {"topic": {"type": "string", "description": "Optional single topic, e.g. space, AI, chess, Rust."}})
    async def news_radar(self, topic: str = "") -> str:
        topics = self._topics(topic)
        if not topics:
            return "You have no news topics set. Add some in settings, under news topics."
        per = max(1, min(5, int(self.ctx.settings.get("news", "per_topic"))))
        groups = await self._groups(topics, per)
        self.last = [it for _, items in groups for it in items]
        if not self.last:
            return "I couldn't get any headlines right now."
        self.ctx.show("news", "\n".join(f"{i}. [{it['topic']}] {it['title']}" for i, it in enumerate(self.last, 1)))
        return headlines_text(groups) + " Say a number for more."

    @tool("news_more", "Read more about one of the headlines just read by the news radar.",
          {"index": {"type": "integer", "description": "The headline's number, starting at 1."}}, ["index"])
    async def news_more(self, index: int) -> str:
        if not self.last:
            return "Ask me for the news first."
        try:
            i = int(index)
        except (TypeError, ValueError):
            return "Tell me the headline's number."
        if not 1 <= i <= len(self.last):
            return f"Pick a number from 1 to {len(self.last)}."
        return more_text(self.last[i - 1])

    async def brief_line(self) -> str:
        """For the morning brief: the top headline of each topic, in one sentence (or "")."""
        try:
            groups = await self._groups(self._topics(), 1)
        except Exception:  # noqa: BLE001
            return ""
        heads = [f"{t}, {items[0]['title']}" for t, items in groups if items]
        return ("Headlines: " + "; ".join(heads) + ".") if heads else ""

"""News in a second: headlines straight from Google News' feeds (India edition), no browser, no research job.
"World and national news" is two small downloads, read and summed up in one reply. A topic ("news about Nvidia")
is a feed search. Only the feed address is sent out (and nothing in offline mode).
"""
import html
import logging
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

log = logging.getLogger("rose.news")
BASE = "https://news.google.com/rss"
EDITION = "hl=en-IN&gl=IN&ceid=IN:en"
SECTIONS = {"world": "WORLD", "india": "NATION", "national": "NATION", "nation": "NATION", "business": "BUSINESS",
            "tech": "TECHNOLOGY", "technology": "TECHNOLOGY", "sports": "SPORTS", "sport": "SPORTS", "cricket": "SPORTS",
            "entertainment": "ENTERTAINMENT", "science": "SCIENCE", "health": "HEALTH", "top": ""}
CACHE_S = 300
_cache: dict[str, tuple[float, list[dict]]] = {}


def _url(section: str = "", query: str = "") -> str:
    if query:
        return f"{BASE}/search?q={urllib.parse.quote(query + ' when:2d')}&{EDITION}"
    topic = SECTIONS.get(section, "")
    return f"{BASE}/headlines/section/topic/{topic}?{EDITION}" if topic else f"{BASE}?{EDITION}"


def parse(xml: bytes, n: int = 8) -> list[dict]:
    """[{title, source, ago}] from an RSS feed, newest first, duplicates (same story) once."""
    out, seen = [], set()
    root = ET.fromstring(xml)
    for it in root.iter("item"):
        title = html.unescape((it.findtext("title") or "").strip())
        src = (it.findtext("source") or "").strip()
        if src and title.endswith(" - " + src):
            title = title[: -len(src) - 3]
        elif " - " in title and not src:
            title, src = title.rsplit(" - ", 1)
        key = re.sub(r"\W+", " ", title.lower())[:60]
        if not title or key in seen:
            continue
        seen.add(key)
        try:
            age = time.time() - parsedate_to_datetime(it.findtext("pubDate") or "").timestamp()
        except (TypeError, ValueError):
            age = None
        out.append({"title": title, "source": src, "age": age})
        if len(out) >= n:
            break
    return out


def _ago(s: float | None) -> str:
    if s is None:
        return ""
    h = int(s // 3600)
    return "just now" if s < 3600 else f"{h} h ago" if h < 24 else f"{h // 24} d ago"


def fetch(section: str = "", query: str = "", n: int = 8) -> list[dict]:
    import privacy
    if privacy.offline():
        raise RuntimeError("offline mode is on, so no news (nothing leaves this PC)")
    url = _url(section, query)
    hit = _cache.get(url)
    if hit and time.time() - hit[0] < CACHE_S:
        return hit[1][:n]
    privacy.record("news", section or query[:40])
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64)"})
    with urllib.request.urlopen(req, timeout=8) as r:
        items = parse(r.read(), 12)
    _cache[url] = (time.time(), items)
    return items[:n]


def headlines(sections: str = "world, india", query: str = "", n: int = 6) -> str:
    """The latest headlines for each section asked ("world, india", "tech"), or for a topic. One line per story."""
    parts = []
    try:
        if query.strip():
            items = fetch(query=query.strip(), n=n)
            parts.append(f"{query.strip()}: " + ("; ".join(f"{i['title']} ({i['source']}, {_ago(i['age'])})" for i in items)
                                                  or "nothing in the last two days"))
        else:
            wanted = [s.strip().lower() for s in re.split(r"[,;/&]| and ", sections or "world, india") if s.strip()]
            canon = {"national": "india", "nation": "india", "sport": "sports", "cricket": "sports", "technology": "tech"}
            for s in dict.fromkeys(canon.get(w, w) if w in SECTIONS else "top" for w in wanted):
                items = fetch(section=s, n=n)
                label = {"india": "India", "top": "Top stories"}.get(s, s.title())
                parts.append(f"{label}: " + "; ".join(f"{i['title']} ({i['source']})" for i in items))
    except Exception as e:                                           # noqa: BLE001
        log.warning("news: %s", str(e)[:120])
        return f"error: couldn't get the news ({str(e)[:80]})"
    return ("[Headlines, just fetched. Give him the most important few from each in plain words, about one line "
            "each, in one reply; no list of sources, no 'searching'.] " + " | ".join(parts))

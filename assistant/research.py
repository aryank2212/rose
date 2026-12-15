"""Live research: current facts from the web in a few seconds, and topics it keeps an eye on for you.

`lookup` asks Gemini with Google Search switched on, so the answer is today's (prices, scores, releases, news), with
its sources, in a short spoken-friendly form. Each answer is kept in memory like any other research, so "what did you
find about the RTX price" works later. For a long, many-source report there is still deep_research (minutes).

`watch` makes a topic a standing question: every so often (never more than every 15 minutes, at most five topics) it
is asked again, and you are told when the answer changed in a way that matters: a different number, or a different
story. Quiet when nothing changed.
"""
import asyncio
import difflib
import json
import logging
import os
import re
import time
from dataclasses import dataclass, field

import analytics
from pathlib import Path

import config

log = logging.getLogger("rose.research")
STATE = Path(os.environ.get("ROSE_RESEARCH_STATE") or config.STATE_DIR / "research_watches.json")
CACHE_S = 900                       # the same question inside this is answered from the last answer
MAX_WATCHES = 5
MIN_EVERY_MIN = 15
DEFAULT_EVERY_MIN = 60
TIMEOUT_MS = 40_000
SYSTEM = ("You answer with current information found through Google Search. Today is {today}. Be concise: at most 120 "
          "words in plain spoken sentences, lead with the answer, give exact figures and dates, and say so if sources "
          "disagree or you could not find it. No markdown, no lists, no URLs in the text.")
NUM = re.compile(r"[$€£₹]?\d[\d,]*(?:\.\d+)?%?")


@dataclass
class Answer:
    text: str
    sources: list[tuple[str, str]] = field(default_factory=list)
    at: float = 0.0
    cached: bool = False

    def spoken(self) -> str:
        names = []
        for title, url in self.sources:
            n = (title or re.sub(r"^https?://(?:www\.)?|/.*$", "", url)).strip()
            if n and n.lower() not in (x.lower() for x in names):
                names.append(n)
        src = f" Sources: {', '.join(names[:3])}." if names else ""
        return self.text.strip() + src


_cache: dict[str, Answer] = {}


# ---- the model call (one place, replaceable in tests) -----------------------------------------------------
def _generate(client, models: list[str], question: str) -> Answer:
    from google.genai import types
    cfg = types.GenerateContentConfig(
        system_instruction=SYSTEM.format(today=time.strftime("%A %-d %B %Y")),
        tools=[types.Tool(google_search=types.GoogleSearch())],
        http_options=types.HttpOptions(timeout=TIMEOUT_MS))
    last = None
    for model in models:
        try:
            r = client.models.generate_content(model=model, contents=question, config=cfg)
        except Exception as e:                                   # noqa: BLE001  (busy, quota: the next one)
            last = e
            log.info("research: %s failed (%s)", model, str(e)[:80])
            continue
        text = (getattr(r, "text", "") or "").strip()
        if not text:
            last = RuntimeError("an empty answer")
            continue
        sources = []
        try:
            for ch in r.candidates[0].grounding_metadata.grounding_chunks or []:
                if ch.web and ch.web.uri:
                    sources.append((ch.web.title or "", ch.web.uri))
        except (AttributeError, IndexError, TypeError):
            pass
        return Answer(text, sources, time.time())
    raise RuntimeError(f"no model answered ({str(last)[:100]})")


def lookup(client, question: str, models: list[str] | None = None, max_age: int = CACHE_S) -> Answer:
    """Blocking; call from a thread. Raises RuntimeError with a sentence for him when it can't."""
    q = re.sub(r"\s+", " ", question or "").strip()
    if not q:
        raise RuntimeError("ask me what to look up")
    if client is None:
        raise RuntimeError("live research needs the Gemini key in .env")
    import privacy
    if privacy.offline():
        raise RuntimeError("offline mode is on, so I can't look things up (nothing leaves this PC)")
    key = q.lower()
    hit = _cache.get(key)
    if hit and time.time() - hit.at < max_age:
        return Answer(hit.text, hit.sources, hit.at, True)
    privacy.record("google-search", q[:60])
    with analytics.Timer() as t:
        try:
            ans = _generate(client, models or list(config.BRAIN_MODELS), q)
        except RuntimeError as e:
            analytics.record("research", "lookup", False, t.ms, str(e))
            raise
    analytics.record("research", "lookup", True, t.ms, q[:80])
    _cache[key] = ans
    if len(_cache) > 60:
        _cache.pop(next(iter(_cache)))
    try:
        import memory
        memory.save_job("lookup", q, ans.spoken())
    except Exception:                                            # noqa: BLE001
        log.debug("research: could not keep the answer", exc_info=True)
    return ans


def lookup_text(client, question: str) -> str:
    try:
        return lookup(client, question).spoken()
    except RuntimeError as e:
        return f"error: {e}"


# ---- noticing a change -------------------------------------------------------------------------------------
def numbers(text: str) -> set[str]:
    return {re.sub(r"[,$€£₹]", "", n).rstrip("%") + ("%" if n.endswith("%") else "") for n in NUM.findall(text or "")}


def changed(old: str, new: str) -> bool:
    """A different number, or (with no numbers to go by) clearly different wording."""
    if not old:
        return False                                              # the first answer is the baseline
    a, b = numbers(old), numbers(new)
    if a or b:
        return a != b
    return difflib.SequenceMatcher(None, old.lower(), new.lower()).ratio() < 0.75


# ---- standing topics ---------------------------------------------------------------------------------------
def _load() -> list[dict]:
    try:
        d = json.loads(STATE.read_text())
        return d if isinstance(d, list) else []
    except (OSError, ValueError):
        return []


def _save(items: list[dict]):
    try:
        STATE.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATE.with_suffix(".tmp")
        tmp.write_text(json.dumps(items, indent=1))
        tmp.replace(STATE)
    except OSError as e:
        log.warning("could not save watches: %s", e)


def watch(topic: str, every_min: float = DEFAULT_EVERY_MIN) -> str:
    topic = re.sub(r"\s+", " ", topic or "").strip()[:120]
    if not topic:
        return "error: what should I keep an eye on?"
    every = max(MIN_EVERY_MIN, min(float(every_min or DEFAULT_EVERY_MIN), 24 * 60))
    items = _load()
    for it in items:
        if it["topic"].lower() == topic.lower():
            it["every_min"] = every
            _save(items)
            return f"Already watching {topic}; now every {_every(every)}."
    if len(items) >= MAX_WATCHES:
        return f"error: I'm already watching {MAX_WATCHES} things; stop one first ({', '.join(i['topic'] for i in items)})"
    items.append({"topic": topic, "every_min": every, "last_ts": 0.0, "last_text": "", "changed_ts": 0.0})
    _save(items)
    return f"I'll keep an eye on {topic} and tell you when it changes. I check every {_every(every)}."


def unwatch(topic: str) -> str:
    items = _load()
    want = (topic or "").strip().lower()
    keep = [i for i in items if want not in i["topic"].lower()]
    if len(keep) == len(items):
        return f"I'm not watching anything called {topic}."
    _save(keep)
    return f"Stopped watching {topic}."


def _every(minutes: float) -> str:
    return f"{round(minutes / 60, 1):g} hours" if minutes >= 120 else f"{round(minutes)} minutes"


def watches_text() -> str:
    items = _load()
    if not items:
        return "I'm not watching anything. Say \"keep an eye on…\" to start."
    return "Watching: " + "; ".join(
        f"{i['topic']} (every {_every(i['every_min'])}, {'changed ' + _ago(i['changed_ts']) if i['changed_ts'] else 'no change yet'})"
        for i in items) + "."


def _ago(ts: float) -> str:
    s = max(0, time.time() - ts)
    return "just now" if s < 90 else f"{int(s // 60)} min ago" if s < 5400 else f"{int(s // 3600)} h ago" if s < 172800 else f"{int(s // 86400)} days ago"


def snapshot() -> list[dict]:
    return [{"topic": i["topic"], "every_min": i["every_min"], "checked": i["last_ts"], "changed": i["changed_ts"],
             "latest": i["last_text"][:240]} for i in _load()]


def due_watches(items: list[dict], now: float | None = None) -> list[dict]:
    now = now if now is not None else time.time()
    return [i for i in items if now - i["last_ts"] >= i["every_min"] * 60]


async def run(a):
    """Re-asks each watched topic when it is due and says so when the answer changed."""
    await asyncio.sleep(90)
    while True:
        try:
            import privacy
            if a.client and not privacy.offline():
                for it in due_watches(_load()):
                    try:
                        ans = await asyncio.to_thread(lookup, a.client, it["topic"], None, 0)
                    except RuntimeError as e:
                        log.info("watch %r: %s", it["topic"], e)
                        items = _load()
                        for x in items:
                            if x["topic"] == it["topic"]:
                                x["last_ts"] = time.time()          # try again after its interval, not at once
                        _save(items)
                        continue
                    items = _load()
                    for x in items:
                        if x["topic"] != it["topic"]:
                            continue
                        was = x["last_text"]
                        x["last_ts"], x["last_text"] = time.time(), ans.text
                        if changed(was, ans.text):
                            x["changed_ts"] = time.time()
                            analytics.record("research", "watch", True, 0, it["topic"])
                            await a.notify(f"[Research watch] \"{it['topic']}\" has changed. Now: {ans.text[:400]} "
                                           f"(before: {was[:200]}). Tell him what changed in one or two short sentences.")
                    _save(items)
        except Exception as e:                                   # noqa: BLE001
            log.warning("research watches: %s", str(e)[:120])
        await asyncio.sleep(60)

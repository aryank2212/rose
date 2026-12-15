"""His own words: names ROSE should spell right, and fixes for what she keeps mishearing.

  add a name     "learn the word Jellyfin" -> vocabulary.txt, which primes the recogniser (prompt.py), from the next start
  add a fix      "when you hear 'Clowe' I mean 'Rose'" -> applied to what she heard, at once, in every turn
Fixes are whole words, any case, and only ever change his own transcript text; they never run as commands."""
import json
import logging
import re
import threading

import config
import prompt

log = logging.getLogger("rose.words")
PATH = config.STATE_DIR / "words.json"
_lock = threading.Lock()
_cache: dict = {"mtime": None, "fixes": {}, "pat": None}


def _fixes() -> dict[str, str]:
    try:
        mtime = PATH.stat().st_mtime
    except OSError:
        _cache.update(mtime=None, fixes={}, pat=None)
        return {}
    if _cache["mtime"] != mtime:
        try:
            data = json.loads(PATH.read_text())
            fixes = {str(k): str(v) for k, v in (data.get("fixes") or {}).items() if k and v}
        except (OSError, ValueError, AttributeError):
            fixes = {}
        pat = re.compile(r"(?<![\w'])(" + "|".join(re.escape(k) for k in sorted(fixes, key=len, reverse=True)) + r")(?![\w'])",
                         re.I) if fixes else None
        _cache.update(mtime=mtime, fixes=fixes, pat=pat)
    return _cache["fixes"]


def apply(text: str) -> str:
    """What she heard, with his fixes made."""
    if not text:
        return text
    fixes = _fixes()
    pat = _cache["pat"]
    if not fixes or pat is None:
        return text
    lower = {k.lower(): v for k, v in fixes.items()}
    return pat.sub(lambda m: lower.get(m.group(1).lower(), m.group(0)), text)


def _save(fixes: dict[str, str]):
    PATH.parent.mkdir(parents=True, exist_ok=True)
    PATH.write_text(json.dumps({"fixes": fixes}, indent=1, ensure_ascii=False))


def add_fix(wrong: str, right: str) -> str:
    wrong, right = " ".join(wrong.split())[:60], " ".join(right.split())[:60]
    if not wrong or not right or wrong.lower() == right.lower():
        return "error: say what she heard and what you meant"
    if len(wrong) < 3:
        return "error: that is too short to fix safely"
    with _lock:
        fixes = dict(_fixes())
        fixes[wrong] = right
        _save(fixes)
    return f"From now on, when I hear \"{wrong}\" I'll take it as \"{right}\"."


def add_name(word: str) -> str:
    word = " ".join(word.split())[:40]
    if not word:
        return "error: which word?"
    names = prompt.personal_vocabulary()
    if word.lower() in (n.lower() for n in names):
        return f"I already know \"{word}\"."
    with _lock:
        prompt.VOCAB_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(prompt.VOCAB_FILE, "a", encoding="utf-8") as f:
            f.write(("\n" if prompt.VOCAB_FILE.exists() and prompt.VOCAB_FILE.stat().st_size else "") + word + "\n")
    return f"Learned \"{word}\": I'll listen for it from the next start, and fixes you give me apply at once."


def remove(word: str) -> str:
    word = " ".join(word.split())
    with _lock:
        fixes = dict(_fixes())
        hit = [k for k in fixes if k.lower() == word.lower() or fixes[k].lower() == word.lower()]
        for k in hit:
            del fixes[k]
        if hit:
            _save(fixes)
    return f"Removed {len(hit)} fix(es) for \"{word}\"." if hit else "I have no fix for that."


def listing() -> str:
    fixes = _fixes()
    names = prompt.personal_vocabulary()
    out = []
    if names:
        out.append("Words I listen for: " + ", ".join(names))
    if fixes:
        out.append("Fixes: " + "; ".join(f'"{k}" -> "{v}"' for k, v in fixes.items()))
    return "\n".join(out) or "I have no special words or fixes yet."

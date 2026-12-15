"""How he texts: his own recent messages, by person, so ROSE can write the way he does.

The reply layer (autoreply.py, when it writes as him) shows the model what he last wrote to that person, or what he
wrote lately in general; the assistant layer (prompt.py, when it talks like him) shows a few of his recent lines.

It keeps learning: his exported chats are read once (Instagram and Snapchat, `import_exports`), and every message
he sends that ROSE sees afterwards is added (an open WhatsApp chat before ROSE replies there, Instagram echoes).
Newest first everywhere, so it follows how he writes now, not years ago.

Only harmless lines are kept: nothing with links, numbers, e-mail addresses, or anything romantic or sexual (the
replies never flirt), and nothing longer than a short message. Kept in ~/.local/share/rose/mystyle.json, on this
PC only.
"""
import glob
import json
import logging
import os
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import config

log = logging.getLogger("rose.mystyle")
PATH = Path(os.environ.get("ROSE_MYSTYLE") or config.DATA_DIR / "mystyle.json")
PER_PERSON = 80
PEOPLE = 400
_lock = threading.Lock()

_SKIP = re.compile(
    r"https?://|www\.|\S+@\S+\.\w|\d{5,}|"                                        # links, numbers, e-mail
    r"\b(sex|sexy|nude|nudes|naked|boobs?|dick|horny|kiss(es|ing)?|bed ?pe|pics? bhej|photo bhej|send (a )?pics?|"
    r"i love (you|u)|love (you|u)|luv (you|u)|ily|miss (you|u)|jaan|jaanu|baby|babe|babu|darling|sweetheart|"
    r"lust|date pe|marry|shaadi|gf|bf|girlfriend|boyfriend|crush|hot\b|cute lag|propose|"
    r"sperm|cum|lund|loda|lauda|chut|choot|gaand|gand|chod|chud|pussy|"                  # sexual
    r"nigga|niggas|nigger|chamar\w*|faggot|fag|retard\w*|randi|chakka|hijra|kutiya)\b", re.I)  # slurs
# Swearing he uses with close friends: fine in examples for that friend, never in the general voice.
_SWEAR = re.compile(r"\b(bc|mc|bsdk|bhosd\w*|chutiya\w*|madarchod|behenchod|bhenchod|mf|fuck\w*|fck\w*|f\*ck|"
                    r"shit|bitch\w*|asshole|wtf|stfu|harami|kamina|kamine)\b", re.I)
_NOISE = re.compile(r"^(liked a message|reacted .* to your message|sent an attachment|.* sent an attachment\.?|"
                    r"you sent an attachment\.?|.*shared a (reel|post|story)\.?|this message was deleted|"
                    r"you unsent a message|missed (voice|video) call|<media omitted>|(you )?started a (video|voice) (chat|call)|"
                    r"(video|voice) (chat|call) ended)$", re.I)


def keep(text: str) -> bool:
    """Is this a line worth learning from (short, plain, nothing private or romantic)?"""
    t = (text or "").strip()
    return 1 < len(t) <= 220 and not _SKIP.search(t) and not _NOISE.match(t)


def key(name: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", (name or "").lower())).strip()


def _load() -> dict:
    try:
        d = json.loads(PATH.read_text())
        if isinstance(d, dict) and isinstance(d.get("people"), dict):
            return d
    except (OSError, ValueError):
        pass
    return {"people": {}, "names": {}}


def _save(d: dict):
    PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False))
    os.chmod(tmp, 0o600)
    tmp.replace(PATH)


def mark_ours(text: str):
    """ROSE sent this in his chat: when the chat is read later, it is not one of his own lines."""
    t = re.sub(r"\s+", " ", text or "").strip()
    if not t:
        return
    with _lock:
        d = _load()
        ours = d.setdefault("ours", [])
        if t not in ours:
            ours.append(t)
            del ours[:-300]
            _save(d)


def _add(d: dict, person: str, text: str, ts: float, name: str = "") -> bool:
    k = key(person)
    text = re.sub(r"\s+", " ", text or "").strip()
    if not k or not keep(text) or text in d.get("ours", ()):
        return False
    rows = d["people"].setdefault(k, [])
    if any(r[1] == text for r in rows):
        return False
    rows.append([ts, text])
    rows.sort(key=lambda r: r[0])
    del rows[:-PER_PERSON]
    if name and key(name) != k:
        d["names"][k] = name
    return True


def _trim(d: dict):
    if len(d["people"]) > PEOPLE:
        newest = sorted(d["people"], key=lambda k: d["people"][k][-1][0] if d["people"][k] else 0)
        for k in newest[:-PEOPLE]:
            d["people"].pop(k, None)
            d["names"].pop(k, None)


def add(person: str, texts: list[str], ts: float | None = None, new: list | None = None) -> int:
    """He sent these to `person` just now (or at `ts`). Returns how many were new (and puts them in `new`)."""
    now = ts or time.time()
    with _lock:
        d = _load()
        n = 0
        for i, t in enumerate(texts):
            if _add(d, person, t, now + i * 1e-3):
                n += 1
                if new is not None:
                    new.append(t)
        if n:
            _trim(d)
            _save(d)
    return n


def _find(d: dict, person: str) -> str | None:
    k = key(person)
    if not k:
        return None
    if k in d["people"]:
        return k
    for kk, name in d["names"].items():                     # "Anish Juyal" for the Snapchat user anish_j
        if key(name) == k:
            return kk
    first = k.split()[0]
    hits = [kk for kk in d["people"] if kk.split() and kk.split()[0] == first]
    hits += [kk for kk, name in d["names"].items() if key(name).split()[:1] == [first]]
    return hits[0] if len(set(hits)) == 1 else None


def examples(person: str = "", n: int = 12) -> tuple[list[str], bool]:
    """His newest lines to `person` (True), or, when there are too few, his newest lines to anyone (False)."""
    with _lock:
        d = _load()
    k = _find(d, person) if person else None
    own = [t for _, t in reversed(d["people"].get(k, []))][:n] if k else []
    if len(own) >= 4:
        return own, True
    pool = sorted(((ts, t) for rows in d["people"].values() for ts, t in rows[-15:] if not _SWEAR.search(t)), reverse=True)
    seen, out = set(own), list(own)
    for _, t in pool:
        if t not in seen:
            seen.add(t)
            out.append(t)
        if len(out) >= n:
            break
    return out, False


def prompt_block(n: int = 14) -> str:
    """For the assistant layer: a few of his own recent lines, so ROSE sounds like him."""
    lines, _ = examples("", n)
    if not lines:
        return ""
    return ("HOW HE TEXTS (his own recent messages to friends, newest first; match this voice, never quote them):\n"
            + "\n".join(f"- {t}" for t in lines))


def count() -> tuple[int, int]:
    with _lock:
        d = _load()
    return len(d["people"]), sum(len(v) for v in d["people"].values())


# ---- his exports --------------------------------------------------------------------------------------------
def _fix(s: str) -> str:
    """Instagram exports write UTF-8 as Latin-1 escapes."""
    try:
        return s.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return s


def import_instagram(folder: str, me: str) -> int:
    """messages/inbox/*/message_*.json of an Instagram export; `me` is his name as the export writes it."""
    n = 0
    with _lock:
        d = _load()
        for f in glob.glob(os.path.join(folder, "**/messages/inbox/*/message_*.json"), recursive=True):
            try:
                data = json.load(open(f, encoding="utf-8"))
            except (OSError, ValueError):
                continue
            others = [_fix(p.get("name", "")) for p in data.get("participants", []) if _fix(p.get("name", "")) != me]
            if len(others) != 1:                        # a group: not how he talks to one person
                continue
            for m in data.get("messages", []):
                if _fix(m.get("sender_name", "")) == me and isinstance(m.get("content"), str):
                    n += _add(d, others[0], _fix(m["content"]), m.get("timestamp_ms", 0) / 1000)
        _trim(d)
        _save(d)
    return n


def import_snapchat(chat_json: str, me: str, friends_json: str = "") -> int:
    """json/chat_history.json of a Snapchat export; `me` is his username. Display names come from friends.json."""
    names = {}
    try:
        fr = json.load(open(friends_json, encoding="utf-8")) if friends_json else {}
        for lst in fr.values():
            for x in lst if isinstance(lst, list) else []:
                if isinstance(x, dict) and x.get("Username") and x.get("Display Name"):
                    names[x["Username"]] = x["Display Name"]
    except (OSError, ValueError):
        pass
    data = json.load(open(chat_json, encoding="utf-8"))
    n = 0
    with _lock:
        d = _load()
        for user, msgs in data.items():
            if not isinstance(msgs, list) or any(m.get("Conversation Title") for m in msgs[:5]):
                continue                                # groups have a title
            for m in msgs:
                if not (m.get("IsSender") or m.get("From") == me) or not isinstance(m.get("Content"), str):
                    continue
                try:
                    ts = datetime.strptime(m["Created"], "%Y-%m-%d %H:%M:%S %Z").replace(tzinfo=timezone.utc).timestamp()
                except (KeyError, ValueError):
                    ts = 0
                n += _add(d, user, m["Content"], ts, names.get(user, ""))
        _trim(d)
        _save(d)
    return n


def import_exports(instagram: list[str], ig_name: str, snapchat_dir: str = "", snap_user: str = "") -> str:
    got = sum(import_instagram(f, ig_name) for f in instagram)
    if snapchat_dir:
        j = os.path.join(snapchat_dir, "chat_history.json")
        if os.path.exists(j):
            got += import_snapchat(j, snap_user, os.path.join(snapchat_dir, "friends.json"))
    people, lines = count()
    return f"learned {got} new lines; {lines} lines from {people} people in all"


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="Teach ROSE how he texts, from his exported chats.")
    ap.add_argument("--instagram", action="append", default=[], help="an unzipped Instagram export folder")
    ap.add_argument("--ig-name", default="", help="his name as the Instagram export writes it")
    ap.add_argument("--snapchat", default="", help="the json/ folder of an unzipped Snapchat export")
    ap.add_argument("--snap-user", default="", help="his Snapchat username")
    a = ap.parse_args()
    print(import_exports(a.instagram, a.ig_name, a.snapchat, a.snap_user))

"""How ROSE talks to you, and when it may: the settings you can change by voice or on the Preferences page.

Style (brief, normal, detailed) and the way it addresses you go into the model's instructions and into the instant
replies the code gives itself. Acknowledgements can be spoken, only shown, or silent. Quiet hours, VIP people,
muted apps and urgent words decide what the notification engine reads out (notifications.py). Everything is kept in
~/.local/state/rose/interaction.json; a missing or damaged file means the defaults, which behave as ROSE always has.
"""
import json
import logging
import os
import re
import threading
import time

from pathlib import Path

import config

log = logging.getLogger("rose.interaction")
PATH = Path(os.environ.get("ROSE_INTERACTION") or config.STATE_DIR / "interaction.json")
STYLES = ("brief", "normal", "detailed")
ACKS = ("spoken", "shown", "silent")
URGENT_WORDS = ["urgent", "asap", "emergency", "immediately", "right now", "call me", "important", "deadline",
                "please respond", "need you", "hospital", "accident"]
DEFAULTS = {
    "style": "normal",          # how much it says
    "address": "sir",           # what it calls you; "" = nothing
    "acks": "spoken",           # "Done, sir." after quick actions: spoken | shown (caption only) | silent
    "proactive": True,          # offers and nudges on its own (predicted routines, unanswered messages)
    "autorun": False,           # run a predicted routine by itself instead of offering it
    "quiet_start": "",          # "22:30": nothing is read out from then...
    "quiet_end": "",            # "07:00": ...until then
    "vip": [],                  # people whose messages are always read out at once
    "muted": [],                # apps, platforms or people never read out (still on Rose Notch)
    "urgent_words": URGENT_WORDS,
    "digest_at": "19:00",       # when the day's muted messages are summarised ("" = never)
    "offline": False,           # nothing leaves the PC: Qwen answers, cloud services are refused (privacy.py)
    "voice_unmute": True,       # while muted, still listen (locally) for "wake up" (unmute.py)
    "turn_patience": "normal",  # how long she waits through your pauses before answering: quick | normal | patient
    "speaker_aware": True,      # what the speakers play is taken out of what the mic hears (speaker_aware.py)
    "observe_muted": True,      # while muted, still hear, learn and answer silently (no sound, no tasks): "observation mode"
    "morning": True,            # the morning briefing runs by itself (morning.py)
    "morning_at": "",           # its time ("" = the usual morning plan time, else 08:30)
    "city": "",                 # for the weather
    "language": "auto",         # auto | hindi | english: what ROSE answers in
    "focus_apps": [],           # during focus, only these apps are silenced ([] = all, as before)
    "persona": "butler",        # butler (polite, "sir") | friend (talks the way he does: Hinglish, short, dry humour)
    "reply_as": "rose",        # auto-replies: rose (says it's his assistant) | me (written as him, autoreply.py)
    "reply_hold": 60,           # seconds a reply written as him waits (he can cancel or send now); 0 = sent at once
    "reply_mode": "smart",      # auto-replies: smart (asks first after a restart, a burst or a long time away) | ask
                                # (always asks who to reply to) | auto (replies by itself, as before; autoreply.py)
    "reply_ask_after": 30,      # smart mode: minutes away from the PC after which ROSE asks before replying
    "winddown_at": "",          # "00:30": the night wind-down (care.py); "" = off
    "checkin_at": "",           # "21:30": the daily mood check-in (care.py); "" = off
    "commute": False,           # commute mode: only what matters is spoken, messages as short summaries
    "focus_playlist": "",       # what Spotify plays when a focus session starts ("" = nothing)
    "narrate": True,            # say what a long job is doing while it runs (off: just the result)
}
LISTS = ("vip", "muted", "urgent_words", "focus_apps")
REPLY_MODES = ("smart", "ask", "auto")
# What he says for each reply mode ("ask me first", "just reply", "automatic"...).
REPLY_MODE_WORDS = {"smart": "smart", "default": "smart", "normal": "smart", "ask": "ask", "ask me": "ask",
                    "ask first": "ask", "ask me first": "ask", "always ask": "ask", "manual": "ask", "confirm": "ask",
                    "auto": "auto", "automatic": "auto", "automatically": "auto", "just reply": "auto",
                    "don't ask": "auto", "dont ask": "auto", "never ask": "auto", "on its own": "auto"}
_lock = threading.Lock()
_cache: dict | None = None
_cache_mtime = 0.0


def _read() -> dict:
    global _cache, _cache_mtime
    try:
        m = PATH.stat().st_mtime
    except OSError:
        m = 0.0
    with _lock:
        if _cache is not None and m == _cache_mtime:
            return _cache
        data = dict(DEFAULTS)
        try:
            raw = json.loads(PATH.read_text())
            if isinstance(raw, dict):
                for k, v in raw.items():
                    if k in DEFAULTS and type(v) is type(DEFAULTS[k]):
                        data[k] = v
        except (OSError, ValueError):
            pass
        data["style"] = data["style"] if data["style"] in STYLES else "normal"
        data["acks"] = data["acks"] if data["acks"] in ACKS else "spoken"
        data["persona"] = data["persona"] if data["persona"] in ("butler", "friend") else "butler"
        data["reply_as"] = data["reply_as"] if data["reply_as"] in ("rose", "me") else "rose"
        data["reply_mode"] = data["reply_mode"] if data["reply_mode"] in REPLY_MODES else "smart"
        _cache, _cache_mtime = data, m
        return data


def _write(data: dict):
    global _cache, _cache_mtime
    PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1))
    tmp.replace(PATH)
    with _lock:
        _cache = None


def get() -> dict:
    return dict(_read())


def reset_cache():
    global _cache
    with _lock:
        _cache = None


# ---- values ----------------------------------------------------------------------------------------------
def parse_clock(text: str) -> str | None:
    """'22:30', '10pm', '7 am', '0700' -> 'HH:MM'. '' or 'off' -> ''. Anything else -> None."""
    t = (text or "").strip().lower()
    if t in ("", "off", "none", "never", "clear"):
        return ""
    m = re.fullmatch(r"(\d{1,2})(?::?(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?", t)
    if not m:
        return None
    h, mi, ap = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "")[:1]
    if ap == "p" and h < 12:
        h += 12
    elif ap == "a" and h == 12:
        h = 0
    if h > 23 or mi > 59 or (ap and not 1 <= int(m.group(1)) <= 12):
        return None
    return f"{h:02d}:{mi:02d}"


def _bool(v) -> bool | None:
    if isinstance(v, bool):
        return v
    t = str(v).strip().lower()
    if t in ("on", "yes", "true", "1", "enable", "enabled"):
        return True
    if t in ("off", "no", "false", "0", "disable", "disabled"):
        return False
    return None


def set_value(key: str, value) -> str:
    """Changes one setting. Returns what to tell him; a refusal starts with 'error'."""
    key = (key or "").strip().lower().replace(" ", "_")
    aliases = {"verbosity": "style", "tone": "style", "name": "address", "call_me": "address",
               "acknowledgements": "acks", "confirmations": "acks", "quiet_hours_start": "quiet_start",
               "quiet_hours_end": "quiet_end", "proactivity": "proactive", "auto_run": "autorun"}
    key = aliases.get(key, key)
    data = dict(_read())
    if key == "style":
        v = str(value).strip().lower()
        v = {"short": "brief", "terse": "brief", "concise": "brief", "long": "detailed", "full": "detailed",
             "verbose": "detailed", "default": "normal", "medium": "normal"}.get(v, v)
        if v not in STYLES:
            return f"error: style is one of {', '.join(STYLES)}"
        data["style"] = v
        msg = {"brief": "I'll keep my answers short.", "normal": "Back to my usual answers.",
               "detailed": "I'll explain more fully."}[v]
    elif key == "address":
        v = str(value).strip()
        if v.lower() in ("none", "nothing", "no name", "off"):
            v = ""
        if len(v) > 24 or not re.fullmatch(r"[\w][\w .'-]*", v or "x"):
            return "error: that isn't a name I can use"
        data["address"] = v
        msg = f"I'll call you {v}." if v else "I'll stop addressing you by name."
    elif key == "acks":
        v = str(value).strip().lower()
        v = {"spoken": "spoken", "say": "spoken", "voice": "spoken", "shown": "shown", "show": "shown",
             "caption": "shown", "chime": "shown", "silent": "silent", "none": "silent", "quiet": "silent"}.get(v, v)
        if v not in ACKS:
            return f"error: acknowledgements are one of {', '.join(ACKS)}"
        data["acks"] = v
        msg = {"spoken": "I'll say when quick actions are done.", "shown": "Quick actions will only be shown on screen.",
               "silent": "Quick actions will be silent."}[v]
    elif key in ("proactive", "autorun"):
        v = _bool(value)
        if v is None:
            return f"error: {key} is on or off"
        data[key] = v
        msg = {("proactive", True): "I'll offer things on my own.", ("proactive", False): "I'll only speak when spoken to.",
               ("autorun", True): "Routines I predict will start by themselves.",
               ("autorun", False): "I'll offer predicted routines instead of starting them."}[(key, v)]
    elif key in ("quiet_start", "quiet_end"):
        v = parse_clock(str(value))
        if v is None:
            return "error: tell me a time like 22:30 or 7am"
        data[key] = v
        msg = f"Quiet hours {'start' if key == 'quiet_start' else 'end'} at {v}." if v else "That quiet hour is cleared."
    elif key in ("offline", "voice_unmute", "morning", "observe_muted", "speaker_aware"):
        v = _bool(value)
        if v is None:
            return f"error: {key} is on or off"
        data[key] = v
        msg = {("offline", True): "Offline mode is on: nothing leaves this PC, and Qwen answers.",
               ("offline", False): "Offline mode is off: cloud services are back.",
               ("voice_unmute", True): "While I'm muted I'll still listen, on this PC only, for \"wake up\".",
               ("voice_unmute", False): "While I'm muted I'll ignore everything; unmute with the button.",
               ("speaker_aware", True): "I'll take what the speakers play out of what I hear, so videos and music aren't taken for you.",
               ("speaker_aware", False): "I'll hear the speakers' sound as it is (videos and music may reach me).",
               ("observe_muted", True): "While I'm muted I'll still hear and learn from everything, silently, and do no tasks. Say \"wake up\" to bring me back.",
               ("observe_muted", False): "While I'm muted I'll hear nothing; only \"wake up\" is listened for, on this PC.",
               ("morning", True): "I'll give you your morning briefing by myself.",
               ("morning", False): "No more morning briefing unless you ask."}[(key, v)]
    elif key in ("turn_patience", "patience", "pause", "pauses"):
        v = str(value).strip().lower()
        v = {"fast": "quick", "quicker": "quick", "short": "quick", "default": "normal", "medium": "normal", "slow": "patient",
             "slower": "patient", "long": "patient", "longer": "patient", "more": "patient"}.get(v, v)
        if v not in ("quick", "normal", "patient"):
            return "error: patience is quick, normal or patient"
        data["turn_patience"] = v
        msg = {"quick": "I'll answer quickly after you stop talking.", "normal": "I'll wait a normal beat after you stop talking.",
               "patient": "I'll wait longer through your pauses before I answer."}[v]
    elif key in ("morning_at", "morning_time"):
        v = parse_clock(str(value))
        if v is None:
            return "error: tell me a time like 8am"
        data["morning_at"] = v
        msg = f"Morning briefing at {v}." if v else "Morning briefing at your usual time."
    elif key == "city":
        v = re.sub(r"\s+", " ", str(value)).strip()[:40]
        data["city"] = v
        msg = f"Weather for {v}." if v else "Weather for where you are."
    elif key in ("language", "lang"):
        v = str(value).strip().lower()
        v = {"hindi": "hindi", "hinglish": "hindi", "हिंदी": "hindi", "english": "english", "auto": "auto", "both": "auto"}.get(v, v)
        if v not in ("auto", "hindi", "english"):
            return "error: language is auto, hindi or english"
        data["language"] = v
        msg = {"auto": "I'll answer in the language you speak.", "hindi": "मैं हिंदी में जवाब दूँगा।",
               "english": "I'll answer in English."}[v]
    elif key in ("persona", "personality", "character", "manner"):
        v = str(value).strip().lower()
        v = {"butler": "butler", "formal": "butler", "polite": "butler", "sir": "butler", "friend": "friend",
             "buddy": "friend", "like me": "friend", "me": "friend", "casual": "friend", "dost": "friend"}.get(v, v)
        if v not in ("butler", "friend"):
            return "error: persona is butler or friend"
        data["persona"] = v
        if v == "friend" and data["address"] == "sir":
            data["address"] = ""                        # a friend doesn't call him sir
        elif v == "butler" and not data["address"]:
            data["address"] = "sir"
        msg = ("Okay, I'll talk like you now: casual, no more sir." if v == "friend"
               else "Very well, sir. Back to the butler.")
    elif key in ("reply_as", "replies", "auto_reply", "autoreply"):
        v = str(value).strip().lower()
        v = {"me": "me", "myself": "me", "as me": "me", "him": "me", "rose": "rose", "assistant": "rose",
             "as rose": "rose"}.get(v, v)
        if v not in ("me", "rose"):
            return "error: replies are written as me or as rose"
        data["reply_as"] = v
        msg = ("Replies for you are written in your own voice, as you." if v == "me"
               else "Replies for you say they're from ROSE, your assistant.")
    elif key in ("reply_hold", "hold", "reply_delay"):
        t = str(value).strip().lower()
        v = 0 if t in ("off", "none", "no", "0", "false") else None
        if v is None:
            m = re.fullmatch(r"(\d{1,3})\s*(s|sec|secs|seconds?|m|min|mins|minutes?)?", t)
            if not m:
                return "error: say how many seconds, or off"
            v = int(m.group(1)) * (60 if (m.group(2) or "").startswith("m") else 1)
        if v > 600:
            return "error: at most 10 minutes"
        data["reply_hold"] = v
        msg = f"Replies written as you wait {v} seconds, so you can cancel them." if v else "Replies written as you go out at once."
    elif key in ("reply_mode", "reply_ask", "ask_before_reply", "ask_first"):
        v = str(value).strip().lower().rstrip(".!")
        if key != "reply_mode":                     # "ask first: on/off"
            v = {"on": "ask", "yes": "ask", "true": "ask", "off": "auto", "no": "auto", "false": "auto"}.get(v, v)
        v = REPLY_MODE_WORDS.get(v, v)
        if v not in REPLY_MODES:
            return "error: the reply mode is smart, ask or auto"
        data["reply_mode"] = v
        msg = {"smart": "Smart replies: I answer fresh messages myself, but after a restart, a pile of old messages or a "
                        "long time away I ask you who to reply to first.",
               "ask": "I'll always ask you who to reply to before I answer anyone.",
               "auto": "I'll reply by myself again, without asking (I still skip chats you've already answered)."}[v]
    elif key in ("reply_ask_after", "ask_after", "away_ask_after"):
        t = str(value).strip().lower()
        m = re.fullmatch(r"(\d{1,4})\s*(m|min|mins|minutes?|h|hr|hrs|hours?)?", t)
        if not m:
            return "error: say how many minutes, like 30 or 2 hours"
        v = int(m.group(1)) * (60 if (m.group(2) or "").startswith("h") else 1)
        if not 1 <= v <= 24 * 60:
            return "error: between 1 minute and 24 hours"
        data["reply_ask_after"] = v
        msg = f"In smart mode I'll ask before replying once you've been away {v} minutes."
    elif key in ("winddown_at", "wind_down", "winddown", "bedtime", "checkin_at", "check_in", "mood_checkin"):
        k = "checkin_at" if key.startswith("check") or key.startswith("mood") else "winddown_at"
        v = parse_clock(str(value))
        if v is None:
            return "error: tell me a time like 00:30, or off"
        data[k] = v
        msg = ({"winddown_at": f"I'll start winding the day down at {v}.", "checkin_at": f"I'll check in on you at {v}."}[k]
               if v else {"winddown_at": "No night wind-down.", "checkin_at": "No daily check-in."}[k])
    elif key in ("narrate", "narration", "progress"):
        v = _bool(value)
        if v is None:
            return "error: narration is on or off"
        data["narrate"] = v
        msg = "I'll tell you what I'm doing during long jobs." if v else "No running commentary: I'll just do it and tell you the result."
    elif key in ("commute", "commute_mode"):
        v = _bool(value)
        if v is None:
            return "error: commute mode is on or off"
        data["commute"] = v
        msg = "Commute mode: I'll only say what matters, and messages in a line." if v else "Commute mode is off."
    elif key in ("focus_playlist", "focus_music", "study_playlist"):
        v = re.sub(r"\s+", " ", str(value)).strip()[:80]
        data["focus_playlist"] = "" if v.lower() in ("off", "none", "nothing") else v
        msg = f"Focus sessions start {data['focus_playlist']} on Spotify." if data["focus_playlist"] else "Focus sessions start no music."
    elif key in ("digest_at", "digest"):
        v = parse_clock(str(value))
        if v is None:
            return "error: tell me a time like 19:00, or off"
        data["digest_at"] = v
        msg = f"You'll get a summary of muted messages at {v}." if v else "No more digest of muted messages."
    elif key == "quiet_hours":
        m = re.split(r"\s*(?:-|–|to|until|till)\s*", str(value).strip(), maxsplit=1)
        a, b = (parse_clock(m[0]), parse_clock(m[1])) if len(m) == 2 else (parse_clock(m[0]) if m[0] in ("", "off") else None, "")
        if a is None or b is None:
            return "error: say it like 22:30 to 7am, or off"
        data["quiet_start"], data["quiet_end"] = a, b
        msg = f"Quiet hours {a} to {b}: nothing is read out then." if a and b else "Quiet hours are off."
    else:
        return f"error: I don't have a setting called {key}"
    _write(data)
    return msg


def add_item(key: str, item: str) -> str:
    key = {"vips": "vip", "important": "vip", "mute": "muted", "silence": "muted", "focus": "focus_apps",
           "focus_app": "focus_apps"}.get((key or "").lower(), (key or "").lower())
    item = re.sub(r"\s+", " ", str(item or "")).strip()[:60]
    if key not in LISTS or not item:
        return f"error: nothing to add to {key or 'that'}"
    data = dict(_read())
    cur = list(data[key])
    if item.lower() in (x.lower() for x in cur):
        return f"{item} is already on the {key.replace('_', ' ')} list."
    data[key] = (cur + [item])[-40:]
    _write(data)
    return {"vip": f"{item} is a VIP: their messages are always read out.",
            "muted": f"{item} is muted: shown on Rose Notch, never read out.",
            "urgent_words": f"\"{item}\" now marks a message as urgent.",
            "focus_apps": f"During focus, {item} is silenced (sound and notifications)."}[key]


def remove_item(key: str, item: str) -> str:
    key = {"vips": "vip", "important": "vip", "mute": "muted", "silence": "muted"}.get((key or "").lower(), (key or "").lower())
    item = str(item or "").strip().lower()
    if key not in LISTS or not item:
        return f"error: nothing to remove from {key or 'that'}"
    data = dict(_read())
    keep = [x for x in data[key] if item not in x.lower()]
    if len(keep) == len(data[key]):
        return f"{item} is not on the {key.replace('_', ' ')} list."
    data[key] = keep
    _write(data)
    return f"Removed {item} from the {key.replace('_', ' ')} list."


# ---- reading them -----------------------------------------------------------------------------------------
def address() -> str:
    return _read()["address"]


_SIR = re.compile(r"(,\s*)?\bsir\b", re.I)


def adorn(reply: str | None) -> str | None:
    """The code's own replies say 'sir'; this says what he asked to be called instead (or nothing)."""
    if not reply:
        return reply
    a = address()
    if a == "sir":
        return reply

    def sub(m: re.Match) -> str:
        if not a:
            return ""
        name = a[:1].upper() + a[1:] if m.group(0).strip(", ")[:1].isupper() else a
        return (m.group(1) or "") + name

    out = _SIR.sub(sub, reply)
    out = re.sub(r"\s+([.!?,])", r"\1", out).strip()
    out = re.sub(r"^[,\s]+", "", out)                       # "Sir, …" with no name left
    return out[:1].upper() + out[1:] if out else out


_VOCATIVE_SIR = re.compile(r",\s*sir\b(?=[\s.?!,;:\"')-])")


def address_examples(text: str) -> str:
    """The instructions' example lines ("Right away, sir." / "Pardon me, sir?") follow what he asked to be called: the
    model copies examples word for word, so a friend, or someone with no title, never hears "sir" from them. Only the
    ", sir" at the end of a quoted line changes; instructions that merely mention the word are left alone."""
    a = address()
    if a == "sir":
        return text
    return _VOCATIVE_SIR.sub((", " + a) if a else "", text)


ACK = re.compile(r"^(?:done|ok(?:ay)?|opened|opening|closed|clicked|typed|muted|noted|marked|saved|right away|"
                 r"brought it back|new tab|there it is|searching|one moment|sound is back|speed|zoom|volume|"
                 r"bookmarked|forgotten|launched|started|stopped|reloaded)\b", re.I)


def is_ack(reply: str) -> bool:
    """A few words that only say 'it happened' (not an answer he is waiting to hear)."""
    return len(reply.split()) <= 8 and bool(ACK.match(reply.strip()))


def speaks(reply: str) -> bool:
    mode = _read()["acks"]
    return mode == "spoken" or not is_ack(reply)


def silent(reply: str) -> bool:
    return _read()["acks"] == "silent" and is_ack(reply)


def _minutes(clock: str) -> int:
    h, m = clock.split(":")
    return int(h) * 60 + int(m)


def in_quiet_hours(now: float | None = None) -> bool:
    d = _read()
    if not d["quiet_start"] or not d["quiet_end"]:
        return False
    t = time.localtime(now if now is not None else time.time())
    cur, a, b = t.tm_hour * 60 + t.tm_min, _minutes(d["quiet_start"]), _minutes(d["quiet_end"])
    if a == b:
        return False
    return a <= cur < b if a < b else (cur >= a or cur < b)


def _has(names: list[str], *candidates: str) -> bool:
    cands = [c.lower() for c in candidates if c]
    return any(n.lower() in c for n in names for c in cands)


def is_vip(*who: str) -> bool:
    return _has(_read()["vip"], *who)


def is_muted(*who: str) -> bool:
    return _has(_read()["muted"], *who)


def is_urgent(text: str) -> bool:
    t = (text or "").lower()
    return any(re.search(rf"\b{re.escape(w.lower())}\b", t) for w in _read()["urgent_words"]) or "!!" in t


def prompt_block() -> str:
    """What the model is told about his preferences (nothing when they are all the defaults)."""
    d = _read()
    lines = []
    if d["persona"] == "friend":
        lines.append("Talk like his close friend, the way he talks (casual Hinglish, short, dry humour), not like a butler.")
    if d["style"] == "brief":
        lines.append("He wants BRIEF answers: one short sentence unless he asks for more. No preamble, no recap.")
    elif d["style"] == "detailed":
        lines.append("He likes DETAILED answers: explain your reasoning and give context, in plain spoken sentences.")
    if d["address"] != "sir":
        lines.append(f"Call him \"{d['address']}\" wherever these instructions say \"sir\"." if d["address"]
                     else "Do NOT address him by any name or title; wherever these instructions say \"sir\", leave it out.")
    if d["language"] == "hindi":
        lines.append("Answer in natural, everyday Hindi (Devanagari script; English words he uses are fine), whatever language "
                     "these instructions are in.")
    elif d["language"] == "english":
        lines.append("Always answer in English, even when he speaks Hindi or Hinglish; switch only if he asks you to.")
    elif d["language"] == "auto":
        lines.append("If he speaks Hindi or Hinglish, answer in the same; otherwise in English.")
    if not d["narrate"]:
        lines.append("NO RUNNING COMMENTARY: never announce what you're about to do or which page or step you're on "
                     "(no 'searching…', 'opening…', 'reading…'); do it, then give the result.")
    if d["commute"]:
        lines.append("COMMUTE MODE: he's on the move. Say only what matters, in one short sentence; messages as a one-line "
                     "summary each.")
    if d["acks"] != "spoken":
        lines.append("He doesn't want spoken confirmations for quick actions: after a plain success say nothing, "
                     "or at most one word.")
    return "HOW HE WANTS YOU TO TALK (his settings, they override the style above):\n" + "\n".join(lines) if lines else ""


def describe() -> str:
    d = _read()
    quiet = f"{d['quiet_start']} to {d['quiet_end']}" if d["quiet_start"] and d["quiet_end"] else "off"
    return (f"Style {d['style']}; I call you {d['address'] or 'nothing'}; quick actions are {d['acks']}; "
            f"proactive offers {'on' if d['proactive'] else 'off'}; routines {'start by themselves' if d['autorun'] else 'are offered'}; "
            f"I talk {'like a friend, the way you do' if d['persona'] == 'friend' else 'like a butler'}; "
            f"replies for you are written {'as you' if d['reply_as'] == 'me' else 'as ROSE'}; "
            f"reply mode {d['reply_mode']}" + (f" (asks after {d['reply_ask_after']} min away)" if d['reply_mode'] == 'smart' else "") + "; "
            f"quiet hours {quiet}; VIPs: {', '.join(d['vip']) or 'none'}; muted: {', '.join(d['muted']) or 'none'}.")

"""Promises you make out loud ("I'll send the report tomorrow", "I need to call Rahul by Friday") are noticed, and
ROSE offers once to set a reminder for them. Nothing is set without your yes."""
import re
import time

WHEN = (r"(tomorrow(?: morning| evening| night)?|tonight|today|this (?:morning|afternoon|evening|week|weekend)|"
        r"next (?:week|month|monday|tuesday|wednesday|thursday|friday|saturday|sunday)|"
        r"(?:on |by )?(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)|"
        r"in (?:\d+|an?|half an?) (?:minutes?|hours?|days?)|(?:at|by) \d{1,2}(?::\d{2})?\s*(?:am|pm)?|end of (?:the )?(?:day|week))")
PROMISE = re.compile(r"\b(?:i'?ll|i will|i'm going to|i am going to|i have to|i need to|i must|i should|i promised to|"
                     r"i've got to|i gotta)\s+(?P<what>[a-z][\w ',.-]{3,80}?)\s+(?P<when>" + WHEN + r")\b", re.I)
NOT_A_PROMISE = re.compile(r"^\W*(?:remind me|set a reminder|add .* to my|clove|rose)\b", re.I)
EVERY_S = 600
_last = {"at": 0.0, "seen": set()}


def find(text: str) -> tuple[str, str] | None:
    """(what, when) of a promise in what he said, or None."""
    t = (text or "").strip()
    if not t or NOT_A_PROMISE.search(t) or len(t) > 300:
        return None
    m = PROMISE.search(t)
    if not m:
        return None
    what = re.sub(r"\s+(?:by|on|at)$", "", m.group("what").strip(" ,."))
    return what, m.group("when").strip()


def offer(text: str, now: float | None = None) -> str | None:
    """The note for the model, once per promise and at most every ten minutes."""
    hit = find(text)
    now = now if now is not None else time.time()
    if not hit or now - _last["at"] < EVERY_S:
        return None
    key = hit[0].lower()
    if key in _last["seen"]:
        return None
    _last["at"] = now
    _last["seen"].add(key)
    what, when = hit
    return (f"[Commitment heard, not a request] He just said he will {what} ({when}). After answering what he asked, offer "
            f"ONCE in a few words to remind him (\"Shall I remind you {when}?\"); only if he says yes, call reminder add with "
            f"text \"{what}\" and when \"{when}\".")

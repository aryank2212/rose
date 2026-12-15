"""Small things he tells ROSE to keep, by voice: workouts and food, where he put things, bills coming up, his trips,
and what he copied lately. All in ~/.local/share/rose/lifelog.json (mode 600), on this PC.

- Gym and food: "did chest today", "had paneer and two roti": a weekly trend and a rough protein count (vegetarian
  foods he eats; an estimate, never advice).
- Lost items: "my charger is in the blue bag", later "where's my charger?".
- Bills: Claude subscriptions, phone recharge, domain renewals, monthly or yearly; a heads-up a few days before.
  Reminders only: ROSE never pays anything.
- Trips: dates, bookings and notes in one place, and a packing list for the length of the trip.
- Clipboard: the last 40 things he copied (text only, kept a day; anything that looks like a password, code or key is
  never kept), so "paste the link I copied an hour ago" works.
"""
import asyncio
import datetime
import json
import logging
import os
import re
import subprocess
import threading
import time
from pathlib import Path

import config

log = logging.getLogger("rose.lifelog")
PATH = Path(os.environ.get("ROSE_LIFELOG") or config.DATA_DIR / "lifelog.json")
_lock = threading.Lock()
BILL_WARN_DAYS = 3
CLIP_KEEP_S = 86400
CLIP_MAX = 40

# grams of protein, roughly, per usual serving
PROTEIN = {"paneer": 18, "dal": 9, "rajma": 9, "chole": 10, "chana": 10, "soya": 25, "soya chunks": 25, "tofu": 15,
           "roti": 3, "chapati": 3, "paratha": 5, "rice": 4, "egg": 6, "eggs": 6, "milk": 8, "curd": 8, "dahi": 8,
           "yogurt": 8, "whey": 24, "protein shake": 24, "peanut butter": 7, "peanuts": 7, "sprouts": 7, "oats": 5,
           "bread": 4, "poha": 4, "upma": 4, "idli": 2, "dosa": 4, "sandwich": 8, "maggi": 4, "pasta": 7,
           "almonds": 6, "lassi": 8, "cheese": 7, "moong": 9, "besan": 10, "chilla": 8}
NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "a": 1, "an": 1, "ek": 1, "do": 2, "teen": 3, "char": 4}


def _load() -> dict:
    try:
        d = json.loads(PATH.read_text())
        if isinstance(d, dict):
            return d
    except (OSError, ValueError):
        pass
    return {}


def _save(d: dict):
    PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1))
    os.chmod(tmp, 0o600)
    tmp.replace(PATH)


def _update(fn):
    with _lock:
        d = _load()
        out = fn(d)
        _save(d)
        return out


def _clean(s: str, n: int = 200) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()[:n]


# ---- gym and food ---------------------------------------------------------------------------------------------
def protein_of(text: str) -> int:
    t = " " + _clean(text).lower() + " "
    total = 0
    for food in sorted(PROTEIN, key=len, reverse=True):
        for m in re.finditer(rf"(?:\b(\d+|{'|'.join(NUM)})\s+)?\b{re.escape(food)}s?\b", t):
            q = m.group(1)
            n = int(q) if q and q.isdigit() else NUM.get(q or "", 1)
            total += PROTEIN[food] * min(n, 10)
        t = re.sub(rf"\b{re.escape(food)}s?\b", " ", t)
    return total


def workout(what: str, now: float | None = None) -> str:
    what = _clean(what)
    if not what:
        return "error: what did you train?"
    _update(lambda d: d.setdefault("workouts", []).append({"ts": now or time.time(), "what": what}))
    week = [w for w in _load().get("workouts", []) if w["ts"] > time.time() - 7 * 86400]
    return f"Logged: {what}. That's {len(week)} workout{'s' if len(week) != 1 else ''} this week."


def food(what: str, now: float | None = None) -> str:
    what = _clean(what)
    if not what:
        return "error: what did you eat?"
    g = protein_of(what)
    _update(lambda d: d.setdefault("food", []).append({"ts": now or time.time(), "what": what, "protein": g}))
    today = datetime.date.today()
    day = sum(f["protein"] for f in _load().get("food", []) if datetime.date.fromtimestamp(f["ts"]) == today)
    return f"Logged: {what} (about {g} g protein). About {day} g today (a rough estimate)."


def body_week(now: float | None = None) -> str:
    now = now or time.time()
    since = now - 7 * 86400
    d = _load()
    ws = [w for w in d.get("workouts", []) if w["ts"] >= since]
    fs = [f for f in d.get("food", []) if f["ts"] >= since]
    days = {datetime.date.fromtimestamp(f["ts"]) for f in fs}
    avg = sum(f["protein"] for f in fs) / len(days) if days else 0
    lines = [f"{len(ws)} workout{'s' if len(ws) != 1 else ''} this week" + (": " + ", ".join(w["what"] for w in ws[-6:]) if ws else "")]
    lines.append(f"food logged on {len(days)} days, about {avg:.0f} g protein a day (rough)" if fs else "no food logged")
    return "; ".join(lines) + "."


# ---- lost items -----------------------------------------------------------------------------------------------
def _item_key(s: str) -> str:
    s = re.sub(r"^(my|the|mera|meri|mere)\s+", "", _clean(s).lower())
    return re.sub(r"[^\w ]", "", s).strip()


def put(item: str, where: str) -> str:
    k, where = _item_key(item), _clean(where, 120)
    if not k or not where:
        return "error: what, and where is it?"
    _update(lambda d: d.setdefault("items", {}).__setitem__(k, {"where": where, "ts": time.time(), "item": _clean(item, 60)}))
    return f"Got it: {_clean(item, 60)} is {where}."


def where(item: str) -> str:
    k = _item_key(item)
    items = _load().get("items", {})
    hit = items.get(k) or next((v for kk, v in items.items() if k and (k in kk or kk in k)), None)
    if not hit:
        return f"You haven't told me where {item} is."
    import memory
    return f"{hit['item']} is {hit['where']} (you told me {memory._ago(hit['ts'])})."


# ---- bills ------------------------------------------------------------------------------------------------------
def bill(name: str, day: int, every: str = "monthly", month: int = 0, amount: str = "") -> str:
    name = _clean(name, 50)
    try:
        day = int(day)
    except (TypeError, ValueError):
        return "error: which day of the month is it due?"
    if not name or not 1 <= day <= 31 or every not in ("monthly", "yearly"):
        return "error: a bill needs a name, a day (1-31) and monthly or yearly"
    if every == "yearly" and not 1 <= int(month or 0) <= 12:
        return "error: a yearly bill needs its month (1-12)"
    _update(lambda d: d.setdefault("bills", {}).__setitem__(name.lower(), {"name": name, "day": day, "every": every,
                                                                            "month": int(month or 0), "amount": _clean(amount, 30)}))
    return f"I'll remind you {BILL_WARN_DAYS} days before {name} is due ({'every month on the ' + str(day) if every == 'monthly' else f'{day}/{month} every year'})."


def _next_due(b: dict, today: datetime.date) -> datetime.date:
    def mk(y, m):
        import calendar
        return datetime.date(y, m, min(b["day"], calendar.monthrange(y, m)[1]))
    if b["every"] == "yearly":
        d = mk(today.year, b["month"])
        return d if d >= today else mk(today.year + 1, b["month"])
    d = mk(today.year, today.month)
    if d >= today:
        return d
    y, m = (today.year + 1, 1) if today.month == 12 else (today.year, today.month + 1)
    return mk(y, m)


def bills(today: datetime.date | None = None) -> str:
    today = today or datetime.date.today()
    bs = _load().get("bills", {}).values()
    if not bs:
        return "No bills saved."
    rows = sorted(((_next_due(b, today), b) for b in bs), key=lambda x: x[0])
    return "Bills: " + "; ".join(f"{b['name']}" + (f" ({b['amount']})" if b["amount"] else "") +
                                 f" due {d.strftime('%a %d %b')} (in {(d - today).days} days)" for d, b in rows)


def drop_bill(name: str) -> str:
    k = _clean(name, 50).lower()
    gone = _update(lambda d: d.setdefault("bills", {}).pop(k, None))
    return f"Removed {name}." if gone else f"error: no bill called {name}"


def bills_due(today: datetime.date | None = None) -> list[str]:
    today = today or datetime.date.today()
    out = []
    for b in _load().get("bills", {}).values():
        n = (_next_due(b, today) - today).days
        if n <= BILL_WARN_DAYS:
            out.append(f"{b['name']}" + (f" ({b['amount']})" if b["amount"] else "") + (" today" if n == 0 else f" in {n} days"))
    return out


# ---- trips --------------------------------------------------------------------------------------------------------
def trip(name: str, start: str = "", end: str = "", note: str = "") -> str:
    name = _clean(name, 50)
    if not name:
        return "error: which trip?"

    def f(d):
        t = d.setdefault("trips", {}).setdefault(name.lower(), {"name": name, "start": "", "end": "", "notes": []})
        if start:
            t["start"] = _clean(start, 20)
        if end:
            t["end"] = _clean(end, 20)
        if note:
            t["notes"].append(_clean(note, 300))
        return t
    t = _update(f)
    return f"Trip {t['name']}: {t['start'] or '?'} to {t['end'] or '?'}" + (f"; {len(t['notes'])} notes" if t["notes"] else "") + "."


def _days(t: dict) -> int:
    try:
        a = datetime.date.fromisoformat(t["start"])
        b = datetime.date.fromisoformat(t["end"])
        return max(1, (b - a).days + 1)
    except ValueError:
        return 3


def packing(t: dict, cold: bool = False) -> list[str]:
    n = _days(t)
    items = [f"{min(n, 7)} t-shirts", f"{min(n, 7) + 1} pairs of socks and underwear", "2 pairs of trousers", "sleepwear",
             "toothbrush, paste, deodorant", "phone charger and power bank", "earphones", "ID card (Aadhaar / college ID)",
             "medicines you take", "water bottle", "some cash and UPI ready"]
    if cold:
        items += ["a warm jacket", "a sweater or hoodie", "gloves and a cap"]
    if n > 3:
        items += ["laundry bag", "a second pair of shoes"]
    return items


def show_trip(name: str = "") -> str:
    trips = _load().get("trips", {})
    if not trips:
        return "No trips saved."
    t = trips.get(_clean(name, 50).lower()) if name else max(trips.values(), key=lambda x: x.get("start") or "")
    if not t:
        return f"error: no trip called {name}; trips: {', '.join(x['name'] for x in trips.values())}"
    cold = bool(re.search(r"dharamshala|manali|shimla|mussoorie|kasol|leh|ladakh|spiti|mcleod|auli|kashmir", t["name"], re.I))
    return (f"Trip {t['name']}, {t['start'] or '?'} to {t['end'] or '?'} ({_days(t)} days). Notes: "
            + ("; ".join(t["notes"]) or "none") + ". Pack: " + ", ".join(packing(t, cold)) + ".")


# ---- clipboard history --------------------------------------------------------------------------------------------
SECRET = re.compile(r"^\s*\d{4,8}\s*$|^(sk|pk|rk|ghp|gho|github_pat|xox[abp]|AIza|ya29|eyJ)[-_A-Za-z0-9.]{10,}|"
                    r"-----BEGIN|password|passwd|\bpin\b|otp|^[A-Za-z0-9+/=_-]{24,}$", re.I)


def clip_seen(text: str, now: float | None = None) -> bool:
    t = (text or "").strip()
    if not t or len(t) > 2000 or SECRET.search(t):
        return False
    now = now or time.time()

    def f(d):
        c = [x for x in d.get("clips", []) if now - x["ts"] < CLIP_KEEP_S and x["text"] != t]
        c.append({"ts": now, "text": t})
        d["clips"] = c[-CLIP_MAX:]
    _update(f)
    return True


def clips(query: str = "", minutes_ago: float = 0) -> str:
    rows = [c for c in _load().get("clips", []) if time.time() - c["ts"] < CLIP_KEEP_S]
    q = _clean(query).lower()
    if q in ("link", "url", "links"):
        rows = [c for c in rows if re.search(r"https?://|www\.", c["text"])]
    elif q:
        rows = [c for c in rows if q in c["text"].lower()]
    if minutes_ago:
        target = time.time() - float(minutes_ago) * 60
        rows = sorted(rows, key=lambda c: abs(c["ts"] - target))[:3]
    else:
        rows = rows[::-1][:5]
    if not rows:
        return "Nothing like that in what you copied today."
    import memory
    return "Copied: " + " | ".join(f"[{memory._ago(c['ts'])}] {c['text'][:200]}" for c in rows) + \
        " (to paste one: clipboard set with its text, then press ctrl+v)"


async def run(a):
    """The clipboard watch (every 3 s) and the bills heads-up (once a day)."""
    import predict
    last, warned = "", ""
    await asyncio.sleep(30)
    while True:
        try:
            r = await asyncio.to_thread(subprocess.run, ["wl-paste", "--no-newline", "--type", "text"],
                                        capture_output=True, text=True, timeout=3)
            cur = r.stdout if r.returncode == 0 else ""
            if cur and cur != last:
                last = cur
                await asyncio.to_thread(clip_seen, cur)
        except (OSError, subprocess.TimeoutExpired):
            await asyncio.sleep(60)
        try:
            today = datetime.date.today().isoformat()
            if warned != today and datetime.datetime.now().hour >= 10 and predict.present(a):
                warned = today
                due = bills_due()
                if due:
                    await a.notify("[Bills coming up, not a request] Tell him in one line (ROSE never pays): " + "; ".join(due))
        except Exception as e:                                       # noqa: BLE001
            log.warning("lifelog: %s", str(e)[:120])
        await asyncio.sleep(3)

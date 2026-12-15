"""ROSE adapting to how you actually use it, from what was measured (analytics.db), not from guesses.

What it notices over the last two weeks, and what it does about it:
  - you cut replies short often            -> the model is told to keep answers shorter (unless you chose a style)
  - a tool fails for you more than it works -> the model is told, so it checks the result and offers another way
  - the tools you use most                  -> always offered to the model, so a request never misses one
  - the apps you open, the music you play   -> the model knows your usual choices ("play something" means Spotify)
  - the hours you are active                -> shown on the Analytics page
Offers you keep ignoring are backed off in predict.py; commands you repeat become instant ones in learned.py.
Nothing here changes a setting you made yourself.
"""
import logging
import time

import analytics
import interaction

log = logging.getLogger("rose.adapt")
DAYS = 14
MIN_REPLIES = 10              # before it judges how long replies should be
INTERRUPT_SHARE = 0.30        # cutting this many replies short means "shorter, please"
MIN_CALLS = 5                 # before it judges a tool
SHAKY_BELOW = 0.60
FAVOURITES = 4
PREFERENCE_SHARE = 0.70       # one choice must be this much of the total to be "his usual"
MIN_CHOICES = 5
MUSIC = {"play_spotify": "Spotify", "play_youtube": "YouTube"}
# Tools that are not an action he asked for (his own words, housekeeping): never "favourites".
NOT_FAVOURITE = {"recall", "remember", "job_status", "show_plan", "update_step", "record_approval", "todo",
                 "learned_shortcuts", "shortcut", "analytics", "customize", "predict"}
_cache: tuple[float, dict] | None = None


def profile(now: float | None = None, fresh: bool = False) -> dict:
    global _cache
    now = now if now is not None else time.time()
    if not fresh and _cache and now - _cache[0] < 300:
        return _cache[1]
    since = now - DAYS * 86400
    ev = analytics.rows(since=since, limit=50_000)
    replies = [e for e in ev if e["kind"] == "reply"]
    interrupts = sum(1 for e in ev if e["kind"] == "interrupt")
    tools: dict[str, list[int]] = {}
    apps: dict[str, int] = {}
    hours = [0] * 24
    for e in ev:
        if e["kind"] != "tool":
            continue
        t = tools.setdefault(e["name"], [0, 0])
        t[0] += 1
        t[1] += e["ok"]
        hours[time.localtime(e["ts"]).tm_hour] += 1
        if e["name"] == "open_app" and e["detail"]:
            apps[e["detail"].lower()] = apps.get(e["detail"].lower(), 0) + 1
    interrupt_share = interrupts / len(replies) if len(replies) >= MIN_REPLIES else None
    shaky = sorted(((n, c[1] / c[0], c[0]) for n, c in tools.items() if c[0] >= MIN_CALLS and c[1] / c[0] < SHAKY_BELOW),
                   key=lambda x: x[1])
    favourites = [n for n, c in sorted(tools.items(), key=lambda kv: -kv[1][0])
                  if n not in NOT_FAVOURITE and c[0] >= 3][:FAVOURITES]
    music = {MUSIC[n]: tools[n][0] for n in MUSIC if n in tools}
    usual_music = ""
    total = sum(music.values())
    if total >= MIN_CHOICES:
        name, n = max(music.items(), key=lambda kv: kv[1])
        if n / total >= PREFERENCE_SHARE:
            usual_music = name
    usual_apps = [a for a, n in sorted(apps.items(), key=lambda kv: -kv[1]) if n >= MIN_CHOICES][:3]
    active = busiest_run(hours)
    out = {
        "shorter": interrupt_share is not None and interrupt_share >= INTERRUPT_SHARE,
        "interrupt_share": interrupt_share, "shaky": shaky, "favourites": favourites,
        "usual_music": usual_music, "usual_apps": usual_apps,
        "active_hours": (min(active), max(active)) if active else None, "replies": len(replies),
    }
    _cache = (now, out)
    return out


def busiest_run(hours: list[int]) -> list[int]:
    """The hours of the day (one run in a row) in which most of his activity falls: those with at least a quarter of the
    busiest hour's. Two separate stretches (morning and night) give the busier one."""
    if not any(hours):
        return []
    floor = max(hours) * 0.25
    best, run = [], []
    for h in range(24):
        if hours[h] and hours[h] >= floor:
            run.append(h)
        else:
            run = []
        if sum(hours[x] for x in run) > sum(hours[x] for x in best):
            best = list(run)
    return best


def favourite_tools() -> list[str]:
    try:
        return profile()["favourites"]
    except Exception:                                        # noqa: BLE001
        return []


def prompt_block() -> str:
    """What the model is told it has learned about him (empty until there is something real to say)."""
    try:
        p = profile()
    except Exception as e:                                   # noqa: BLE001
        log.debug("adapt: %s", e)
        return ""
    lines = []
    if p["shorter"] and interaction.get()["style"] == "normal":
        lines.append(f"He cuts your replies short on about {round(100 * p['interrupt_share'])}% of answers: keep them shorter "
                     "than you would, and lead with the result.")
    for name, rate, n in p["shaky"][:3]:
        lines.append(f"{name} has worked only {round(rate * 100)}% of the time for him ({n} tries lately): check what it returns "
                     "before you say it worked, and offer another way if it fails.")
    if p["usual_music"]:
        lines.append(f"When he says 'play some music' without naming a service, he usually means {p['usual_music']}.")
    if p["usual_apps"]:
        lines.append("Apps he opens most: " + ", ".join(p["usual_apps"]) + ".")
    return "WHAT YOU HAVE LEARNED ABOUT HIM (measured from his use):\n" + "\n".join(f"- {x}" for x in lines) if lines else ""


def describe() -> str:
    p = profile(fresh=True)
    bits = []
    if p["replies"] < MIN_REPLIES:
        bits.append(f"I've only heard {p['replies']} of my replies measured so far, so I haven't judged how long they should be")
    elif p["shorter"]:
        bits.append(f"you cut me short on {round(100 * p['interrupt_share'])}% of answers, so I keep them shorter")
    else:
        bits.append(f"my answers suit you (you cut me short on {round(100 * (p['interrupt_share'] or 0))}%)")
    if p["favourites"]:
        bits.append("you use " + ", ".join(t.replace("_", " ") for t in p["favourites"]) + " most")
    if p["usual_music"]:
        bits.append(f"for music you usually mean {p['usual_music']}")
    if p["shaky"]:
        bits.append("shaky for you: " + ", ".join(f"{n.replace('_', ' ')} ({round(r * 100)}%)" for n, r, _ in p["shaky"][:3]))
    if p["active_hours"]:
        a, b = p["active_hours"]
        bits.append(f"you're mostly active {a:02d}:00 to {b + 1:02d}:00")
    return "What I've learned: " + "; ".join(bits) + "."


def snapshot() -> dict:
    p = profile(fresh=True)
    return {"shorter": p["shorter"], "interrupt_share": None if p["interrupt_share"] is None else round(100 * p["interrupt_share"]),
            "shaky": [{"name": n, "rate": round(r * 100), "calls": c} for n, r, c in p["shaky"]],
            "favourites": p["favourites"], "usual_music": p["usual_music"], "usual_apps": p["usual_apps"],
            "active_hours": p["active_hours"]}

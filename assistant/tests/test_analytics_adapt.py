"""What ROSE measures (analytics), the habits it finds (predict) and how it adapts (adapt)."""
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp())
os.environ["XDG_STATE_HOME"] = str(TMP / "state")
os.environ["ROSE_ANALYTICS_DB"] = str(TMP / "analytics.db")
os.environ["ROSE_INTERACTION"] = str(TMP / "interaction.json")
os.environ["ROSE_PREDICT_STATE"] = str(TMP / "predict.json")

import adapt  # noqa: E402
import analytics  # noqa: E402
import interaction  # noqa: E402
import predict  # noqa: E402

fails = 0


def check(name, ok, detail=""):
    global fails
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail and not ok else ""))
    fails += not ok


def at(day_offset: int, hh: int, mm: int, base: float) -> float:
    """`day_offset` days before `base`'s date, at hh:mm local."""
    lt = time.localtime(base - day_offset * 86400)
    return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, hh, mm, 0, 0, 0, -1))


# A fixed "now": a Wednesday at 09:05, so the weekday/weekend split is predictable.
NOW = time.mktime((2026, 11, 11, 9, 5, 0, 0, 0, -1))

# ---- analytics -----------------------------------------------------------------------------------------------
analytics.reset(TMP / "analytics.db")
for i in range(8):
    analytics.record("tool", "open_app", True, 40 + i, "code", ts=NOW - 3600 * i)
for i in range(6):
    analytics.record("tool", "browser", i % 3 == 0, 900, ts=NOW - 600 * i)           # 2 of 6 worked
for ms in (800, 900, 1000, 1100, 3000):
    analytics.record("reply", "gemini", True, ms, ts=NOW - 100)
analytics.record("interrupt", "gemini", ts=NOW - 90)
analytics.record("fast", "builtin", ts=NOW - 80)
analytics.record("notice", "announced", ts=NOW - 70)
analytics.record("notice", "muted", ts=NOW - 60)
analytics.record("tool", "old_tool", True, 1, ts=NOW - 40 * 86400)                   # outside a week
s = analytics.summary(7, NOW)
check("tool calls are counted inside the window", s["tool_calls"] == 14, str(s["tool_calls"]))
check("the success rate is measured", s["tool_rate"] == round(100 * 10 / 14), str(s["tool_rate"]))
check("the most used tool comes first", s["top_tools"][0]["name"] == "open_app" and s["top_tools"][0]["rate"] == 100)
check("a shaky tool shows its rate", next(t for t in s["top_tools"] if t["name"] == "browser")["rate"] == 33)
check("reply latency has a median and a slow end", s["latency"]["p50"] == 1000 and s["latency"]["p95"] > 2000, str(s["latency"]))
check("interruptions are a share of replies", s["interrupt_rate"] == 20, str(s["interrupt_rate"]))
check("instant commands and notices are counted", s["instant"] == 1 and s["notices"] == {"announced": 1, "muted": 1})
check("one row per day, oldest first", len(s["per_day"]) == 7 and s["per_day"][-1]["day"] > s["per_day"][0]["day"])
check("old events fall outside", all(t["name"] != "old_tool" for t in s["top_tools"]))
words = analytics.text(7, NOW)
check("the words give the counts and what is shaky", "14 actions" in words and "71%" in words and "browser" in words, words)
check("a percentile is interpolated", analytics.percentile([1, 2, 3, 4], 0.5) == 2.5)
analytics.reset(TMP / "empty.db")
check("nothing measured says so", "Nothing measured" in analytics.text(7, NOW))
analytics.reset(TMP / "analytics.db")
check("recording survives a closed database", (analytics.reset(TMP / "x.db"), analytics.record("tool", "t"))[1] is None)
analytics.reset(TMP / "analytics.db")

# ---- predict: habits from starts -------------------------------------------------------------------------------
analytics.reset(TMP / "p.db")
# morning_plan: 5 weekdays this fortnight at about 9:00-9:20 (Mon 9 Nov back through earlier weekdays)
weekday_offsets = [2, 3, 4, 5, 8, 9]                        # days before Wed 11 Nov that are weekdays (Mon, Sun?, ...)
starts = []
for off in range(1, 22):
    t = at(off, 9, 0 + (off * 7) % 20, NOW)
    if time.localtime(t).tm_wday < 5:
        starts.append((t, "morning_plan"))
for off in (1, 2, 6):                                       # Tue, Mon, Thu: three weekday evenings
    starts.append((at(off, 23, 30, NOW), "night_log"))
starts.append((at(2, 14, 0, NOW), "focus"))                 # focus twice only
starts.append((at(5, 16, 0, NOW), "focus"))
preds = {p.name: p for p in predict.predictions(starts, NOW)}
check("a habit at a steady time is found", "morning_plan" in preds)
check("its usual time is the median", preds["morning_plan"].clock[:2] == "09", preds["morning_plan"].clock)
check("two starts are not a habit", "focus" not in preds)
check("three weekday evenings are a habit", "night_log" in preds and preds["night_log"].clock == "23:30", str(preds.keys()))
erratic = [(at(o, h, 0, NOW), "gym") for o, h in ((1, 6), (2, 13), (3, 21), (4, 9), (7, 18))]
check("scattered times are not a habit", all(p.name != "gym" for p in predict.predictions(erratic, NOW)))
stale = [(at(o + 20, 9, 0, NOW), "stale") for o in range(1, 8)]
check("an old habit is dropped", all(p.name != "stale" for p in predict.predictions(stale, NOW)))
after_midnight = [(at(o, 0, 20 + o, NOW), "late") for o in range(1, 8)]
late = [p for p in predict.predictions(after_midnight, NOW) if p.name == "late"]
check("an after-midnight habit keeps its time", bool(late) and late[0].clock.startswith("00:"), str(late))
sat = [(t, n) for t, n in starts if time.localtime(t).tm_wday >= 5]
check("weekend starts don't make a weekday habit", all(daytype == "weekday" for daytype in (p.daytype for p in preds.values())))

# the offer window
mp = preds["morning_plan"]
p_clock = mp.minute % 1440
def at_minute(m):                                           # today (NOW's date) at minute-of-day m
    return NOW - (9 * 60 + 5) * 60 + m * 60
check("offered a little before the usual time", len(predict.due([mp], starts, {}, at_minute(p_clock - 2))) == 1)
check("offered within the window after it", len(predict.due([mp], starts, {}, at_minute(p_clock + 20))) == 1)
check("not offered long after", predict.due([mp], starts, {}, at_minute(p_clock + 60)) == [])
check("not offered long before", predict.due([mp], starts, {}, at_minute(p_clock - 30)) == [])
check("not offered once he has started it today", predict.due([mp], starts + [(NOW - 60, "morning_plan")], {}, NOW) == [])
check("not offered twice a day", predict.due([mp], starts, {"morning_plan": predict.day_key(NOW)}, at_minute(p_clock)) == [])
predict.mute("morning plan")
check("a muted habit is not offered", predict.due([mp], starts, {}, at_minute(p_clock)) == [])
check("muting is by the words he used", "morning_plan" in predict.muted())
predict.mute("morning plan", False)
check("unmuting offers it again", len(predict.due([mp], starts, {}, at_minute(p_clock))) == 1)

# ignored offers back off, and starting it again ends that
analytics.reset(TMP / "b.db")
for d in (5, 4, 3):
    analytics.record("notice", "offer", True, 0, "morning_plan", ts=NOW - d * 86400)
check("three ignored offers make a streak", predict.ignored_streak("morning_plan", NOW) == 3)
analytics.record("start", "morning_plan", ts=NOW - 3 * 86400 + 600)                    # took the third one up
check("taking one up ends the streak", predict.ignored_streak("morning_plan", NOW) == 0)
analytics.reset(TMP / "c.db")
analytics.record("notice", "offer", True, 0, "morning_plan", ts=NOW - 60)
check("a fresh offer is not yet 'ignored'", predict.ignored_streak("morning_plan", NOW) == 0)
check("it is described in words", "morning plan" in predict.describe_action("morning_plan"))

# ---- adapt: the profile from measured use ----------------------------------------------------------------------
analytics.reset(TMP / "d.db")
for i in range(12):
    analytics.record("reply", "gemini", True, 900, ts=NOW - i * 60)
for i in range(5):
    analytics.record("interrupt", "gemini", ts=NOW - i * 60)                         # 5 of 12: 42%
for i in range(7):
    analytics.record("tool", "play_spotify", True, 100, ts=NOW - i * 3600)
analytics.record("tool", "play_youtube", True, 100, ts=NOW - 100)
for i in range(6):
    analytics.record("tool", "browser", i == 0, 100, ts=NOW - i * 500)               # 1 of 6
for i in range(5):
    analytics.record("tool", "open_app", True, 30, "firefox", ts=NOW - i * 900)
adapt._cache = None
p = adapt.profile(NOW, fresh=True)
check("cutting replies short is noticed", p["shorter"] and p["interrupt_share"] > 0.4, str(p["interrupt_share"]))
check("a tool that mostly fails is flagged", p["shaky"] and p["shaky"][0][0] == "browser")
check("his usual music service is learned", p["usual_music"] == "Spotify")
check("the apps he opens are learned", p["usual_apps"] == ["firefox"])
check("favourites are his most used tools", p["favourites"][0] == "play_spotify" and "browser" in p["favourites"])
adapt._cache = (time.time(), p)
block = adapt.prompt_block()
check("the model is told, with the measured numbers", "shorter" in block and "browser" in block and "Spotify" in block, block)
interaction.set_value("style", "detailed")
check("a style he chose is never overridden", "shorter" not in adapt.prompt_block())
interaction.set_value("style", "normal")
analytics.reset(TMP / "e.db")
adapt._cache = None
check("nothing measured: nothing claimed", adapt.prompt_block() == "")
check("the description says it hasn't judged yet", "haven't judged" in adapt.describe())

print("ALL PASSED" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)

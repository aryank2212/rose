"""Looking out for him (care.py): moods and low streaks, family check-ins, friends gone quiet, the weekly review with
what ROSE learned, and the loop that runs the check-in and the night wind-down. Throw-away files only."""
import asyncio
import datetime
import os
import sys
import tempfile
import time
import types
from pathlib import Path

T = tempfile.mkdtemp()
for k, v in {"ROSE_CARE": "care.json", "ROSE_INTERACTION": "interaction.json", "ROSE_MYSTYLE": "mystyle.json",
             "ROSE_MEMORY_DB": "memory.db", "ROSE_ANALYTICS_DB": "analytics.db"}.items():
    os.environ[k] = f"{T}/{v}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import care  # noqa: E402
import interaction  # noqa: E402
import memory  # noqa: E402
import mystyle  # noqa: E402

fails = 0


def check(name, ok):
    global fails
    print(("PASS " if ok else "FAIL ") + name)
    fails += not ok


DAY = 86400
now = time.time()

# ---- mood -----------------------------------------------------------------------------------------------------
check("a mood out of range is refused", care.log_mood(9).startswith("error") and care.log_mood("meh").startswith("error"))
check("a good day is just logged", care.log_mood(4, "shipped it", now - 4 * DAY) == "Logged: 4/5.")
care.log_mood(2, "tired", now - 2 * DAY)
care.log_mood(1, "", now - DAY)
check("two low days: no alarm yet", care.low_streak() == 2)
out = care.log_mood(2, "exams")
check("three low days in a row: ROSE is told to say so, kindly", care.low_streak() == 3 and "14416" in out and "gently" in out)
check("the history reads back", "4 check-ins" in care.mood_history() and "exams" in care.mood_history())

# ---- family and friends ---------------------------------------------------------------------------------------
check("keep up with someone", "3 days" in care.keep_up("Mom", 3))
mystyle.add("Mom", ["haan mumma", "khana kha liya", "aa rha hu", "ok"], ts=now - 5 * DAY)
check("overdue: reminded", any(x.startswith("Mom") for x in care.family_due(now)))
mystyle.add("Mom", ["call karta hu abhi"], ts=now - 3600)
check("talked lately: not reminded", not care.family_due(now))
check("0 stops it", "No more" in care.keep_up("Mom", 0) and not care.family_due(now))
mystyle.add("Dev", ["kaisi hai", "miss kr rha tha baatein", "chal baad me"], ts=now - 20 * DAY)
mystyle.add("Anish", ["game?", "aaja", "kal khelte"], ts=now - 2 * DAY)
q = care.quiet_friends(now)
check("a close friend gone quiet two weeks is noticed", any(x.startswith("Dev") for x in q))
check("…one he talked to lately is not", not any(x.startswith("Anish") for x in q))
check("he can name a close friend", "close-friends" in care.mark_close("Sara") and "Sara" in care.close_friends())

# ---- what ROSE learned, the week -------------------------------------------------------------------------------
memory.remember("He started learning Rust this week")
learned = care.learned_this_week()
check("what ROSE learned is listed, with ids to forget", "learning Rust" in learned and "#" in learned and "forget" in learned)
w = care.weekly(now)
check("the weekly review has every part", all(k in w for k in ("Shipped:", "Talked to most:", "Nights:", "Mood:", "Learned")))

# ---- the loop -----------------------------------------------------------------------------------------------------
said, modes = [], []


class A:
    mode = "off"
    autoreply = None
    client = None

    async def notify(self, text):
        said.append(text)

    def set_mode(self, m):
        self.mode = m
        modes.append(m)


import predict  # noqa: E402
predict.present = lambda a: a.mode == "off"


class Clock(datetime.datetime):
    at = datetime.datetime(2026, 11, 25, 21, 35)

    @classmethod
    def now(cls, tz=None):
        return cls.at


async def tick(a, n=2):
    real = asyncio.sleep
    calls = {"n": 0}

    async def fast(s):
        calls["n"] += 1
        if calls["n"] > n:
            raise asyncio.CancelledError
        await real(0)
    care.asyncio = types.SimpleNamespace(sleep=fast, to_thread=asyncio.to_thread)
    care.datetime = types.SimpleNamespace(datetime=Clock, date=datetime.date, time=datetime.time)
    try:
        await care.run(a)
    except asyncio.CancelledError:
        pass
    care.asyncio, care.datetime = asyncio, datetime

a = A()
asyncio.run(tick(a))
check("no check-in until he sets a time", not any("check-in" in x for x in said))
interaction.set_value("checkin_at", "21:30")
asyncio.run(tick(a))
check("the daily check-in asks how he's actually doing", any("actually doing" in x for x in said))
n = len(said)
asyncio.run(tick(a))
check("…once a day", not any("actually doing" in x for x in said[n:]))

interaction.set_value("winddown_at", "00:30")
Clock.at = datetime.datetime(2026, 11, 26, 0, 40)
asyncio.run(tick(a, 3))
check("the wind-down wraps up the day and nudges him to sleep", any("wind-down" in x and "sleep" in x for x in said))
check("…then Do Not Disturb", a.mode == "dnd")
Clock.at = datetime.datetime(2026, 11, 26, 9, 0)
asyncio.run(tick(a))
check("…which ends in the morning", a.mode == "off")
care.datetime = types.SimpleNamespace(datetime=Clock, date=datetime.date, time=datetime.time)
care.skip_tonight()                                  # said at 9 am: tonight's 00:30 wind-down falls on the 27th
care.datetime = datetime
Clock.at = datetime.datetime(2026, 11, 27, 0, 45)
n = len(said)
asyncio.run(tick(a, 3))
check("skip tonight skips it", not any("wind-down" in x for x in said[n:]) and a.mode == "off")
night = {"dnd_at": "2026-11-27T23:30"}
check("a wind-down before midnight keeps DND through the night", not care._dnd_over(night, datetime.datetime(2026, 11, 28, 2, 0)))
check("…and ends it at 6 the next morning", care._dnd_over(night, datetime.datetime(2026, 11, 28, 6, 0)))
check("one after midnight ends the same morning", care._dnd_over({"dnd_at": "2026-11-28T00:40"}, datetime.datetime(2026, 11, 28, 6, 5))
      and not care._dnd_over({"dnd_at": "2026-11-28T00:40"}, datetime.datetime(2026, 11, 28, 5, 0)))
check("…and an older version's date stamp still ends", care._dnd_over({"dnd_since": "2026-11-27"}, datetime.datetime(2026, 11, 28, 7, 0)))

import people  # noqa: E402
tomorrow = datetime.date.today() + datetime.timedelta(days=1)
people.note("Riya", f"Riya's birthday is on {tomorrow.day} {tomorrow.strftime('%B')}")
Clock.at = datetime.datetime(2030, 1, 1, 20, 30)
a.mode = "off"
n = len(said)
asyncio.run(tick(a, 4))
check("the evening before a birthday, he's told", any("Birthday tomorrow" in x and "Riya" in x for x in said[n:]))

print("ALL PASSED" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)

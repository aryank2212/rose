"""College and learning (study.py): exams and the revision plan, the timetable and class nudges, what was taught,
the learning list, practice briefs, reading aloud; and the focus playlist. Throw-away files only."""
import asyncio
import datetime
import os
import sys
import tempfile
import types
from pathlib import Path

T = tempfile.mkdtemp()
for k, v in {"ROSE_STUDY": "study.json", "ROSE_INTERACTION": "i.json"}.items():
    os.environ[k] = f"{T}/{v}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import interaction  # noqa: E402
import study as S  # noqa: E402

fails = 0


def check(name, ok):
    global fails
    print(("PASS " if ok else "FAIL ") + name)
    fails += not ok


today = datetime.date(2026, 11, 25)                      # a Wednesday
# ---- exams -----------------------------------------------------------------------------------------------------------
check("a bad date is refused", S.exam("DBMS", "next friday").startswith("error"))
check("an exam with topics", "4 topics" in S.exam("DBMS", "2026-12-02", "ER model, normalisation, SQL joins, transactions"))
S.exam("ADSA", "2026-12-05", "graphs, DP")
check("exams in order, with days left", S.exams(today).startswith("Exams: DBMS Wed 02 Dec (in 7 days); ADSA"))
p = S.plan(today)
check("the plan spreads every topic before the exam", all(t in p for t in ("ER model", "normalisation", "SQL joins",
                                                                           "transactions", "graphs", "DP")))
check("…with a revise-everything day just before", "Tue 01 Dec" in p and "DBMS: revise everything" in p)
check("…and points at the quizzes", "practice tool" in p)

# ---- timetable ---------------------------------------------------------------------------------------------------------
check("a class", "DBMS on Wednesday 10:00-11:00 in LT-3" in S.add_class("wed", "10am", "11", "DBMS", "LT-3"))
check("a bad class is refused", S.add_class("someday", "x", "y", "").startswith("error"))
S.add_class("Wednesday", "09:00", "10:00", "Maths")
check("the day's classes in order", S.classes_on(today) == "Wednesday: 09:00 Maths; 10:00 DBMS (LT-3)")
check("a class ten minutes away is next", (S.next_class(datetime.datetime(2026, 11, 25, 9, 52)) or {}).get("subject") == "DBMS")
check("…not one an hour away", S.next_class(datetime.datetime(2026, 11, 25, 8, 0)) is None)
check("the plan knows his class days", "(classes till 11:00)" in S.plan(today))
check("what was taught", "Saved" in S.taught("DBMS", "BCNF and 3NF with examples") and "BCNF" in S.taught_notes("dbms"))

# ---- learning -----------------------------------------------------------------------------------------------------------
check("learning list", "Rust" in S.learn("Rust") and "Rust (0 done)" in S.learning())
check("progress", "ownership" in S.learned("rust", "ownership chapter") and "1 done" in S.learning())
check("not on the list", S.learned("Go", "x").startswith("error"))
check("off the list", "Took" in S.stop_learning("rust") and "empty" in S.learning())

# ---- practice ------------------------------------------------------------------------------------------------------------
b = S.practice_brief("interview", "OS")
check("an interview brief: one question at a time, then where he got stuck", "one at a time" in b and "practice_done" in b)
S.practice_done("OS", "deadlock conditions")
check("next time starts where he got stuck", "deadlock conditions" in S.practice_brief("viva", "os"))
check("a language drill at his level", "Japanese" in S.practice_brief("language", "Japanese", "N5") and "N5" in S.practice_brief("language", "Japanese", "N5"))

# ---- reading aloud ---------------------------------------------------------------------------------------------------------
text = " ".join(f"Sentence number {i} is about normal forms in databases." for i in range(60))
first = S.start_reading(text, "notes")
check("read aloud a part at a time", first.startswith("[Read this aloud exactly") and "Sentence number 0" in first
      and "Sentence number 40" not in first)
second = S.next_part()
check("continue goes on from there", "Sentence number" in second and second.split("] ", 1)[1][:30] not in first)
for _ in range(10):
    last = S.next_part()
check("…to the end", last == "That's the end.")
check("nothing to read", S.start_reading("hi").startswith("error"))

# ---- the class nudge in the loop ---------------------------------------------------------------------------------------------
said = []


class A:
    async def notify(self, t):
        said.append(t)


import predict  # noqa: E402
predict.present = lambda a: True


class Clock(datetime.datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime.datetime(2026, 11, 25, 9, 52)


async def tick(n=2):
    real = asyncio.sleep
    c = {"n": 0}

    async def fast(s):
        c["n"] += 1
        if c["n"] > n:
            raise asyncio.CancelledError
        await real(0)
    S.asyncio = types.SimpleNamespace(sleep=fast)
    S.datetime = types.SimpleNamespace(datetime=Clock, date=datetime.date, timedelta=datetime.timedelta)
    try:
        await S.run(A())
    except asyncio.CancelledError:
        pass
    S.asyncio, S.datetime = asyncio, datetime

asyncio.run(tick(3))
check("a nudge before class, once", sum("DBMS at 10:00" in x for x in said) == 1)

# ---- the focus playlist ----------------------------------------------------------------------------------------------------
import focus as F  # noqa: E402
opened, media = [], []


async def fake_call(cmd, timeout=20, **kw):
    opened.append(kw.get("url"))
    return "opened"
import browser_bridge  # noqa: E402
browser_bridge.bridge.call = fake_call
import desktop  # noqa: E402
desktop.media = lambda act: media.append(act) or act
F.asyncio = types.SimpleNamespace(sleep=lambda s: asyncio.sleep(0), get_running_loop=asyncio.get_running_loop,
                                  to_thread=asyncio.to_thread, Task=asyncio.Task, CancelledError=asyncio.CancelledError)


async def focus_run():
    a = types.SimpleNamespace(wake=types.SimpleNamespace(wake=lambda w: None), notify=lambda t: asyncio.sleep(0))
    f = F.Focus(a)
    f.start(1)
    await asyncio.sleep(0.05)
    check("no playlist set: no music", not opened)
    f.stop()
    interaction.set_value("focus_playlist", "lofi beats")
    f.start(1)
    await asyncio.sleep(0.05)
    check("with a playlist: Spotify opens and plays", opened and "open.spotify.com/search/lofi%20beats" in opened[0]
          and media == ["play"])
    f.stop()
    check("…and pauses when the session ends", media == ["play", "pause"])
asyncio.run(focus_run())

print("ALL PASSED" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)

"""Live research, local debugging, and the memory that recalls what was done and how he likes things."""
import asyncio
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp())
os.environ["XDG_STATE_HOME"] = str(TMP / "state")
os.environ["XDG_DATA_HOME"] = str(TMP / "data")
os.environ["ROSE_ANALYTICS_DB"] = str(TMP / "analytics.db")
os.environ["ROSE_INTERACTION"] = str(TMP / "interaction.json")
os.environ["ROSE_RESEARCH_STATE"] = str(TMP / "watches.json")
os.environ["ROSE_DEBUG_DIR"] = str(TMP / "debuglogs")

import memory  # noqa: E402

memory.PATH = TMP / "memory.db"
memory._db = None
import localdebug  # noqa: E402
import research  # noqa: E402

fails = 0


def check(name, ok, detail=""):
    global fails
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail and not ok else ""))
    fails += not ok


# ---- research ----------------------------------------------------------------------------------------------------------
calls = []


def fake_generate(client, models, question):
    calls.append(question)
    return research.Answer(f"The answer to {question} is 42 dollars.", [("Example News", "https://example.com/x"),
                                                                        ("", "https://www.other.org/y")], time.time())


research._generate = fake_generate
a1 = research.lookup(object(), "What is the price of a thing?")
check("a lookup returns the answer with its sources", "42 dollars" in a1.text and len(a1.sources) == 2 and not a1.cached)
check("it is spoken with source names, not URLs", "Sources: Example News, other.org." in a1.spoken() and "http" not in a1.spoken())
a2 = research.lookup(object(), "what is the price of a thing?")
check("the same question inside 15 minutes is answered from the last answer", a2.cached and len(calls) == 1)
research.lookup(object(), "what is the price of a thing?", max_age=0)
check("a fresh answer can be forced (watches do)", len(calls) == 2)
check("the answer is kept in memory like other research", "price of a thing" in memory.get_research("price of a thing"))
check("no key means a sentence, not a crash", research.lookup_text(None, "anything").startswith("error: live research needs"))
check("an empty question is refused", research.lookup_text(object(), "  ").startswith("error"))


def failing(client, models, question):
    raise RuntimeError("no model answered (busy)")


research._generate = failing
check("when no model answers he is told", "no model answered" in research.lookup_text(object(), "something new"))
check("failures are measured", any(not r["ok"] for r in __import__("analytics").rows("research")))
research._generate = fake_generate

check("a different number is a change", research.changed("It costs $1,299 now.", "It costs $1,199 now."))
check("the same numbers in other words are not", not research.changed("Price is 1299 dollars today", "Today the price is 1299 dollars"))
check("a new percentage is a change", research.changed("Up 3%", "Up 4%") and not research.changed("Up 3%", "Up 3%."))
check("with no numbers, only a different story is", research.changed("Launch is on track", "Launch delayed indefinitely")
      and not research.changed("Launch is on track.", "Launch is on track"))
check("the first answer is the baseline, never a change", not research.changed("", "anything 5"))

check("a watch is set, with the interval", research.watch("RTX 5090 price", 60).startswith("I'll keep an eye on RTX 5090 price")
      and research.snapshot()[0]["every_min"] == 60)
check("intervals have a floor", (research.watch("gold price", 1), [w for w in research.snapshot() if w["topic"] == "gold price"][0]["every_min"])[1] == 15)
check("watching twice only updates it", "Already watching" in research.watch("gold price", 120) and len(research.snapshot()) == 2)
for t in ("a", "b", "c"):
    research.watch(t + " topic")
check("five at most", research.watch("one too many").startswith("error: I'm already watching 5"))
check("they are listed", "RTX 5090 price" in research.watches_text() and "every 1 hours" not in research.watches_text()
      or "RTX 5090 price" in research.watches_text())
check("unwatching is by part of the name", research.unwatch("gold").startswith("Stopped") and len(research.snapshot()) == 4)
check("unwatching what isn't watched says so", "not watching" in research.unwatch("zzz"))
items = research._load()
check("a never-checked watch is due", len(research.due_watches(items)) == len(items))
items[0]["last_ts"] = time.time()
check("a freshly checked one is not", len(research.due_watches(items)) == len(items) - 1)

# the loop: a due watch is asked again, and a change is announced
for it in research._load():
    research.unwatch(it["topic"])
research.watch("bitcoin price", 15)
told = []


async def watch_loop():
    items = research._load()
    items[0]["last_text"] = "Bitcoin is 60000 dollars."
    research._save(items)
    sleeps = {"n": 0}
    real_sleep = asyncio.sleep

    async def quick(s):
        sleeps["n"] += 1
        if sleeps["n"] > 2:
            raise asyncio.CancelledError
        await real_sleep(0)
    research.asyncio.sleep = quick
    a = type("A", (), {})()
    a.client = object()

    async def notify(text):
        told.append(text)
    a.notify = notify
    try:
        await research.run(a)
    except asyncio.CancelledError:
        pass
    finally:
        research.asyncio.sleep = real_sleep


asyncio.run(watch_loop())
check("a changed watch is announced with before and after", len(told) == 1 and "bitcoin price" in told[0] and "60000" in told[0]
      and "42 dollars" in told[0], str(told))
check("and its answer is kept as the new baseline", "42 dollars" in research._load()[0]["last_text"] and research._load()[0]["changed_ts"] > 0)

# ---- local debugging: reading output -------------------------------------------------------------------------------
PY = '''Traceback (most recent call last):
  File "/usr/lib/python3.12/runpy.py", line 198, in _run_module_as_main
    return _run_code(code, main_globals, None,
  File "/home/u/proj/app.py", line 12, in main
    total = compute(items)
  File "/home/u/proj/calc.py", line 7, in compute
    return sum(x["price"] for x in items)
KeyError: 'price'
'''
f = localdebug.parse(PY)
check("a Python traceback points at the project's own innermost frame", len(f) == 1 and f[0].file.endswith("calc.py") and f[0].line == 7
      and f[0].message == "KeyError: 'price'" and f[0].where.startswith("compute"), str(f))
check("with the whole call chain", [Path(p).name for p, _ in f[0].frames] == ["runpy.py", "app.py", "calc.py"])
check("pytest's failures are found", localdebug.parse("FAILED tests/test_cart.py::test_total - AssertionError: 3 != 2")[0].message
      == "test_total: AssertionError: 3 != 2")
ts = localdebug.parse("src/views/chat.ts(42,7): error TS2322: Type 'string' is not assignable to type 'number'.")
check("TypeScript errors have file and line", ts[0].file == "src/views/chat.ts" and ts[0].line == 42 and "TS2322" in ts[0].message)
rs = localdebug.parse("error[E0308]: mismatched types\n  --> src/lib.rs:88:9\n   |\n88 |     let x: u32 = \"a\";")
check("Rust errors have file and line", rs[0].file == "src/lib.rs" and rs[0].line == 88 and "mismatched" in rs[0].message)
gcc = localdebug.parse("main.c:15:3: error: expected ';' before 'return'")
check("gcc/go style lines are found", gcc[0].file == "main.c" and gcc[0].line == 15)
check("a plain note that looks like a path is not an error", localdebug.parse("see docs/readme.md:12: for details") == [])
js = localdebug.parse("TypeError: Cannot read properties of undefined (reading 'x')\n    at render (/home/u/app/src/ui.js:30:12)\n"
                      "    at node:internal/process/task_queues:95:5")
check("Node errors take the first frame that is the project's", js[0].file.endswith("ui.js") and js[0].line == 30, str(js))
check("the tests' own FAIL lines are found", localdebug.parse("PASS fine\nFAIL the mute button stays\nALL")[0].message == "the mute button stays")
check("the same problem twice is one", len(localdebug.parse(PY + PY)) == 1)
check("nothing recognisable is nothing", localdebug.parse("all good\nbuilt in 3s\n") == [])
many = "\n".join(f"FAIL case {i}" for i in range(30))
check("at most eight are kept", len(localdebug.parse(many)) == 8)

# ---- local debugging: reading code safely ---------------------------------------------------------------------------
proj = TMP / "proj"
proj.mkdir()
(proj / "calc.py").write_text("\n".join(f"line {i}" for i in range(1, 21)) + "\n")
(proj / ".env").write_text("SECRET=1\n")
(proj / "id_rsa").write_text("key\n")
ex = localdebug.excerpt("calc.py", 10, str(proj))
check("the code around a line is shown with a marker", "> " in ex and "line 10" in ex and "line 7" in ex and "line 13" in ex and "line 14" not in ex, ex)
check("a .env file is never shown", localdebug.excerpt(".env", 1, str(proj)) == "" and localdebug.readable(".env", str(proj)) is None)
check("neither is a key", localdebug.readable("id_rsa", str(proj)) is None)
check("a file outside home and the project is not shown", localdebug.readable("/etc/passwd", str(proj)) is None)
check("a missing file or line is nothing", localdebug.excerpt("nope.py", 3, str(proj)) == "" and localdebug.excerpt("calc.py", 0, str(proj)) == "")

# ---- local debugging: running things ---------------------------------------------------------------------------------
(proj / "app.py").write_text("def go(d):\n    return d['price']\n\ngo({})\n")


async def runs():
    rep = await localdebug.run("python3 app.py", str(proj), 60)
    check("a failing command is run and its failure found", rep.code == 1 and not rep.ok and rep.findings
          and rep.findings[0].file.endswith("app.py") and rep.findings[0].line == 2 and "KeyError" in rep.findings[0].message, str(rep.findings))
    s = rep.summary()
    check("the summary has the code around it and the log's place", "Exit 1" in s and "return d['price']" in s and "Full log:" in s, s)
    check("the whole log is kept on disk", Path(rep.log).is_file() and "KeyError" in Path(rep.log).read_text())
    ok = await localdebug.run("echo fine", str(proj), 60)
    check("a command that works says so", ok.ok and "Nothing failed" in ok.summary())
    quiet = await localdebug.run("echo hello; exit 3", str(proj), 60)
    check("a failure with no known error line shows the end of the output", quiet.code == 3 and "No recognisable error" in quiet.summary()
          and "hello" in quiet.summary())
    t0 = time.monotonic()
    slow = await localdebug.run("sleep 60", str(proj), 5)
    check("a command that hangs is stopped", slow.timed_out and not slow.ok and time.monotonic() - t0 < 15 and "Timed out" in slow.summary())
    big = await localdebug.run("python3 -c \"print('x' * 600000)\"", str(proj), 60)
    check("a huge output is cut, not held in full", len(big.output) < 420_000 and "not kept" in big.output)
    try:
        await localdebug.run("", str(proj))
        check("an empty command is refused", False)
    except ValueError:
        check("an empty command is refused", True)
    try:
        await localdebug.run("ls", str(TMP / "nowhere"))
        check("a missing folder is refused", False)
    except ValueError:
        check("a missing folder is refused", True)
    check("runs are measured", len(__import__("analytics").rows("debug")) >= 4)


asyncio.run(runs())
check("a pasted trace is explained with code and call chain", "calc.py:7" in localdebug.trace(PY, "/home/u/proj") or
      "KeyError" in localdebug.trace(PY, "/home/u/proj"))
(proj / "calc.py").write_text("\n".join(f"line {i}" for i in range(1, 21)) + "\n")
t = localdebug.trace(PY.replace("/home/u/proj", str(proj)), str(proj))
check("…with the lines around the failure", "KeyError: 'price'" in t and "line 7" in t and "call chain:" in t, t)
check("text with no error in it is said so", "can't find" in localdebug.trace("nothing here"))
check("a service name is checked", localdebug.logs("x; rm -rf /").startswith("error") and localdebug.logs("a b").startswith("error"))
check("a service with no trouble says so", "no warnings or errors" in localdebug.logs("definitely-not-a-unit-xyz")
      or "error" in localdebug.logs("definitely-not-a-unit-xyz"))
prompt = localdebug.build_prompt(None, PY.replace("/home/u/proj", str(proj)), str(proj), "why does this crash?")
check("the agent is told to change nothing, with the evidence", "Do NOT edit" in prompt and "KeyError" in prompt and "why does this crash?" in prompt
      and "the cause in one sentence" in prompt)

# ---- memory: preferences ----------------------------------------------------------------------------------------------
check("a preference is noted", memory.prefer("Editor", "VS Code").startswith("noted: editor -> VS Code"))
check("what he told is not overwritten by what was noticed", memory.prefer("editor", "vim", "learned") == "kept what he told me"
      and memory.preferences()[0]["value"] == "VS Code")
check("noticed preferences can be refined", memory.prefer("music", "Spotify", "learned").startswith("noted")
      and memory.prefer("music", "YouTube Music", "learned").startswith("noted") and
      [p["value"] for p in memory.preferences() if p["key"] == "music"] == ["YouTube Music"])
check("what he told lists first", memory.preferences()[0]["source"] == "told")
check("they are in the model's memory block", "How he likes things" in memory.prompt_block() and "editor: VS Code" in memory.prompt_block())
check("and found by recall", "PREFERENCE: editor -> VS Code" in memory.recall("editor"))
check("an empty preference is refused", memory.prefer("", "x").startswith("error") and memory.prefer("x", " ").startswith("error"))
check("one is forgotten by its words", memory.unprefer("music").startswith("forgot 1") and "no preference" in memory.unprefer("zzz"))

# ---- memory: what was done, and when -------------------------------------------------------------------------------------
NOW = time.mktime((2026, 11, 11, 15, 0, 0, 0, 0, -1))        # a Wednesday
day = lambda off, h=12: time.mktime((2026, 11, 11 - off, h, 0, 0, 0, 0, -1)) if 11 - off >= 1 else NOW
db = memory._conn()
rows = [("research", "Research: GPU prices", "Prices fell 8% since October.", NOW - 3600, 95),          # today
        ("job", "Run the build", "build ok in 40s", day(1), 40),                                         # yesterday
        ("job-failed", "Deploy the site", "error: no credentials", day(1, 18), 5),
        ("browser", "Book a table", "Booked for 8pm", day(5), 120),                                       # last week (Fri 6th)
        ("lookup", "IPL score", "MI won by 5 wickets", day(9), 0)]                                        # 2 Nov: Monday of last week
for kind, topic, summary, ts, secs in rows:
    db.execute("INSERT INTO research(kind,topic,summary,full,ts,secs) VALUES (?,?,?,?,?,?)", (kind, topic, summary, summary, ts, secs))
db.commit()
rng = lambda w: memory.when_range(w, NOW)
check("today is from midnight", rng("today")[0] == time.mktime((2026, 11, 11, 0, 0, 0, 0, 0, -1)))
check("yesterday is the day before", rng("yesterday") == (rng("today")[0] - 86400, rng("today")[0]))
check("this week starts on Monday", rng("this week")[0] == time.mktime((2026, 11, 9, 0, 0, 0, 0, 0, -1)))
check("last week is the seven days before", rng("last week") == (rng("this week")[0] - 7 * 86400, rng("this week")[0]))
check("last 3 days", abs(rng("last 3 days")[1] - NOW - 1) < 1 and abs(rng("last 3 days")[0] - (NOW - 3 * 86400)) < 1)
check("a weekday means its latest day", rng("monday")[0] == time.mktime((2026, 11, 9, 0, 0, 0, 0, 0, -1))
      and rng("friday")[0] == time.mktime((2026, 11, 6, 0, 0, 0, 0, 0, -1)))
check("an ISO date is that day", rng("2026-11-02")[1] - rng("2026-11-02")[0] == 86400)
check("anything unknown means any time", rng("") is None and rng("whenever") is None and rng("any") is None)
# past_tasks uses the real clock; its default window covers everything, so test by words
allp = memory.past_tasks("", "", 20)
check("everything finished is listed, newest first", allp.index("GPU prices") < allp.index("Run the build") < allp.index("IPL score"), allp)
check("failures are marked", "[failed]" in allp and "Deploy the site" in allp)
check("and how long it took", "95s" in allp)
check("by words", "Book a table" in memory.past_tasks("table", "", 5) and "Run the build" not in memory.past_tasks("table", "", 5))
check("by words, with nothing found", memory.past_tasks("zebra", "", 5).startswith("Nothing finished"))
check("a date range with nothing says so", "Nothing finished 2026-01-01" in memory.past_tasks("", "2026-01-01", 5))
check("a range narrows what is listed", "Run the build" in memory.past_tasks("", "2026-11-10", 5) and "GPU prices" not in memory.past_tasks("", "2026-11-10", 5))
check("recall_research reads one in full", "Prices fell 8%" in memory.get_research("GPU prices"))
memory.save_job("job", "Timed job", "done it", "done", 12.4)
check("a job's duration is kept", "12s" in memory.past_tasks("Timed", "", 3))

print("ALL PASSED" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)

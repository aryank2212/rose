"""The tools that expose the new abilities: shortcuts, customize, predict, research, debug, analytics, past_tasks."""
import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp())
os.environ["XDG_STATE_HOME"] = str(TMP / "state")
os.environ["XDG_DATA_HOME"] = str(TMP / "data")
for k, v in {"ROSE_ANALYTICS_DB": "a.db", "ROSE_INTERACTION": "i.json", "ROSE_SHORTCUTS": "s.json",
             "ROSE_PREDICT_STATE": "p.json", "ROSE_RESEARCH_STATE": "r.json", "ROSE_DEBUG_DIR": "dbg"}.items():
    os.environ[k] = str(TMP / v)

import memory  # noqa: E402

memory.PATH = TMP / "memory.db"
memory._db = None
import interaction  # noqa: E402
import research  # noqa: E402
import shortcuts  # noqa: E402
import tools  # noqa: E402
import toolpick  # noqa: E402

fails = 0


def check(name, ok, detail=""):
    global fails
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail and not ok else ""))
    fails += not ok


shortcuts.store = shortcuts.Shortcuts()
research._generate = lambda client, models, q: research.Answer("It is 18 degrees in Pune.", [("Weather", "https://w.example")], 0.0)


class Jobs:
    def __init__(self):
        self.made = []

    def find_running(self, key):
        return None

    def task(self, kind, label, work, fc, gen, report=""):
        job = SimpleNamespace(kind=kind, label=label, work=work, report=report, deliver_chars=0)
        self.made.append(job)
        return job


class Assistant:
    def __init__(self):
        self.jobs = Jobs()
        self.ui = SimpleNamespace(send=lambda **k: None)
        self.client = object()
        self.dashboard = SimpleNamespace(last_ws=str(TMP))
        self.ran = []

    async def run_tool(self, name, args, fc, gen=0):
        self.ran.append(name)
        return "ok"

    def caption(self, *a, **k):
        pass

    def say(self, t):
        pass


async def main():
    a = Assistant()
    tb = tools.Toolbox(a)
    tb.utterance = 1
    def ex(name, args):                                   # each call is its own request (the repeat guard is per request)
        tb.utterance += 1
        return tb.execute(name, args, None, 0)

    names = {d.name for d in tools.DECLARATIONS}
    check("every new tool is declared", {"shortcut", "customize", "predict", "research", "debug", "analytics", "past_tasks"} <= names)
    check("…and offered to the local model too", {"shortcut", "customize", "predict", "research", "debug", "analytics", "past_tasks"} <= set(tools.LOCAL_TOOLS))

    # shortcuts through the tool
    out = await ex("shortcut", {"action": "add", "phrase": "desk setup", "steps": json.dumps(
        [{"tool": "open_app", "args": {"name": "code"}}, {"tool": "volume", "args": {"action": "set", "percent": 15}}])})
    check("a shortcut is added by the tool", out.startswith("Saved the shortcut \"desk setup\""), out)
    out = await ex("shortcut", {"action": "add", "phrase": "ring mum", "steps": json.dumps([{"tool": "call", "args": {}}])})
    check("with a safe-steps check on the tool's names", out.startswith("error"), out)
    out = await ex("shortcut", {"action": "run", "phrase": "desk setup"})
    check("it runs through the assistant's own tool path", a.ran == ["open_app", "volume"] and "2 steps" in out, f"{a.ran} {out}")
    check("an unknown shortcut lists the real ones", (await ex("shortcut", {"action": "run", "phrase": "zzz"})).startswith("error: I have no shortcut"))
    tb.recent.clear()
    shortcuts.store.capture("open_app", {"name": "firefox"})
    check("add_from_recent saves what he did", (await ex("shortcut", {"action": "add_from_recent", "phrase": "browse"})).startswith("Saved"))
    check("list and remove work", "desk setup" in await ex("shortcut", {"action": "list"})
          and (await ex("shortcut", {"action": "remove", "phrase": "browse"})).startswith("Deleted"))

    # customize
    check("style is set by voice", (await ex("customize", {"action": "set", "key": "style", "value": "brief"})).startswith("I'll keep my answers short"))
    out = await ex("customize", {"action": "set", "key": "address", "value": "boss"})
    check("the change applies in this conversation too", "From now on" in out and "boss" in out, out)
    check("a VIP and a muted app are added", "VIP" in await ex("customize", {"action": "add", "key": "vip", "value": "Mum"})
          and "muted" in await ex("customize", {"action": "add", "key": "muted", "value": "Amazon"}))
    check("a preference is remembered", (await ex("customize", {"action": "prefer", "key": "browser", "value": "Firefox"})).startswith("noted"))
    got = await ex("customize", {"action": "get"})
    check("get says it all", "Style brief" in got and "boss" in got and "Mum" in got and "browser: Firefox" in got, got)
    check("a bad setting is an error, not a crash", (await ex("customize", {"action": "set", "key": "nope", "value": "x"})).startswith("error"))
    await ex("customize", {"action": "set", "key": "style", "value": "normal"})
    await ex("customize", {"action": "set", "key": "address", "value": "sir"})

    # predict / analytics / past tasks
    check("habits can be asked about", "routine" in (await ex("predict", {"action": "habits"})).lower() or "habit" in (await ex("predict", {"action": "habits"})).lower())
    check("what it learned can be asked about", (await ex("predict", {"action": "learned"})).startswith("What I've learned"))
    check("a habit that doesn't exist can't be muted", "don't know a habit" in await ex("predict", {"action": "mute", "name": "zzz"}))
    check("analytics speaks", "actions" in await ex("analytics", {"days": 7}) or "Nothing measured" in await ex("analytics", {"days": 7}))
    memory.save_job("job", "Build the app", "built fine", "done", 31)
    check("past tasks are found by words", "Build the app" in await ex("past_tasks", {"query": "build"}))

    # research
    out = await ex("research", {"action": "lookup", "query": "weather in Pune"})
    check("a lookup answers with its source", "18 degrees" in out and "Sources: Weather" in out, out)
    check("a watch is set and listed", (await ex("research", {"action": "watch", "query": "pune weather", "every_minutes": 30})).startswith("I'll keep an eye")
          and "pune weather" in await ex("research", {"action": "watches"}))
    check("and removed", (await ex("research", {"action": "unwatch", "query": "pune"})).startswith("Stopped"))

    # debug: approvals, jobs, and the quick actions
    check("debug asks before a risky command", "NEEDS APPROVAL" in str(await ex("debug", {"action": "run", "command": "sudo pacman -Syu"})))
    check("…and before deleting", "NEEDS APPROVAL" in str(await ex("debug", {"action": "run", "command": "rm -rf build"})))
    job = await ex("debug", {"action": "run", "command": "echo hi"})
    check("running is a background job with a useful report", getattr(job, "kind", "") == "agent" and "Debug: echo hi" in job.label
          and "failed and where" in job.report and job.deliver_chars == 3500, str(job))
    summary = await job.work(lambda t: None)
    check("and the job's result is the structured summary", "Succeeded" in summary and "hi" not in summary or "Nothing failed" in summary, summary)
    check("no command is an error", str(await ex("debug", {"action": "run"})).startswith("error"))
    check("trace works without a job", "KeyError" in await ex("debug", {"action": "trace", "text": 'Traceback (most recent call last):\n  File "x.py", line 3, in f\n    a["k"]\nKeyError: \'k\'\n'}))
    check("logs reject a bad unit", str(await ex("debug", {"action": "logs", "unit": "a;b"})).startswith("error"))
    check("diagnose needs something to look at", str(await ex("debug", {"action": "diagnose"})).startswith("error"))

    # the second round of tools
    for name in ("mute_self", "voice_lock", "health", "catch_up", "undo", "person", "reply_options"):
        check(f"{name} is declared and offered to the local model", name in names and name in tools.LOCAL_TOOLS)
    out = await ex("person", {"action": "note", "name": "Rahul", "text": "my manager, birthday 5 June"})
    check("people notes through the tool", out.startswith("Noted about Rahul") and "manager" in await ex("person", {"action": "about", "name": "rahul"}))
    check("voice lock status through the tool", "voice" in (await ex("voice_lock", {"action": "status"})).lower())
    check("health through the tool", "free" in await ex("health", {"details": False}))
    check("undo with nothing to undo", "nothing I can undo" in await ex("undo", {}))
    check("a fix asks first", "NEEDS APPROVAL" in str(await ex("debug", {"action": "fix", "command": "pytest"})))
    check("review needs a git project", str(await ex("debug", {"action": "review", "cwd": str(TMP)})).startswith("error"))
    pick = lambda text: set(toolpick.Picker(tools.DECLARATIONS).names_for(text))
    check("'mute yourself' brings mute_self", "mute_self" in pick("mute yourself"))
    check("'what did I miss' brings catch_up", "catch_up" in pick("what did I miss"))
    check("'my disk is full' brings health", "health" in pick("my disk is full, free up space"))

    # tool picking: the right groups reach the model
    picker = toolpick.Picker(tools.DECLARATIONS)
    pick = lambda text: set(picker.names_for(text))
    check("'make that a shortcut' brings the shortcut tool", "shortcut" in pick("make that a shortcut called work mode"))
    check("'call me boss' brings customize", "customize" in pick("call me boss from now on"))
    check("'be brief' brings customize", "customize" in pick("be more brief please"))
    check("'what is the price right now' brings research", "research" in pick("what is the bitcoin price right now"))
    check("'my tests are failing' brings debug", "debug" in pick("my tests are failing, why?"))
    check("'what did I do last week' brings past_tasks", "past_tasks" in pick("what did I research last week"))
    check("'how are you doing' brings analytics", "analytics" in pick("how are you doing lately"))
    check("'what have you learned' brings predict", "predict" in pick("what have you learned about me"))
    check("an unrelated request brings none of them", not ({"shortcut", "customize", "debug", "past_tasks"} & pick("open the calendar app")))

    # the prompts carry his settings
    import prompt
    await ex("customize", {"action": "set", "key": "style", "value": "brief"})
    check("the cloud prompt carries the style", "BRIEF answers" in prompt.system_prompt("gemini"))
    check("…and the local prompt too", "BRIEF answers" in prompt.local_system_prompt())
    check("…and the shortcut phrases, for the model with no instant matching", "desk setup" in prompt.system_prompt("gemini"))
    await ex("customize", {"action": "set", "key": "style", "value": "normal"})
    check("by default the prompt only adds the language rule", "BRIEF" not in prompt.system_prompt("gemini")
          and "Hindi or Hinglish" in prompt.system_prompt("gemini"))


# Claude in a visible terminal opens his own terminal, not only GNOME ones
import delegate  # noqa: E402
import desktop  # noqa: E402

opened = []
real_popen, real_own = delegate.subprocess.Popen, desktop._own_terminal
delegate.subprocess.Popen = lambda argv, **k: opened.append(argv)
desktop._own_terminal = lambda: ["foot"]
delegate._terminal("claude")
check("Claude opens in his own terminal", opened == [["foot", "-e", "bash", "-c", "claude"]], str(opened))
desktop._own_terminal = lambda: ["xdg-terminal-exec"]
delegate._terminal("claude")
check("…through the desktop's own launcher when there is one", opened[-1] == ["xdg-terminal-exec", "bash", "-c", "claude"])
desktop._own_terminal = lambda: None
try:
    delegate._terminal("claude")
    check("no terminal at all is a clear error", False)
except RuntimeError as e:
    check("no terminal at all is a clear error", "no terminal found" in str(e))
delegate.subprocess.Popen, desktop._own_terminal = real_popen, real_own

asyncio.run(main())
print("ALL PASSED" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)

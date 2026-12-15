"""Snippets and clips (snippets.py), editing voice shortcuts by voice, tools ROSE writes (usertools.py, the model
faked) and projects with tasks and steps (projects.py). Throw-away files only."""
import datetime
import json
import os
import sys
import tempfile
from pathlib import Path

T = tempfile.mkdtemp()
for k, v in {"ROSE_SNIPPETS": "snippets.json", "ROSE_USERTOOLS": "tools", "ROSE_PROJECTS": "projects.json",
             "ROSE_SHORTCUTS": "shortcuts.json", "ROSE_MEMORY_DB": "memory.db", "ROSE_INTERACTION": "i.json"}.items():
    os.environ[k] = f"{T}/{v}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import memory  # noqa: E402
import projects as P  # noqa: E402
import shortcuts  # noqa: E402
import snippets as SN  # noqa: E402
import usertools as U  # noqa: E402

fails = 0


def check(name, ok):
    global fails
    print(("PASS " if ok else "FAIL ") + name)
    fails += not ok


# ---- snippets --------------------------------------------------------------------------------------------------
check("a snippet by voice", "Saved the snippet \"my bio\"" in SN.save("my bio", "CSE student at DCE, building RedClove."))
check("found without 'my'", SN.get("bio").startswith("CSE student"))
check("secrets are never kept", all(SN.save("x", t).startswith("error") for t in
      ("my password is hunter2", "card 4111 1111 1111 1111", "aadhaar 123412341234", "sk-ant-api03-abcdefghijkl")))
check("an empty one is refused", SN.save("", "x").startswith("error") and SN.save("y", " ").startswith("error"))
typed = []
import dictate  # noqa: E402
dictate.type_text = lambda text: typed.append(text) or "typed"
check("typed into the box he's in", SN.insert("bio") == "Typed \"my bio\"." and typed == ["CSE student at DCE, building RedClove."])
dictate.type_text = lambda text: "copied"
check("…or copied when it can't type", "Ctrl+V" in SN.insert("bio"))
with memory._lock:
    memory._conn().execute("INSERT INTO turns(role,text,ts) VALUES ('assistant', 'RedClove builds AI automations for small shops.', 1)")
    memory._conn().execute("INSERT INTO turns(role,text,ts) VALUES ('user', 'clip that as pitch line', 2)")
    memory._conn().commit()
check("clip what ROSE just said", "pitch line" in SN.clip("you", "pitch line") and "small shops" in SN.get("pitch line"))
check("…not the 'clip that' itself", "clip that" not in SN.get("pitch line"))
check("found by words", "pitch line" in SN.search("automations shops"))
check("listed, and in the instructions", "my bio" in SN.listing() and "HIS SNIPPETS" in SN.prompt_block())
check("removed", "Removed" in SN.remove("bio") and SN.get("bio").startswith("error"))

# ---- voice shortcuts, edited mid-conversation -------------------------------------------------------------------
store = shortcuts.store
known = {"open_app", "focus", "media", "say"}
store.add("work mode", [{"tool": "open_app", "args": {"name": "code"}}, {"tool": "focus", "args": {"action": "start", "minutes": 50}}],
          known=known)
check("its steps read back", "1. " in store.show("work mode") and "2. " in store.show("work mode"))
out = store.edit("work mode", [{"tool": "media", "args": {"action": "play"}}], 0, known)
check("a step added", out.startswith("Changed") and len(store.data["shortcuts"]["work mode"]["steps"]) == 3)
store.edit("work mode", None, 1, known)
check("a step dropped, the rest kept", [x.get("tool") for x in store.data["shortcuts"]["work mode"]["steps"]] == ["focus", "media"])
check("a bad step number", store.edit("work mode", None, 9, known).startswith("error"))
check("renamed", "deep work" in store.rename("work mode", "deep work") and "deep work" in store.data["shortcuts"])
check("…and the old name is gone", "don't have" in store.show("work mode"))

# ---- tools ROSE writes -------------------------------------------------------------------------------------------
CODE = '''import json, sys
a = json.load(sys.stdin)
n = int(a.get("n", 3))
print(("would count " if a.get("dry_run") else "counted ") + str(n))
'''
U._ask_model = lambda client, models, prompt: {"name": "counter", "summary": "Counts to n.", "params": {"n": "how far"},
                                               "test_args": {"n": 2, "dry_run": True}, "code": CODE}
out = U.create(None, [], "a tool that counts to a number")
check("a tool is drafted and he's asked first", "Drafted the tool \"counter\"" in out and "approves" in out)
check("…it can't run before he approves", U.run("counter", {"n": 5}).startswith("error") and "approved" in U.run("counter"))
check("approve test-runs it (a dry run)", "would count 2" in U.approve("counter"))
check("then it runs by name", U.run("counter", {"n": 5}) == "counted 5")
check("its details", "Counts to n" in U.show("counter") and "ready" in U.listing() and "counter" in U.prompt_block())
for bad, why in (("import os\nos.remove('x')", "deletes"), ("import subprocess\nsubprocess.run(['sudo','ls'])", "sudo"),
                 ("open('/home/ak/.ssh/id_ed25519').read()", "keys"), ("import shutil\nshutil.rmtree('/tmp/x')", "deletes"),
                 ("x = (", "parse")):
    check(f"refused: {why}", why in U.check_code(bad))
U._ask_model = lambda client, models, prompt: {"name": "wipe", "summary": "x", "code": "import shutil\nshutil.rmtree('/')"}
check("a dangerous tool is never saved", U.create(None, [], "delete everything in my home").startswith("error")
      and "wipe" not in U.listing())
(U.DIR / "counter.py").write_text(CODE + "\nimport os\nos.remove('/tmp/x')\n")
check("edited by hand to delete things: refused at run time", U.run("counter", {"n": 1}).startswith("error: refused"))
U._ask_model = lambda client, models, prompt: {"name": "counter", "summary": "Counts to n twice.", "code": CODE, "test_args": {}}
check("a change goes back to draft", "Drafted" in U.change(None, [], "counter", "count twice") and "draft" in U.show("counter"))
check("removed (kept aside, not deleted)", "Removed" in U.remove("counter") and (U.DIR / ".counter.py.removed").exists())
slow = '''import time\ntime.sleep(5)\n'''
U._ask_model = lambda client, models, prompt: {"name": "sleepy", "summary": "s", "code": slow}
U.create(None, [], "a tool that waits a bit")
ok, out = U._exec("sleepy", {}, timeout=1)
check("a tool that runs too long is stopped", not ok and "stopped" in out)

# ---- projects ---------------------------------------------------------------------------------------------------------
today = datetime.date(2026, 11, 25)
check("dates by voice", P.parse_due("friday", today) == "2026-11-27" and P.parse_due("tomorrow", today) == "2026-11-26"
      and P.parse_due("in 3 days", today) == "2026-11-28" and P.parse_due("2 Dec", today) == "2026-12-02"
      and P.parse_due("someday", today) == "")
check("a project", "Started" in P.project("RedClove launch", "first paying client"))
check("a task with steps", "in 3 steps" in P.add_task("redclove", "pricing page", "", "design, copy, build"))
P.add_task("RedClove launch", "demo video", "2020-01-01")
check("a bad date is refused", P.add_task("RedClove launch", "x", "someday").startswith("error"))
check("no such project", P.add_task("nope", "x").startswith("error"))
out = P.set_status("", "copy", "done")
check("a step done, from any project", "step \"copy\" of pricing page" in out and "1/4" in out)
P.set_status("RedClove launch", "design")
P.set_status("RedClove launch", "build")
check("all steps done: the task is done", "pricing page (done" in P.show("RedClove launch"))
check("progress and what's next", "3/4 done (75%)" in P.show("redclove") and "Next: demo video" in P.show("redclove"))
check("overdue tasks reach the morning briefing", P.due(today) == ["demo video (RedClove launch, overdue)"])
check("closing keeps it, out of the list", "Closed" in P.remove("RedClove launch") and "RedClove" not in P.show())

print("ALL PASSED" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)

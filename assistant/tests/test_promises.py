"""Promises in his chats (promises.py): which lines count, who they were for, and the reminder the next morning."""
import asyncio
import datetime
import os
import sys
import tempfile
import time
from pathlib import Path

T = tempfile.mkdtemp()
os.environ["ROSE_PROMISES"] = T + "/promises.json"
os.environ["ROSE_INTERACTION"] = T + "/interaction.json"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import promises as P  # noqa: E402

fails = 0


def check(name, ok):
    global fails
    print(("PASS " if ok else "FAIL ") + name)
    fails += not ok


for line in ("kal bhejta hu", "kal de dunga notes", "raat ko call karungi", "baad me batata hu", "I'll send it tomorrow"):
    check(f"a promise: {line!r}", P.find(line))
for line in ("abhi bhejta hu ruk", "kal aayega?", "nahi kal nahi ho payega", "haan bhai", "kal milte hai", "I won't do it tomorrow"):
    check(f"not one: {line!r}", not P.find(line))

yesterday = time.time() - 86400
check("only the promising lines are kept", P.seen("Rahul", ["haan", "kal notes bhejta hu", "ok"], yesterday) == 1)
check("…once", P.seen("Rahul", ["kal notes bhejta hu"], yesterday) == 0)
P.seen("Sara", ["shaam ko call karunga"])                      # today: not due until tomorrow
check("listed with who it was for", "Rahul" in P.listing() and "kal notes bhejta hu" in P.listing())
at10 = datetime.datetime.now().replace(hour=11, minute=0)
due = P.due(at10)
check("due the next morning: yesterday's, not today's", [r["who"] for r in due] == ["Rahul"])
check("not before his morning time", P.due(at10.replace(hour=5)) == [])

said = []


class A:
    async def notify(self, text):
        said.append(text)


import predict  # noqa: E402
predict.present = lambda a: True
P.due = lambda now: [r for r in P.open_rows() if not r.get("told") and r["ts"] < time.time() - 3600]


async def tick():
    import types
    real_sleep = asyncio.sleep
    calls = {"n": 0}

    async def fast(s):
        calls["n"] += 1
        if calls["n"] > 2:
            raise asyncio.CancelledError
        await real_sleep(0)
    P.asyncio = types.SimpleNamespace(sleep=fast, to_thread=asyncio.to_thread)
    try:
        await P.run(A())
    except asyncio.CancelledError:
        pass
    P.asyncio = asyncio

asyncio.run(tick())
check("he is reminded, with who and what", said and "Rahul" in said[0] and "kal notes bhejta hu" in said[0])
said.clear()
asyncio.run(tick())
check("only once", not said)
check("done clears it", "Cleared 1" in P.done("rahul") and "Rahul" not in P.listing())
check("a bad match is refused", P.done("nobody").startswith("error"))

print("ALL PASSED" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)

"""The notch's Frame while ROSE drives the browser: acting commands say so once, reading ones never do, and it lets
go after a quiet spell. Run: .venv/bin/python tests/test_browser_control.py"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import browser_bridge as bb  # noqa: E402


async def main() -> int:
    b = bb.Bridge()
    events = []
    b.on_control = lambda active, detail="": events.append((active, detail))
    bb.CONTROL_QUIET_S = 0.3

    async def fake_call_body():            # call() would wait for a Chrome that is not here; only _acting matters
        return None

    ok = True

    def check(name, cond):
        nonlocal ok
        print(("PASS " if cond else "FAIL ") + name)
        ok = ok and cond

    b._acting("read")
    b._acting("tabs")
    check("reading the page is not control", events == [])
    b._acting("click")
    b._acting("type")
    check("acting says so once, with what it is doing", events == [(True, bb.ACTING["click"])])
    await asyncio.sleep(0.15)
    b._acting("fill")
    await asyncio.sleep(0.2)
    check("each action keeps it going", events == [(True, bb.ACTING["click"])])
    await asyncio.sleep(0.25)
    check("it lets go after a quiet spell", events[-1] == (False, "") and len(events) == 2)
    b._acting("open")
    check("and can start again", events[-1] == (True, bb.ACTING["open"]))
    b._control_off.cancel()
    print("ALL PASSED" if ok else "FAILED")
    return 0 if ok else 1


sys.exit(asyncio.run(main()))

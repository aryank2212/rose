"""The link to the extension survives the extension's restarts: a read is asked again once it is back, a click that may have
happened is not, and a copy of the extension whose files differ from the folder (same version) is asked to reload once.
Run: .venv/bin/python tests/test_bridge_resilience.py"""
import asyncio
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config  # noqa: E402

config.BRIDGE_PORT = 8797
import websockets  # noqa: E402
import browser_bridge as bb  # noqa: E402

fails = 0


def check(name, ok):
    global fails
    print(("PASS " if ok else "FAIL ") + name)
    fails += not ok


def connect():
    return websockets.connect(f"ws://127.0.0.1:{config.BRIDGE_PORT}", origin=bb.ORIGIN)


async def main():
    bb.SEEN = Path(tempfile.mkdtemp()) / "seen.txt"
    bb.SELF_RELOAD_WAIT_S = 0.2
    await bb.bridge.start()
    want, ver = bb.disk_build(), bb.wanted_version()
    check("the folder has a fingerprint", len(want) == 16)

    # a copy whose files differ (same version number) is asked to reload, once
    got = []
    async with connect() as ws:
        await ws.send(json.dumps({"hello": "rose-hands", "version": ver, "build": "0" * 16}))
        try:
            got.append(json.loads(await asyncio.wait_for(ws.recv(), 1.0)))
        except asyncio.TimeoutError:
            pass
    check("same version, other files: asked to reload itself", got and got[0].get("cmd") == "self_reload")
    async with connect() as ws:
        await ws.send(json.dumps({"hello": "rose-hands", "version": ver, "build": "0" * 16}))
        try:
            again = await asyncio.wait_for(ws.recv(), 0.5)
        except asyncio.TimeoutError:
            again = None
    check("and not again when it comes back unchanged", again is None)
    async with connect() as ws:
        await ws.send(json.dumps({"hello": "rose-hands", "version": ver, "build": want}))
        try:
            quiet = await asyncio.wait_for(ws.recv(), 0.5)
        except asyncio.TimeoutError:
            quiet = None
    check("the right files: left alone", quiet is None)

    # a read dropped by a restart is asked again after reconnecting
    seen = []

    async def flaky():
        async with connect() as ws:
            await ws.send(json.dumps({"hello": "rose-hands", "version": ver, "build": want}))
            m = json.loads(await ws.recv())
            seen.append(("first", m["cmd"]))
        await asyncio.sleep(0.3)                                  # the worker restarts
        async with connect() as ws:
            await ws.send(json.dumps({"hello": "rose-hands", "version": ver, "build": want}))
            m = json.loads(await ws.recv())
            seen.append(("second", m["cmd"]))
            await ws.send(json.dumps({"id": m["id"], "ok": True, "result": "the page text"}))
            await asyncio.sleep(0.2)

    t = asyncio.create_task(flaky())
    await asyncio.sleep(0.2)
    out = await bb.bridge.call("read", timeout=5)
    await t
    check("a read is asked again once the extension is back", out == "the page text" and [s[0] for s in seen] == ["first", "second"])

    # a click that may have happened is not repeated
    seen.clear()

    async def flaky_click():
        async with connect() as ws:
            await ws.send(json.dumps({"hello": "rose-hands", "version": ver, "build": want}))
            m = json.loads(await ws.recv())
            seen.append(m["cmd"])
        await asyncio.sleep(0.3)
        async with connect() as ws:
            await ws.send(json.dumps({"hello": "rose-hands", "version": ver, "build": want}))
            try:
                seen.append(json.loads(await asyncio.wait_for(ws.recv(), 1.0))["cmd"])
            except asyncio.TimeoutError:
                pass

    t = asyncio.create_task(flaky_click())
    await asyncio.sleep(0.2)
    out = await bb.bridge.call("click", timeout=5, text="Send")
    await t
    check("a click is not repeated (it may already have happened)", out.startswith("error") and seen == ["click"])

    # a short outage: the wait is long enough to cover the extension's 30 s alarm
    import inspect
    check("the wait for a sleeping extension covers its alarm", inspect.signature(bb.Bridge.ensure_connected).parameters["wait"].default >= 32)
    print("ALL PASSED" if not fails else f"{fails} FAILED")
    return 1 if fails else 0


sys.exit(asyncio.run(main()))

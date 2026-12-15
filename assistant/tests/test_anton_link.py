"""Reaching Anton: several addresses tried in order (home network first, Tailscale when away), the answering one
remembered, a key file offered, and Hermes Agent's sign-in error explained. No real SSH."""
import asyncio
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config  # noqa: E402
import machines  # noqa: E402

fails = 0


def check(name, ok):
    global fails
    print(("PASS " if ok else "FAIL ") + name)
    fails += not ok


config.MACHINES = {"anton": "ak@192.168.1.44|ak@100.77.54.107", "box": "me@box"}
key = Path(tempfile.mkdtemp()) / "anton_key"
key.write_text("x")
config.SSH_KEYS = [str(key), "/nope/missing"]
check("both addresses, in order", machines.hosts("anton") == ["ak@192.168.1.44", "ak@100.77.54.107"])
check("only key files that exist are offered", machines.key_opts() == ["-i", str(key)])
tried = []
check("at home: the home address", machines.target("anton", lambda h: tried.append(h) or h.endswith(".44")) == "ak@192.168.1.44")
check("…remembered (no second probe)", machines.target("anton", lambda h: tried.append(h) or False) == "ak@192.168.1.44"
      and tried == ["ak@192.168.1.44"])
machines._reach.clear()
check("away: Tailscale", machines.target("anton", lambda h: h.startswith("ak@100.")) == "ak@100.77.54.107")
machines._reach.clear()
check("nothing answers: the first, so the error says why", machines.target("anton", lambda h: False) == "ak@192.168.1.44")
check("one address: no probing", machines.target("box", lambda h: 1 / 0) == "me@box")
machines._reach["anton"] = ("ak@192.168.1.44", __import__("time").monotonic())
argv = machines.ssh_argv("anton", "uptime")
check("ssh gets the key and the address", argv[:1] == ["ssh"] and "-i" in argv and str(key) in argv and "ak@192.168.1.44" in argv)

import anton_bridge  # noqa: E402
import cli_adapter  # noqa: E402


async def fake(prompt, agent, machine="", timeout=0, retries=0):
    return type("R", (), {"ok": False, "error": "exit 1: hermes -z: agent failed: No access token found for Nous Portal login.",
                          "output": ""})()
cli_adapter.run_task = fake
out = asyncio.run(anton_bridge.talk_to_anton("hi"))
check("Hermes signed out: he's told how to sign in", "hermes login" in out and "192.168.1.44" in out)

print("ALL PASSED" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)

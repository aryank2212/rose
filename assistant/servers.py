"""Your other machines (Anton) on Rose Notch: when one is unreachable or its services fail, a live activity says so,
with what is wrong; it clears itself when things are well again. Quiet while everything is fine."""
import asyncio
import logging
import re
import time

import config

log = logging.getLogger("rose.servers")
LOOP_S = 120
_state = {"last": {}}


def judge(health: str) -> tuple[str, str]:
    """('ok' | 'warn' | 'down', short detail) from the homelab bridge's health line."""
    h = (health or "").lower()
    if not h or h.startswith("error") or "unreachable" in h or "timed out" in h or "refused" in h:
        return "down", (health or "no answer")[:100]
    failed = re.findall(r"(\w[\w.-]*)\s*(?:is\s*)?(?:failed|down|inactive|crashed|unhealthy)", h)
    if failed:
        return "warn", "not running: " + ", ".join(dict.fromkeys(failed[:5]))
    return "ok", health[:100]


async def run(a):
    await asyncio.sleep(100)
    while True:
        try:
            if config.ANTON_HOST:
                from anton_bridge import bridge
                try:
                    health = await asyncio.wait_for(bridge.health(), 20)
                except Exception as e:                               # noqa: BLE001
                    health = f"error: {e}"
                state, detail = judge(str(health))
                prev = _state["last"].get("anton")
                _state["last"]["anton"] = state
                notch = getattr(a, "notch", None)
                if notch is not None and (state != "ok" or prev not in (None, "ok")):
                    notch.live("machine", id="anton", name="Anton", state=state, detail=detail, at=time.time())
                if state != "ok" and prev in (None, "ok"):
                    log.info("Anton is %s: %s", state, detail)
        except Exception as e:                                       # noqa: BLE001
            log.warning("server watch: %s", str(e)[:120])
        await asyncio.sleep(LOOP_S)

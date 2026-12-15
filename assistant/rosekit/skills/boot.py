"""Boot sequence: when Rose starts she says "All systems online" and a short
roll call (voice, skills that didn't load, the homelab, today's reminders,
the next mission). Only quick checks, about four seconds at most.
Turn it off with [hud] boot_sequence = false."""

from __future__ import annotations

import asyncio
import time
from datetime import datetime
from typing import Any, Callable

from ..core.skills import Skill
from ..core.tools import tool
from ._hud_core import build_roll_call, reminders_today, speak_aside

BUDGET = 4.0  # seconds for all the checks together


def voice_ok(ctx) -> bool:  # noqa: ANN001
    """Is the voice on? Inside Rose 1.x her own voice state answers (extras["voice_ok"]); the first Rose's
    voice loop counted when it was running."""
    probe = ctx.extras.get("voice_ok")
    if callable(probe):
        try:
            return bool(probe())
        except Exception:  # noqa: BLE001
            return False
    return ctx.extras.get("voice_loop") is not None


class Boot(Skill):
    name = "boot"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self._off: Callable[[], None] | None = None

    async def start(self) -> None:
        self._off = self.ctx.bus.on("rose.started", self._on_started)

    async def stop(self) -> None:
        if self._off:
            self._off()

    async def _on_started(self, _event) -> None:  # noqa: ANN001
        if self.ctx.settings.get("hud", "boot_sequence"):
            self.ctx.task(self.announce())  # don't hold up the other start-up handlers

    async def announce(self) -> None:
        # Spoken at start-up: a homelab that isn't answering is left out (the homelab skill shows it on the
        # screen once); asking for the roll call later still says it.
        line = await self.roll_call(startup=True)
        await speak_aside(self.ctx, line)

    async def _homelab(self, sm: Any, budget: float) -> bool | None:
        hl = sm.skills.get("homelab") if sm else None
        if hl is None or not self.ctx.settings.get("homelab", "host") or budget <= 0.2:
            return None
        try:
            code, _ = await asyncio.wait_for(hl.ssh("true", timeout=max(0.5, budget - 0.2)), budget)
        except Exception:  # noqa: BLE001 - a timeout or a missing ssh both mean "not answering"
            return False
        return code == 0

    async def roll_call(self, startup: bool = False) -> str:
        started = time.monotonic()
        sm = self.ctx.extras.get("skill_manager")
        failed = sm.failed if sm is not None else (self.ctx.extras.get("skills_failed") or {})
        basics = sm.skills.get("basics") if sm is not None else None
        missions_fn = self.ctx.extras.get("missions")
        mission = None
        if callable(missions_fn):
            try:
                up = list(missions_fn())
                mission = up[0] if up else None
            except Exception:  # noqa: BLE001
                mission = None
        homelab = await self._homelab(sm, BUDGET - (time.monotonic() - started))
        return build_roll_call(
            owner=self.ctx.owner,
            voice_ok=voice_ok(self.ctx),
            failed=len(failed),
            homelab=None if startup and homelab is False else homelab,
            host=self.ctx.settings.get("homelab", "host"),
            reminders_today=reminders_today(getattr(basics, "items", []) or [], datetime.now()),
            mission=mission,
        )

    @tool("boot_sequence", "Replay Rose's start-up roll call: all systems online, voice, homelab, reminders "
                           "today and the next mission.")
    async def boot_sequence(self) -> str:
        return await self.roll_call()

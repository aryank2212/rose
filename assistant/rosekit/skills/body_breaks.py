"""Body breaks: eyes, water and posture while you work.

While you're working (a focus session is on, or you've been using the
computer with no long gap), Rose reminds you to rest your eyes every 20
minutes (look about 20 feet away for 20 seconds: the 20-20-20 rule), to
drink water every hour and to sit up and stretch every 45 minutes. A gap
away from the computer counts as a break and resets the clocks.

Never in quiet hours (breaks.quiet, 23:00-08:00 by default), never while a
call is being recorded, never while Rose is speaking. "I drank water" logs
a glass. The scheduler is a pure class driven by a clock you pass in.
"""

from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from datetime import time as dtime

from ..core.paths import data_dir
from ..core.skills import Skill
from ..core.textio import JsonFile
from ..core.tools import tool

MESSAGES = {
    "eyes": "Eye break: look at something about 20 feet away for 20 seconds.",
    "water": "Water break: have a glass of water, and tell me when you've had it.",
    "posture": "Posture check: sit back, drop your shoulders and stretch for a minute.",
}
NAMES = {"eyes": "eye breaks", "water": "water", "posture": "posture checks"}


# -- pure parts ---------------------------------------------------------------------------------
def parse_window(spec: str) -> tuple[dtime, dtime] | None:
    """'23:00-08:00' -> (23:00, 08:00). None when empty or malformed."""
    m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\s*", spec or "")
    if not m:
        return None
    h1, m1, h2, m2 = (int(x) for x in m.groups())
    if h1 > 23 or h2 > 23 or m1 > 59 or m2 > 59:
        return None
    return dtime(h1, m1), dtime(h2, m2)


def in_window(now: dtime, spec: str) -> bool:
    """True when ``now`` is inside the window; windows may cross midnight."""
    win = parse_window(spec)
    if win is None:
        return False
    start, end = win
    if start == end:
        return False
    if start < end:
        return start <= now < end
    return now >= start or now < end


@dataclass
class BreakScheduler:
    """Decides which reminder is due. Times are plain seconds (any clock)."""

    eyes: float = 20 * 60
    water: float = 60 * 60
    posture: float = 45 * 60
    gap: float = 5 * 60          # this long away counts as a break (eyes and posture)
    water_gap: float = 30 * 60   # this long away also resets the water clock
    last: dict[str, float] = field(default_factory=dict)
    active_since: float | None = None
    last_active: float | None = None

    def intervals(self) -> dict[str, float]:
        return {"eyes": self.eyes, "water": self.water, "posture": self.posture}

    def _begin(self, now: float, away: float) -> None:
        self.active_since = now
        for kind in ("eyes", "posture"):
            self.last[kind] = now
        if "water" not in self.last or away >= self.water_gap:
            self.last["water"] = now

    def tick(self, now: float, idle_for: float = 0.0, blocked: bool = False) -> str | None:
        """Call regularly. ``idle_for``: seconds since the last keyboard or mouse use
        (0 during focus). Returns the kind of reminder due now, or None."""
        active_at = now - max(0.0, idle_for)
        if idle_for >= self.gap:
            return None  # away: nothing to remind; the gap is measured when work resumes
        if self.active_since is None or self.last_active is None:
            self._begin(active_at, float("inf"))
        elif active_at - self.last_active >= self.gap:
            self._begin(active_at, active_at - self.last_active)
        self.last_active = max(self.last_active or active_at, active_at)
        if blocked:
            return None
        due = [(now - self.last.get(k, now) - iv, k) for k, iv in self.intervals().items()
               if now - self.last.get(k, now) >= iv]
        if not due:
            return None
        _, kind = max(due)
        self.last[kind] = now
        return kind

    def drank(self, now: float) -> None:
        self.last["water"] = now


# -- the skill ----------------------------------------------------------------------------------
class BodyBreaks(Skill):
    name = "body_breaks"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.file = JsonFile(data_dir() / "body_breaks.json", {"on": None, "days": {}})
        self.sched = BreakScheduler()
        self.loop_task: asyncio.Task | None = None
        self.focus_started = 0.0
        self._off: list = []

    def _configure(self) -> None:
        s = self.ctx.settings
        self.sched.eyes = max(1, int(s.get("breaks", "eyes_minutes"))) * 60
        self.sched.water = max(1, int(s.get("breaks", "water_minutes"))) * 60
        self.sched.posture = max(1, int(s.get("breaks", "posture_minutes"))) * 60
        self.sched.gap = max(1, int(s.get("breaks", "idle_gap_minutes"))) * 60

    @property
    def enabled(self) -> bool:
        on = self.file.load().get("on")
        return bool(self.ctx.settings.get("breaks", "enabled")) if on is None else bool(on)

    async def start(self) -> None:
        self._configure()
        # The focus skill has no events of its own: watch its tool calls and its end-of-focus notice.
        self.ctx.tools.listeners.append(self._on_tool)
        self._off.append(self.ctx.bus.on("notice", self._on_notice))
        self.loop_task = self.ctx.task(self._loop())

    async def stop(self) -> None:
        if self.loop_task:
            self.loop_task.cancel()
        if self._on_tool in self.ctx.tools.listeners:
            self.ctx.tools.listeners.remove(self._on_tool)
        for off in self._off:
            off()

    def _on_tool(self, name: str, args: dict, result: str) -> None:
        if name == "start_focus" and "Focus on" in result:
            self.focus_started = time.time()
        elif name == "end_focus" and "Focus off" in result:
            self.focus_ended(time.time())

    async def _on_notice(self, event) -> None:  # noqa: ANN001
        if event.get("kind") == "focus" and "over" in str(event.get("text", "")):
            self.focus_ended(time.time())

    def focus_ended(self, now: float) -> None:
        """After a long focus block, a stretch is due at the next quiet moment."""
        if self.focus_started and now - self.focus_started >= 25 * 60:
            self.sched.last["posture"] = now - self.sched.posture
        self.focus_started = 0.0

    # -- conditions -------------------------------------------------------------------------
    def focus_on(self) -> bool:
        return float(self.ctx.extras.get("focus_until") or 0) > time.time()

    def in_meeting(self) -> bool:
        if self.ctx.extras.get("in_meeting") or self.ctx.extras.get("meeting_active"):
            return True
        sm = self.ctx.extras.get("skill_manager")
        meeting = sm.skills.get("meeting") if sm is not None else None
        try:
            return bool(getattr(meeting, "recording", False))
        except Exception:  # noqa: BLE001
            return False

    def speaking(self) -> bool:
        mode = getattr(getattr(self.ctx, "state", None), "mode", None)
        return getattr(mode, "value", "") in ("speaking", "thinking")

    def quiet(self, now: datetime | None = None) -> bool:
        return in_window((now or datetime.now()).time(), str(self.ctx.settings.get("breaks", "quiet")))

    async def idle_for(self) -> float | None:
        if self.focus_on():
            return 0.0
        try:
            from ..desktop.extras import idle_seconds  # noqa: PLC0415

            return await idle_seconds()
        except Exception:  # noqa: BLE001
            return None

    # -- loop ---------------------------------------------------------------------------------
    async def step(self, now: float | None = None) -> str | None:
        """One check: returns the reminder kind it gave, if any."""
        if not self.enabled:
            return None
        now = time.time() if now is None else now
        idle = await self.idle_for()
        if idle is None:
            return None  # can't tell whether you're at the computer, and no focus session
        blocked = self.quiet(datetime.fromtimestamp(now)) or self.in_meeting() or self.speaking()
        kind = self.sched.tick(now, idle, blocked)
        if kind:
            self._count("reminded_" + kind)
            self.ctx.show("breaks", MESSAGES[kind])
            await self.ctx.notice(MESSAGES[kind], priority="high", kind="breaks")
        return kind

    async def _loop(self) -> None:
        while True:
            await asyncio.sleep(30)
            try:
                self._configure()
                await self.step()
            except Exception:  # noqa: BLE001
                pass

    def _count(self, key: str, today: date | None = None) -> int:
        data = self.file.load()
        day = data["days"].setdefault((today or date.today()).isoformat(), {})
        day[key] = int(day.get(key, 0)) + 1
        # keep a month
        for old in sorted(data["days"])[:-31]:
            data["days"].pop(old, None)
        self.file.save(data)
        return day[key]

    # -- tools --------------------------------------------------------------------------------
    @tool("breaks_on", "Turn on eye, water and posture break reminders while the owner works.")
    async def breaks_on(self) -> str:
        data = self.file.load()
        data["on"] = True
        self.file.save(data)
        return "Break reminders are on. I'll nudge you about your eyes, water and posture while you work."

    @tool("breaks_off", "Turn off eye, water and posture break reminders.")
    async def breaks_off(self) -> str:
        data = self.file.load()
        data["on"] = False
        self.file.save(data)
        return "Break reminders are off."

    @tool("drank_water", "Log that the owner drank a glass of water.")
    async def drank_water(self) -> str:
        self.sched.drank(time.time())
        n = self._count("water")
        return f"Nice. That's {n} glass{'es' if n != 1 else ''} of water today."

    @tool("breaks_today", "How much water the owner logged today and how many break reminders there were.")
    async def breaks_today(self) -> str:
        day = self.file.load()["days"].get(date.today().isoformat(), {})
        water = int(day.get("water", 0))
        parts = [f"{int(day.get('reminded_' + k, 0))} {NAMES[k]}" for k in ("eyes", "water", "posture")
                 if day.get("reminded_" + k)]
        glasses = f"{water} glass{'es' if water != 1 else ''} of water"
        reminders = f" I reminded you about {', '.join(parts)}." if parts else " No reminders yet today."
        state = "" if self.enabled else " Break reminders are off right now."
        return f"You've logged {glasses} today.{reminders}{state}"

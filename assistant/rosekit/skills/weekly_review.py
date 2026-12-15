"""Weekly review: every Sunday evening (settings: review.weekly) Rose looks
back at your week and puts a short review on screen: where your screen time
went, focus minutes, habits, the git commits you made, and loose ends like
projects with uncommitted work. Ask "how was my week?" any time.

It's built only from what's on this computer. Nothing is sent anywhere.
"""

from __future__ import annotations

import asyncio
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from ..core.paths import data_dir
from ..core.skills import Skill
from ..core.textio import JsonFile
from ..core.tools import tool
from .project import _git

WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def next_review(spec: str, now: datetime | None = None) -> datetime | None:
    """'Sun 19:00' -> the next Sunday at 7 PM after ``now``; empty -> None."""
    now = now or datetime.now()
    parts = spec.strip().lower().split()
    if len(parts) != 2 or parts[0][:3] not in WEEKDAYS or ":" not in parts[1]:
        return None
    try:
        hh, mm = (int(x) for x in parts[1].split(":", 1))
        at = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    except ValueError:
        return None
    ahead = (WEEKDAYS.index(parts[0][:3]) - now.weekday()) % 7
    at += timedelta(days=ahead)
    if at <= now:
        at += timedelta(days=7)
    return at


def git_repos(folders: list[str], depth: int = 2) -> list[Path]:
    found: list[Path] = []
    for f in folders:
        base = Path(f).expanduser()
        if not base.is_dir():
            continue
        level = [base]
        for _ in range(depth + 1):
            nxt = []
            for d in level:
                if (d / ".git").exists():
                    found.append(d)
                    continue
                try:
                    nxt += [c for c in d.iterdir() if c.is_dir() and not c.name.startswith(".")]
                except OSError:
                    pass
            level = nxt[:300]
    return found[:60]


def minutes(sec: float) -> str:
    m = int(sec // 60)
    return f"{m // 60}h {m % 60}m" if m >= 60 else f"{m}m"


class WeeklyReview(Skill):
    name = "weekly_review"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.task: asyncio.Task | None = None

    async def start(self) -> None:
        self.task = self.ctx.task(self._schedule())

    async def stop(self) -> None:
        if self.task:
            self.task.cancel()

    async def _schedule(self) -> None:
        while True:
            at = next_review(str(self.ctx.settings.get("review", "weekly") or ""))
            if at is None:
                await asyncio.sleep(3600)
                continue
            await asyncio.sleep(max(1.0, (at - datetime.now()).total_seconds()))
            try:
                text, spoken = self.build()
                self.ctx.show("notes", text)
                await self.ctx.notice("Your weekly review is ready. " + spoken, kind="review")
            except Exception:  # noqa: BLE001
                pass
            await asyncio.sleep(61)

    def _skill(self, name: str):  # noqa: ANN202
        sm = self.ctx.extras.get("skill_manager")
        return sm.skills.get(name) if sm is not None else None

    def build(self, today: date | None = None) -> tuple[str, str]:
        today = today or date.today()
        week = [today - timedelta(days=i) for i in range(7)]
        lines = [f"# Week ending {today:%A %d %B}", ""]
        spoken: list[str] = []

        rewind = self._skill("rewind")
        if rewind is not None:
            end = time.time()
            totals = rewind.time_per_app(end - 7 * 86400, end)
            top = sorted(totals.items(), key=lambda kv: kv[1], reverse=True)[:5]
            if top:
                lines.append("## Screen time")
                lines += [f"- {app}: {minutes(sec)}" for app, sec in top]
                lines.append("")
                spoken.append(f"Most of your screen time went to {top[0][0]}")

        focus = JsonFile(data_dir() / "focus_log.json", {}).load()
        mins = sum(int(focus.get(d.isoformat(), 0)) for d in week)
        if mins:
            days = sum(1 for d in week if int(focus.get(d.isoformat(), 0)) > 0)
            lines += ["## Focus", f"- {minutes(mins * 60)} on {days} days", ""]
            spoken.append(f"you focused for {minutes(mins * 60)}")

        habits = JsonFile(data_dir() / "habits.json", {"habits": [], "done": {}}).load()
        if habits.get("habits"):
            lines.append("## Habits")
            for h in habits["habits"]:
                n = sum(1 for d in week if h in habits["done"].get(d.isoformat(), []))
                lines.append(f"- {h}: {n} of 7")
            lines.append("")

        since = (today - timedelta(days=6)).isoformat()
        commits, loose = [], []
        for repo in git_repos([str(f) for f in self.ctx.settings.get("review", "code_folders")]):
            log = [x for x in _git(repo, "log", f"--since={since}", "--author-date-order",
                                   "--pretty=%s").splitlines() if x.strip()]
            if log:
                commits.append((repo.name, log))
            if _git(repo, "status", "--porcelain").strip():
                loose.append(f"Uncommitted changes in {repo.name}")
        if commits:
            total = sum(len(c) for _, c in commits)
            lines.append(f"## Code ({total} commits)")
            for name, log in commits:
                lines.append(f"- {name}: {len(log)} commits, latest \"{log[0][:70]}\"")
            lines.append("")
            spoken.append(f"you made {total} commits across {len(commits)} projects")
        if loose:
            lines += ["## Loose ends", *[f"- {x}" for x in loose[:8]], ""]
            spoken.append(f"{len(loose)} projects have uncommitted work")
        if len(lines) <= 2:
            return "Nothing to review yet this week.", "There isn't much to review yet."
        said = (", ".join(spoken[:-1]) + " and " + spoken[-1]) if len(spoken) > 1 else (spoken[0] if spoken else "")
        return "\n".join(lines).strip(), (said[:1].upper() + said[1:] + ".") if said else "It's on your screen."

    @tool("weekly_review", "Review the owner's past week: screen time, focus, habits, commits and loose ends.")
    async def weekly_review(self) -> str:
        text, spoken = await asyncio.to_thread(self.build)
        self.ctx.show("notes", text)
        return spoken + " The full review is on your screen."

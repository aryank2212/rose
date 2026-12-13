"""GSoC helper: keeps your Google Summer of Code dates and reminds you
before each one, finds good first issues in the organisations you like,
and gives feedback on a proposal draft.

Set [gsoc] orgs (GitHub organisation names) and dates ("2027-03-16=Proposals
open") in settings. Check the official GSoC timeline for the real dates.
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta

import httpx

from ..core.skills import Skill
from ..core.textio import read_source
from ..core.tools import tool


def parse_dates(entries: list[str]) -> list[tuple[date, str]]:
    out = []
    for e in entries:
        if "=" not in str(e):
            continue
        d, label = str(e).split("=", 1)
        try:
            out.append((date.fromisoformat(d.strip()), label.strip()))
        except ValueError:
            continue
    return sorted(out)


class GSoC(Skill):
    name = "gsoc"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.task: asyncio.Task | None = None
        self.told: set[str] = set()

    async def start(self) -> None:
        self.task = self.ctx.task(self._reminders())

    async def stop(self) -> None:
        if self.task:
            self.task.cancel()

    def upcoming(self, today: date | None = None) -> list[tuple[date, str]]:
        today = today or date.today()
        return [(d, l) for d, l in parse_dates(self.ctx.settings.get("gsoc", "dates")) if d >= today]

    async def _reminders(self) -> None:
        while True:
            today = date.today()
            for d, label in self.upcoming(today):
                left = (d - today).days
                key = f"{d}-{label}-{left}"
                if left in [int(x) for x in self.ctx.settings.get("gsoc", "remind_days")] and key not in self.told \
                        and datetime.now().hour >= 9:
                    self.told.add(key)
                    await self.ctx.notice(f"GSoC: {label} in {left} day{'s' if left != 1 else ''}, on {d:%d %B}.",
                                          priority="high", kind="gsoc")
            await asyncio.sleep(3600)

    @tool("gsoc_dates", "The owner's upcoming GSoC dates.")
    async def gsoc_dates(self) -> str:
        up = self.upcoming()
        if not up:
            return "You haven't added any GSoC dates. Add them in settings under gsoc."
        return " ".join(f"{label}: {d:%d %B} ({(d - date.today()).days} days)." for d, label in up[:4])

    @tool("gsoc_good_first_issues", "Find open good first issues in the owner's GSoC organisations.",
          {"topic": {"type": "string"}})
    async def gsoc_good_first_issues(self, topic: str = "") -> str:
        orgs = [str(o) for o in self.ctx.settings.get("gsoc", "orgs")]
        if not orgs:
            return "Add the organisations you're interested in under gsoc in settings."
        q = " ".join(f"org:{o}" for o in orgs[:6]) + ' is:issue is:open label:"good first issue" no:assignee'
        if topic:
            q += f" {topic}"
        headers = {"Accept": "application/vnd.github+json", "User-Agent": "rose-assistant"}
        token = self.ctx.settings.secret("GITHUB_TOKEN")
        if token:
            headers["Authorization"] = f"Bearer {token}"
        async with httpx.AsyncClient(timeout=20) as c:
            r = await c.get("https://api.github.com/search/issues", params={"q": q, "sort": "created", "per_page": 10},
                            headers=headers)
        if r.status_code >= 300:
            return "GitHub search didn't answer right now."
        items = r.json().get("items", [])
        if not items:
            return "No unassigned good first issues right now."
        self.ctx.show("github", "\n".join(f"{i['repository_url'].split('/repos/')[1]}: {i['title']}\n{i['html_url']}"
                                          for i in items))
        top = items[0]
        return (f"Found {len(items)} good first issues, they're on your screen. The newest is in "
                f"{top['repository_url'].split('/')[-1]}: {top['title']}.")

    @tool("gsoc_review_proposal", "Feedback on a GSoC proposal draft (a file path or link).",
          {"source": {"type": "string"}}, ["source"])
    async def gsoc_review_proposal(self, source: str) -> str:
        if self.ctx.brain is None:
            return "Proposal feedback needs the AI brain."
        _title, text = await read_source(source)
        notes = await self.ctx.brain.complete(
            "You're a GSoC mentor. Review this proposal: is the problem clear, is the timeline realistic week by "
            "week, are deliverables testable, does it show prior contributions, what's missing. Markdown, direct "
            "and kind.\n\n" + text[:60000])
        self.ctx.show("notes", notes)
        return "My feedback is on your screen. The biggest point first: " + notes.strip().split("\n")[0][:200]

"""Voice-written GitHub: "open an issue on clove: the wake word misses when
music is loud". Rose writes a proper title and body, shows it, and creates
it only when you press Allow. It can also read your open issues and pull
requests aloud.

Needs a GitHub token in secrets.env (GITHUB_TOKEN) with access to your repos.
"""

from __future__ import annotations

import json
import re

import httpx

from ..core.skills import Skill
from ..core.tools import tool

API = "https://api.github.com"


def resolve_repo(name: str, aliases: list[str], owner: str) -> str:
    n = name.strip().lower()
    for entry in aliases:
        if "=" in entry:
            short, full = entry.split("=", 1)
            if short.strip().lower() == n:
                return full.strip()
    if "/" in name:
        return name.strip()
    return f"{owner}/{name.strip()}"


class GitHubVoice(Skill):
    name = "github_voice"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.draft: dict | None = None

    def _client(self) -> httpx.AsyncClient:
        token = self.ctx.settings.secret("GITHUB_TOKEN")
        if not token:
            raise RuntimeError("Add a GITHUB_TOKEN to Rose's secrets.env first.")
        return httpx.AsyncClient(base_url=API, timeout=20, headers={
            "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "rose-assistant"})

    def _repo(self, repo: str) -> str:
        s = self.ctx.settings["github"]
        return resolve_repo(repo, s["repos"], s["default_owner"])

    @tool("draft_github_issue", "Write a GitHub issue from what the owner said and show it. Nothing is posted yet.",
          {"repo": {"type": "string"}, "what": {"type": "string"}}, ["repo", "what"])
    async def draft_github_issue(self, repo: str, what: str) -> str:
        full = self._repo(repo)
        title, body = what.strip()[:80], what.strip()
        if self.ctx.brain is not None:
            raw = await self.ctx.brain.complete(
                "Turn this spoken note into a GitHub issue. Reply as JSON with keys title and body. The body uses "
                "Markdown with sections What happens, Expected, Steps to reproduce (if known). Don't invent facts.\n\n"
                + what)
            m = re.search(r"\{.*\}", raw, re.S)
            if m:
                try:
                    data = json.loads(m.group(0))
                    title, body = str(data.get("title") or title)[:120], str(data.get("body") or body)
                except json.JSONDecodeError:
                    pass
        self.draft = {"repo": full, "title": title, "body": body}
        self.ctx.show("draft", f"Issue for {full}\n\n{title}\n\n{body}")
        return f"I've written an issue for {full} called: {title}. It's on your screen. Say post the issue to create it."

    @tool("post_github_issue", "Create the GitHub issue that was just drafted.", action_kind="post",
          summarize=lambda a: "Create a GitHub issue")
    async def post_github_issue(self) -> str:
        if not self.draft:
            return "There's no issue drafted."
        d = self.draft
        async with self._client() as c:
            r = await c.post(f"/repos/{d['repo']}/issues", json={"title": d["title"], "body": d["body"]})
        if r.status_code >= 300:
            return f"GitHub refused it ({r.status_code}). Check the token can write issues on {d['repo']}."
        self.draft = None
        num = r.json().get("number")
        return f"Created issue {num} on {d['repo']}."

    @tool("github_status", "Open issues and pull requests on a repo, read briefly.",
          {"repo": {"type": "string"}}, ["repo"])
    async def github_status(self, repo: str) -> str:
        full = self._repo(repo)
        async with self._client() as c:
            r = await c.get(f"/repos/{full}/issues", params={"state": "open", "per_page": 20})
        if r.status_code >= 300:
            return f"I couldn't read {full} ({r.status_code})."
        items = r.json()
        prs = [i for i in items if "pull_request" in i]
        issues = [i for i in items if "pull_request" not in i]
        lines = [f"#{i['number']} {i['title']}" for i in items[:10]]
        self.ctx.show("github", f"{full}\n" + "\n".join(lines))
        top = f" The newest is: {issues[0]['title']}." if issues else ""
        return f"{full} has {len(issues)} open issues and {len(prs)} open pull requests.{top}"

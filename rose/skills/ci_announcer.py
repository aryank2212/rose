"""CI announcer: "Your build on rose failed at step 'tests'."

Every few minutes ([ci] minutes) Rose reads the latest GitHub Actions runs of
your repos ([ci] repos, or the ones under [github] repos) and tells you once
when a build finishes. For a failure she names the first failed step and can
read the end of that job's log to say why. Only reads: Rose never re-runs or
cancels a workflow.

Uses GITHUB_TOKEN when it's set; public repos also work without it, at
GitHub's lower rate limit (job logs usually need the token).
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime
from typing import Any

import httpx

from ..core import paths
from ..core.skills import Skill
from ..core.textio import JsonFile
from ..core.tools import tool
from ._devtools import GITHUB_API, REPO_RE, gh_headers, untrusted_system
from .github_voice import resolve_repo

ANNOUNCE = {"success", "failure", "timed_out", "cancelled", "startup_failure", "action_required"}


# -- pure helpers --------------------------------------------------------------------------
def ci_repo_list(ci_repos: list, github_repos: list, default_owner: str) -> list[str]:
    """Full owner/name repos to watch. [ci] repos wins; else every repo named under [github] repos."""
    out: list[str] = []
    if ci_repos:
        for r in ci_repos:
            r = str(r).strip()
            if r:
                out.append(resolve_repo(r, [str(x) for x in github_repos], default_owner))
    else:
        for entry in github_repos:
            entry = str(entry)
            full = entry.split("=", 1)[1].strip() if "=" in entry else entry.strip()
            if full:
                out.append(full if "/" in full else f"{default_owner}/{full}")
    seen, unique = set(), []
    for r in out:
        if r.lower() not in seen and "/" in r:
            seen.add(r.lower())
            unique.append(r)
    return unique


def short_name(repo: str) -> str:
    return repo.rsplit("/", 1)[-1]


def pick_repo(want: str, repos: list[str]) -> str | None:
    w = want.strip().lower()
    if not w:
        return None
    for r in repos:
        if r.lower() == w or short_name(r).lower() == w:
            return r
    return want.strip() if "/" in want else None


def completed_runs(payload: dict) -> list[dict]:
    """Finished runs, newest first, from the runs listing."""
    runs = [r for r in (payload or {}).get("workflow_runs", []) if isinstance(r, dict)]
    return [r for r in runs if r.get("status") == "completed"]


def first_failed_step(jobs_payload: dict) -> tuple[str, str, int] | None:
    """(job name, step name, job id) of the first failed step, or None."""
    for job in (jobs_payload or {}).get("jobs", []):
        if job.get("conclusion") not in ("failure", "timed_out", "cancelled"):
            continue
        steps = job.get("steps") or []
        bad = next((s for s in steps if s.get("conclusion") in ("failure", "timed_out", "cancelled")), None)
        return str(job.get("name", "a job")), str(bad.get("name", "")) if bad else "", int(job.get("id", 0))
    return None


def describe_run(repo: str, run: dict, step: str = "") -> str:
    """One spoken line for a finished run."""
    name = short_name(repo)
    branch = run.get("head_branch") or ""
    where = f" on branch {branch}" if branch and branch not in ("main", "master") else ""
    flow = run.get("name") or "build"
    label = "build" if str(flow).lower() in ("ci", "build", "tests", "test") else f"{flow} build"
    c = run.get("conclusion")
    if c == "success":
        return f"Your {label} on {name}{where} passed."
    if c in ("failure", "timed_out", "startup_failure"):
        at = f" at step '{step}'" if step else ""
        verb = "timed out" if c == "timed_out" else "failed"
        return f"Your {label} on {name}{where} {verb}{at}."
    if c == "cancelled":
        return f"Your {label} on {name}{where} was cancelled."
    return f"Your {label} on {name}{where} finished: {c}."


def log_tail(text: str, lines: int = 60) -> str:
    rows = [ln.rstrip() for ln in text.replace("\r\n", "\n").split("\n")]
    # Drop GitHub's timestamps at the start of each line, they waste the brain's attention.
    cleaned = [ln[29:] if len(ln) > 29 and ln[4] == "-" and ln[10] == "T" else ln for ln in rows]
    return "\n".join([ln for ln in cleaned if ln.strip()][-lines:])


def ago(iso: str, now: float | None = None) -> str:
    try:
        t = datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()
    except (ValueError, AttributeError):
        return ""
    mins = int(((now or time.time()) - t) // 60)
    if mins < 1:
        return "just now"
    if mins < 60:
        return f"{mins} minute{'s' if mins != 1 else ''} ago"
    hours = mins // 60
    if hours < 48:
        return f"{hours} hour{'s' if hours != 1 else ''} ago"
    return f"{hours // 24} days ago"


def unseen(runs: list[dict], seen: list[int]) -> list[dict]:
    known = set(int(x) for x in seen)
    return [r for r in runs if int(r.get("id", 0)) not in known]


class CIAnnouncer(Skill):
    name = "ci_announcer"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.store = JsonFile(paths.data_dir() / "ci_seen.json", {})
        self.loop_task: asyncio.Task | None = None
        self._off = None
        self.last_failure: dict[str, Any] | None = None
        self.paused_until = 0.0

    # -- settings and http --------------------------------------------------------------
    def repos(self) -> list[str]:
        s = self.ctx.settings
        return ci_repo_list(list(s.get("ci", "repos")), list(s.get("github", "repos")),
                            str(s.get("github", "default_owner")))

    def _resolve(self, repo: str) -> str:
        s = self.ctx.settings
        return resolve_repo(repo, [str(x) for x in s.get("github", "repos")], str(s.get("github", "default_owner")))

    async def _get(self, url: str, params: dict | None = None, text: bool = False) -> Any:
        """GET from the GitHub API. Returns parsed JSON (or text), or raises RuntimeError with a spoken reason."""
        headers = gh_headers(self.ctx.settings.secret("GITHUB_TOKEN"))
        async with httpx.AsyncClient(base_url=GITHUB_API, timeout=20, headers=headers, follow_redirects=True) as c:
            r = await c.get(url, params=params)
        if r.status_code == 403 and r.headers.get("x-ratelimit-remaining") == "0":
            raise RuntimeError("GitHub's rate limit is used up for now. A GITHUB_TOKEN raises it.")
        if r.status_code == 404:
            raise RuntimeError("GitHub says that repo or log doesn't exist, or it's private and needs a token.")
        if r.status_code >= 300:
            raise RuntimeError(f"GitHub answered {r.status_code}.")
        return r.text if text else r.json()

    async def runs(self, repo: str) -> dict:
        if not REPO_RE.match(repo):
            raise RuntimeError(f"{repo} doesn't look like a GitHub repo name.")
        return await self._get(f"/repos/{repo}/actions/runs", {"per_page": 5})

    async def failed_step(self, repo: str, run_id: int) -> tuple[str, str, int] | None:
        try:
            return first_failed_step(await self._get(f"/repos/{repo}/actions/runs/{run_id}/jobs"))
        except RuntimeError:
            return None

    async def explain(self, repo: str, job: str, step: str, job_id: int) -> str:
        """A sentence on why the job failed, from the end of its log. Empty when it can't."""
        if self.ctx.brain is None or not job_id:
            return ""
        try:
            raw = await self._get(f"/repos/{repo}/actions/jobs/{job_id}/logs", text=True)
        except (RuntimeError, httpx.HTTPError):
            return ""
        tail = log_tail(str(raw), 60)[-6000:]
        if not tail:
            return ""
        try:
            reply = await self.ctx.brain.complete(
                f"Job: {job}\nFailed step: {step or 'unknown'}\nDATA\n{tail}",
                system=untrusted_system("Say in one or two short spoken sentences why this CI job failed, naming "
                                        "the failing test, file or error if the log shows it. No markdown."))
        except Exception:  # noqa: BLE001
            return ""
        return " ".join(str(reply).split())[:400]

    # -- background poll ------------------------------------------------------------------
    async def start(self) -> None:
        self._off = self.ctx.bus.on("rose.started", self._on_started)

    async def stop(self) -> None:
        if self._off:
            self._off()
        if self.loop_task:
            self.loop_task.cancel()

    async def _on_started(self, _event) -> None:  # noqa: ANN001
        if self.loop_task is None and self.ctx.settings.get("ci", "announce") and self.repos():
            self.loop_task = self.ctx.task(self._loop())

    async def _loop(self) -> None:
        while True:
            try:
                if time.time() >= self.paused_until:
                    await self.poll_once()
            except Exception:  # noqa: BLE001 - keep watching even when GitHub hiccups
                pass
            await asyncio.sleep(max(1, int(self.ctx.settings.get("ci", "minutes"))) * 60)

    async def poll_once(self) -> list[str]:
        """Check every repo once; announce each newly finished run. Returns what was said."""
        seen: dict[str, list[int]] = self.store.load()
        said: list[str] = []
        for repo in self.repos():
            try:
                done = completed_runs(await self.runs(repo))
            except RuntimeError as exc:
                if "rate limit" in str(exc):
                    self.paused_until = time.time() + 15 * 60
                    break
                continue
            first_time = repo not in seen
            fresh = unseen(done, seen.get(repo, []))
            seen[repo] = ([int(r["id"]) for r in done] + list(seen.get(repo, [])))[:50]
            if first_time:
                continue  # learn what's already there without announcing old builds
            for run in reversed(fresh):  # oldest first
                if run.get("conclusion") not in ANNOUNCE:
                    continue
                text = await self._describe(repo, run, explain=bool(self.ctx.settings.get("ci", "explain_failures")))
                said.append(text)
                bad = run.get("conclusion") not in ("success", "cancelled")
                self.ctx.activity.record("ci", text)
                await self.ctx.notice(text, priority="high" if bad else "normal", kind="ci")
        self.store.save(seen)
        return said

    async def _describe(self, repo: str, run: dict, explain: bool) -> str:
        if run.get("conclusion") in ("success", "cancelled"):
            return describe_run(repo, run)
        found = await self.failed_step(repo, int(run["id"]))
        job, step, job_id = found or ("", "", 0)
        self.last_failure = {"repo": repo, "run": run, "job": job, "step": step, "job_id": job_id, "why": ""}
        text = describe_run(repo, run, step)
        if explain and found:
            why = await self.explain(repo, job, step, job_id)
            self.last_failure["why"] = why
            if why:
                text = f"{text} {why}"
        return text

    # -- tools ---------------------------------------------------------------------------
    @tool("ci_status", "Latest GitHub Actions build result for one repo, or all watched repos. Read only.",
          {"repo": {"type": "string", "description": "Repo name; empty means every watched repo."}})
    async def ci_status(self, repo: str = "") -> str:
        repos = self.repos()
        targets = [pick_repo(repo, repos) or self._resolve(repo)] if repo.strip() else repos[:5]
        if not targets:
            return "I'm not watching any repos. Add them under ci repos or github repos in settings."
        lines = []
        for full in targets:
            try:
                payload = await self.runs(full)
            except (RuntimeError, httpx.HTTPError) as exc:
                lines.append(f"I couldn't read {short_name(full)}: {exc}")
                continue
            allruns = [x for x in payload.get("workflow_runs", []) if isinstance(x, dict)]
            if not allruns:
                lines.append(f"{short_name(full)} has no Actions runs.")
                continue
            latest = allruns[0]
            if latest.get("status") != "completed":
                lines.append(f"A build on {short_name(full)} is running now.")
                continue
            when = ago(str(latest.get("updated_at", "")))
            lines.append(describe_run(full, latest)[:-1] + (f", {when}." if when else "."))
        self.ctx.show("ci", "\n".join(lines))
        return " ".join(lines)

    @tool("ci_why", "Why the latest failed GitHub Actions build failed: the step and a short reason. Read only.",
          {"repo": {"type": "string", "description": "Repo name; empty means the last failure Rose saw."}})
    async def ci_why(self, repo: str = "") -> str:
        full = (pick_repo(repo, self.repos()) or self._resolve(repo)) if repo.strip() else None
        if full is None and self.last_failure:
            full = self.last_failure["repo"]
        if full is None:
            repos = self.repos()
            if len(repos) != 1:
                return "Which repo? I haven't seen a failed build yet."
            full = repos[0]
        try:
            done = completed_runs(await self.runs(full))
        except (RuntimeError, httpx.HTTPError) as exc:
            return f"I couldn't read {short_name(full)}: {exc}"
        failed = next((r for r in done if r.get("conclusion") in ("failure", "timed_out", "startup_failure")), None)
        if failed is None:
            return f"The recent builds on {short_name(full)} didn't fail."
        if self.last_failure and self.last_failure["run"].get("id") == failed.get("id") and self.last_failure["why"]:
            lf = self.last_failure
            text = f"{describe_run(full, failed, lf['step'])} {lf['why']}"
        else:
            text = await self._describe(full, failed, explain=True)
        when = ago(str(failed.get("updated_at", "")))
        self.ctx.show("ci", f"{full}\n{text}\n{failed.get('html_url', '')}")
        return text + (f" That was {when}." if when else "")

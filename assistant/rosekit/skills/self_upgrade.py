"""Self-upgrade: "Rose, is there a new version of you?"

Rose compares her version with the newest release of [upgrade] repo on GitHub
(or, when there are no releases, the version in the main branch's
pyproject.toml). Updating needs your Allow: a git checkout gets
`git pull --ff-only`, otherwise pip upgrades from the repo. Rose never
restarts herself; she tells you to. Once a week she checks quietly and only
tells you when there's something new.

Inside Rose 1.x (ctx.extras["rose_core"], set by Rose's kit host) the version
comes from the repo's rose-core branch and the update is a fast-forward pull
of rose-core into the git clone Rose runs from, only when that clone is on
rose-core. main is never touched.
"""

from __future__ import annotations

import asyncio
import re
import sys
import time
import tomllib
from pathlib import Path

import httpx

import rosekit as rose

from ..core import paths
from ..core.guard import Action
from ..core.skills import Skill
from ..core.textio import JsonFile
from ..core.tools import tool
from ._devtools import GITHUB_API, GITHUB_RAW, REPO_RE, gh_headers, run_argv

WEEK = 7 * 24 * 3600


# -- pure helpers --------------------------------------------------------------------------
def _suffix_key(suffix: str) -> tuple[tuple[str, int], ...]:
    """A pre-release suffix as (letters, number) pairs, so rc10 sorts after rc2 (numbers compare as numbers)."""
    out: list[tuple[str, int]] = []
    for letters, number in re.findall(r"([A-Za-z]*)\.?(\d*)", suffix):
        if letters or number:
            out.append((letters.lower(), int(number) if number else 0))
    return tuple(out)


def parse_version(text: str) -> tuple[tuple[int, ...], int, tuple[tuple[str, int], ...]]:
    """(numbers, final flag, suffix key). A pre-release like 0.3.0rc1 sorts before 0.3.0, and 0.3.0rc10
    after 0.3.0rc2."""
    m = re.search(r"(\d+(?:\.\d+)*)([0-9A-Za-z.+-]*)", str(text).strip().lstrip("vV"))
    if not m:
        return (), 0, ()
    nums = tuple(int(x) for x in m.group(1).split("."))
    while len(nums) > 1 and nums[-1] == 0:
        nums = nums[:-1]
    suffix = m.group(2).lstrip(".-")
    suffix = suffix.split("+", 1)[0]  # build metadata doesn't count
    return nums, 0 if suffix else 1, _suffix_key(suffix)


def is_newer(latest: str, current: str) -> bool:
    a, b = parse_version(latest), parse_version(current)
    if not a[0] or not b[0]:
        return False
    return a > b


def version_from_pyproject(text: str) -> str | None:
    try:
        data = tomllib.loads(text)
        v = data.get("project", {}).get("version") or data.get("tool", {}).get("poetry", {}).get("version")
        return str(v) if v else None
    except tomllib.TOMLDecodeError:
        m = re.search(r'^version\s*=\s*"([^"]+)"', text, re.M)
        return m.group(1) if m else None


def is_rose_checkout(root: Path) -> bool:
    """A folder that really is Rose's own source: rose/__init__.py and a pyproject.toml named rose-assistant."""
    if not (root / "rose" / "__init__.py").is_file():
        return False
    try:
        data = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return False
    return str(data.get("project", {}).get("name", "")) == "rose-assistant"


def find_git_root(start: Path) -> Path | None:
    """The git checkout Rose runs from, or None (then pip upgrades). The nearest .git only counts when that
    folder is Rose's own source; an unrelated repo higher up (a dotfiles repo in $HOME, say) never does."""
    for d in (start, *start.parents):
        if (d / ".git").exists():
            ours = is_rose_checkout(d) and start.resolve().is_relative_to((d / "rose").resolve())
            return d if ours else None
    return None


def upgrade_argv(git_root: Path | None, repo: str, python: str) -> list[str]:
    if git_root is not None:
        return ["git", "-C", str(git_root), "pull", "--ff-only"]
    return [python, "-m", "pip", "install", "--upgrade", f"git+https://github.com/{repo}.git"]


class SelfUpgrade(Skill):
    name = "self_upgrade"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.store = JsonFile(paths.data_dir() / "upgrade.json", {})
        self.loop_task: asyncio.Task | None = None
        self._off = None
        self.latest: str | None = None

    def repo(self) -> str:
        r = str(self.ctx.settings.get("upgrade", "repo")).strip()
        if not REPO_RE.match(r):
            raise RuntimeError("The upgrade repo in settings should look like owner/name.")
        return r

    async def _fetch(self, url: str) -> httpx.Response:
        headers = gh_headers(self.ctx.settings.secret("GITHUB_TOKEN"))
        async with httpx.AsyncClient(timeout=20, headers=headers, follow_redirects=True) as c:
            return await c.get(url)

    def _core(self):  # noqa: ANN202
        return self.ctx.extras.get("rose_core")

    def current_version(self) -> str:
        core = self._core()
        return core.current() if core is not None else rose.__version__

    async def latest_version(self) -> str:
        """Newest version on GitHub: the latest release, else main's pyproject.toml (Rose 1.x: rose-core)."""
        repo = self.repo()
        core = self._core()
        if core is not None:
            return await core.latest(repo, self._fetch)
        try:
            r = await self._fetch(f"{GITHUB_API}/repos/{repo}/releases/latest")
            if r.status_code == 200:
                tag = str(r.json().get("tag_name") or "")
                if parse_version(tag)[0]:
                    return tag.lstrip("vV")
        except httpx.HTTPError:
            pass
        for branch in ("main", "master"):
            try:
                r = await self._fetch(f"{GITHUB_RAW}/{repo}/{branch}/pyproject.toml")
            except httpx.HTTPError as exc:
                raise RuntimeError("I couldn't reach GitHub to check.") from exc
            if r.status_code == 200:
                v = version_from_pyproject(r.text)
                if v:
                    return v
        raise RuntimeError(f"I couldn't find a version for {repo} on GitHub.")

    # -- background weekly check -------------------------------------------------------
    async def start(self) -> None:
        # Start the weekly loop here, not on "rose.started": that event fires once, so a skill reloaded
        # later (hot reload, settings change) would never start it again. The loop waits two minutes first.
        self._ensure_loop()

    async def stop(self) -> None:
        if self._off:
            self._off()
        if self.loop_task:
            self.loop_task.cancel()

    def _ensure_loop(self) -> None:
        """Start the weekly check once; never a second loop while one runs."""
        if self.loop_task is not None and not self.loop_task.done():
            return
        if self.ctx.settings.get("upgrade", "weekly_check"):
            self.loop_task = self.ctx.task(self._loop())

    async def _on_started(self, _event) -> None:  # noqa: ANN001
        self._ensure_loop()

    async def _loop(self) -> None:
        await asyncio.sleep(120)
        while True:
            try:
                await self.weekly_check()
            except Exception:  # noqa: BLE001
                pass
            await asyncio.sleep(6 * 3600)

    async def weekly_check(self, now: float | None = None) -> str | None:
        """Check at most once a week; announce a new version once. Returns what was said."""
        now = now or time.time()
        state = self.store.load()
        if now - float(state.get("checked", 0)) < WEEK:
            return None
        latest = await self.latest_version()
        state["checked"] = now
        said = None
        cur = self.current_version()
        if is_newer(latest, cur) and state.get("told") != latest:
            said = f"There's a new version of me, {latest}. You have {cur}. Say update Rose when you want it."
            state["told"] = latest
            await self.ctx.notice(said, priority="normal", kind="upgrade")
        self.store.save(state)
        return said

    # -- tools ---------------------------------------------------------------------------
    @tool("check_for_update", "Check GitHub for a newer version of Rose. Only checks, never installs.")
    async def check_for_update(self) -> str:
        try:
            latest = await self.latest_version()
        except RuntimeError as exc:
            return str(exc)
        self.latest = latest
        cur = self.current_version()
        if is_newer(latest, cur):
            return f"Version {latest} is out; you have {cur}. Say update Rose to install it."
        return f"You're up to date on version {cur}."

    @tool("upgrade_rose", "Update Rose to the newest version from GitHub, after the owner allows it. "
                          "Doesn't restart Rose.")
    async def upgrade_rose(self) -> str:
        try:
            latest = await self.latest_version()
            repo = self.repo()
        except RuntimeError as exc:
            return str(exc)
        cur = self.current_version()
        if not is_newer(latest, cur):
            return f"You're already on the newest version, {cur}."
        core = self._core()
        if core is not None:
            argv, how = await core.plan(repo)
            if argv is None:
                return how
        else:
            git_root = find_git_root(Path(rose.__file__).resolve().parent)
            argv = upgrade_argv(git_root, repo, sys.executable)
            how = f"git pull --ff-only in {git_root}" if git_root else f"pip install --upgrade from github.com/{repo}"
        ran, result = await self.ctx.guard.run(
            Action("install", f"Update Rose from {cur} to {latest}",
                   {"from": cur, "to": latest, "how": how, "command": " ".join(argv)}),
            lambda: run_argv(argv, timeout=900))
        if not ran:
            return "Okay, I'll stay on this version."
        code, out = result
        if code != 0:
            last = out.strip().splitlines()[-1][:200] if out.strip() else "no output"
            self.ctx.show("upgrade", out[-2000:])
            return f"The update didn't work: {last}"
        self.ctx.activity.record("upgrade", f"Updated Rose from {cur} to {latest}")
        return f"Updated to {latest}. Restart Rose when it suits you to start using it."

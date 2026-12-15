"""Backup guardian: once a day Rose checks that your backups actually ran.

Each check in settings (backup.checks) is "name|kind|target|max_age_hours":
  file     a file on anton whose modified time must be recent
  dir      a folder on anton; its newest file must be recent
  command  a command on anton that prints the last backup time
  restic   restic's latest snapshot on anton (repo settings already on anton;
           target, if given, is passed as the repository)
  local    a file or folder on this laptop
The homelab Immich command (homelab.immich_backup_cmd) is checked too when set.
Rose only reads: it never runs, changes or deletes a backup here. You only
hear about it when something is late or failing; "backup check" asks now.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
import re
import shlex
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..core.skills import Skill
from ..core.tools import tool
from ._anton import homelab, host_name

KINDS = ("file", "dir", "command", "restic", "local")
REMOTE_KINDS = ("file", "dir", "command", "restic")


# -- pure parsing -------------------------------------------------------------------------
@dataclass
class BackupCheck:
    name: str
    kind: str
    target: str
    max_age_hours: float


@dataclass
class Result:
    name: str
    state: str  # ok, late, error
    age_hours: float | None
    max_age_hours: float
    reason: str = ""

    @property
    def ok(self) -> bool:
        return self.state == "ok"


def parse_check(text: str) -> tuple[BackupCheck | None, str]:
    parts = [p.strip() for p in str(text or "").split("|")]
    if len(parts) < 3:
        return None, f"'{text}' should look like name|kind|target|max_age_hours"
    name, kind, target = parts[0], parts[1].lower(), parts[2]
    age_text = parts[3] if len(parts) > 3 else ""
    if kind == "command" and len(parts) > 3:
        # A command may hold pipes: the last part is the age only if it's a number.
        raw = str(text).split("|", 2)[2]
        if re.fullmatch(r"\d+(?:\.\d+)?", parts[-1]):
            target, age_text = raw.rsplit("|", 1)[0].strip(), parts[-1]
        else:
            target, age_text = raw.strip(), ""
    elif len(parts) > 4:
        return None, f"'{text}' has too many parts"
    if not name:
        return None, f"'{text}' has no name"
    if kind not in KINDS:
        return None, f"{name} has an unknown kind {kind}; use one of {', '.join(KINDS)}"
    if not target and kind != "restic":
        return None, f"{name} needs a target"
    if "\n" in target or "\r" in target or "\x00" in target:
        return None, f"{name} has a target with a line break"
    try:
        hours = float(age_text) if age_text else 26.0
    except ValueError:
        return None, f"{name} has a max age that isn't a number"
    if hours <= 0:
        return None, f"{name} needs a max age above zero"
    return BackupCheck(name, kind, target, hours), ""


def parse_checks(items: list[Any]) -> tuple[list[BackupCheck], list[str]]:
    checks, errors = [], []
    for item in items or []:
        c, err = parse_check(str(item))
        if c:
            checks.append(c)
        else:
            errors.append(err)
    return checks, errors


def remote_command(check: BackupCheck) -> str:
    """The read-only command run on anton for a check."""
    if check.kind == "file":
        return f"stat -c %Y {shlex.quote(check.target)}"
    if check.kind == "dir":
        return f"find {shlex.quote(check.target)} -type f -printf '%T@\\n' 2>/dev/null | sort -n | tail -1"
    if check.kind == "restic":
        repo = f" -r {shlex.quote(check.target)}" if check.target else ""
        return f"restic{repo} snapshots --latest 1 --json --no-lock"
    if check.kind == "command":
        return check.target
    raise ValueError(f"{check.kind} isn't run on the homelab")


def _fromiso(text: str) -> float | None:
    t = text.strip().replace(" ", "T", 1)
    if t.endswith("Z"):
        t = t[:-1] + "+00:00"
    # Trim fractions beyond microseconds (restic prints nanoseconds).
    t = re.sub(r"(\.\d{6})\d+", r"\1", t)
    t = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", t)
    try:
        d = dt.datetime.fromisoformat(t)
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.astimezone()  # naive times are taken as local time
    return d.timestamp()


_ISO_RE = re.compile(r"\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?)?(?:Z|[+-]\d{2}:?\d{2})?")


def parse_timestamp(text: str) -> float | None:
    """Find a time in a command's output: epoch seconds (or ms), or an ISO date.
    The last line that holds one wins (commands often print a header first)."""
    for line in reversed([ln.strip() for ln in (text or "").splitlines() if ln.strip()]):
        m = re.fullmatch(r"(\d{9,13})(?:\.\d+)?", line)
        if m:
            value = float(line)
            return value / 1000 if value > 1e12 else value
        iso = _ISO_RE.search(line)
        if iso:
            ts = _fromiso(iso.group(0))
            if ts is not None:
                return ts
        m = re.search(r"\b(\d{10})(?:\.\d+)?\b", line)
        if m:
            return float(m.group(1))
    return None


def parse_epoch(text: str) -> float | None:
    """Output of stat -c %Y or find -printf %T@: a single number."""
    for line in reversed((text or "").splitlines()):
        line = line.strip()
        if re.fullmatch(r"\d+(?:\.\d+)?", line):
            return float(line)
    return None


def parse_restic(text: str) -> float | None:
    start = (text or "").find("[")
    if start < 0:
        return None
    try:
        data = json.loads(text[start:])
    except json.JSONDecodeError:
        return None
    if not isinstance(data, list):
        return None
    times = [_fromiso(str(s.get("time", ""))) for s in data if isinstance(s, dict)]
    times = [t for t in times if t is not None]
    return max(times) if times else None


def parse_output(kind: str, text: str) -> float | None:
    if kind in ("file", "dir"):
        return parse_epoch(text)
    if kind == "restic":
        return parse_restic(text)
    return parse_timestamp(text)


def evaluate(check: BackupCheck, ts: float | None, now: float, error: str = "") -> Result:
    if ts is None:
        return Result(check.name, "error", None, check.max_age_hours, error or "no backup time found")
    age = (now - ts) / 3600
    if age < -1:
        return Result(check.name, "error", age, check.max_age_hours, "its time is in the future")
    age = max(0.0, age)
    state = "ok" if age <= check.max_age_hours else "late"
    return Result(check.name, state, age, check.max_age_hours)


def human_age(hours: float) -> str:
    if hours < 1:
        mins = int(round(hours * 60))
        return "just now" if mins < 2 else f"{mins} minutes ago"
    if hours < 48:
        h = int(round(hours))
        return f"{h} hour{'s' if h != 1 else ''} ago"
    days = int(round(hours / 24))
    return f"{days} days ago"


def _limit(hours: float) -> str:
    return f"{int(hours)} hours" if hours == int(hours) else f"{hours:g} hours"


def describe(r: Result) -> str:
    if r.state == "ok":
        return f"{r.name}: last ran {human_age(r.age_hours or 0)}, fine."
    if r.state == "late":
        return f"{r.name}: late, last ran {human_age(r.age_hours or 0)}, limit {_limit(r.max_age_hours)}."
    return f"{r.name}: couldn't check, {r.reason}."


def notice_text(results: list[Result]) -> str:
    bad = [r for r in results if not r.ok]
    if not bad:
        return ""
    head = "A backup needs a look. " if len(bad) == 1 else f"{len(bad)} backups need a look. "
    return head + " ".join(describe(r) for r in bad)


def seconds_until(hhmm: str, now: dt.datetime) -> float:
    try:
        h, m = (int(x) for x in str(hhmm).split(":"))
        if not (0 <= h < 24 and 0 <= m < 60):
            raise ValueError
    except ValueError:
        h, m = 9, 0
    target = now.replace(hour=h, minute=m, second=0, microsecond=0)
    if target <= now:
        target += dt.timedelta(days=1)
    return (target - now).total_seconds()


def local_mtime(path: str) -> float | None:
    """Newest modified time of a file, or of the newest file inside a folder."""
    p = Path(os.path.expanduser(path))
    if p.is_file():
        return p.stat().st_mtime
    if not p.is_dir():
        return None
    newest, seen = None, 0
    for root, _dirs, files in os.walk(p):
        for f in files:
            seen += 1
            if seen > 200_000:
                return newest
            try:
                t = os.stat(os.path.join(root, f)).st_mtime
            except OSError:
                continue
            newest = t if newest is None or t > newest else newest
    return newest


# -- the skill -----------------------------------------------------------------------------
class BackupGuardian(Skill):
    name = "backup_guardian"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.task: asyncio.Task | None = None
        self.last: list[Result] = []

    def _cfg(self, key: str) -> Any:
        return self.ctx.settings.get("backup", key)

    def checks(self) -> tuple[list[BackupCheck], list[str]]:
        checks, errors = parse_checks(list(self._cfg("checks") or []))
        cmd = str(self.ctx.settings.get("homelab", "immich_backup_cmd") or "").strip()
        if cmd and self._cfg("include_immich") and not any(c.kind == "command" and c.target == cmd for c in checks):
            checks.append(BackupCheck("Immich photos", "command", cmd, float(self._cfg("immich_max_age_hours"))))
        return checks, errors

    async def run_one(self, check: BackupCheck) -> Result:
        now = time.time()
        if check.kind == "local":
            try:
                ts = await asyncio.to_thread(local_mtime, check.target)
            except OSError as exc:
                return evaluate(check, None, now, f"I couldn't read it: {exc.strerror or exc}")
            return evaluate(check, ts, now, "the path isn't there" if ts is None else "")
        hl = homelab(self.ctx)
        if hl is None:
            return evaluate(check, None, now, "the homelab skill isn't loaded")
        code, out = await hl.ssh(remote_command(check), timeout=float(self._cfg("timeout_seconds")))
        ts = parse_output(check.kind, out) if code == 0 or check.kind == "dir" else None
        if ts is None:
            if code in (124, 255):
                why = f"{host_name(self.ctx)} didn't answer"
            elif code == 127 or "not found" in out.lower():
                why = f"{check.kind if check.kind == 'restic' else 'the command'} isn't on {host_name(self.ctx)}"
            elif check.kind == "dir":
                why = "the folder is empty or missing"
            elif check.kind == "file":
                why = "the file is missing"
            else:
                why = "no backup time in its output"
            return evaluate(check, None, now, why)
        return evaluate(check, ts, now)

    async def run_all(self) -> tuple[list[Result], list[str]]:
        checks, errors = self.checks()
        results = [await self.run_one(c) for c in checks]
        self.last = results
        return results, errors

    # -- daily watch --------------------------------------------------------------------------
    async def start(self) -> None:
        if self._cfg("daily"):
            self.task = asyncio.get_running_loop().create_task(self._daily())

    async def stop(self) -> None:
        if self.task:
            self.task.cancel()

    async def _daily(self) -> None:
        while True:
            await asyncio.sleep(seconds_until(str(self._cfg("check_time")), dt.datetime.now()))
            try:
                if self._cfg("daily"):
                    await self.daily_once()
            except Exception:  # noqa: BLE001 - try again tomorrow
                pass
            await asyncio.sleep(61)

    async def daily_once(self) -> str:
        """Run every check; raise a notice only when something is late or failing."""
        results, errors = await self.run_all()
        text = notice_text(results)
        if errors:
            text = (text + " " if text else "") + "Some backup checks in settings are wrong: " + "; ".join(errors[:3]) + "."
        if text:
            self.ctx.activity.record("backup", text)
            await self.ctx.notice(text, priority="high", kind="backup")
        return text

    # -- tool ----------------------------------------------------------------------------------
    @tool("backup_check", "Check now that the owner's backups ran recently (homelab files, folders, restic, "
          "Immich, and local paths). Only reads; never runs a backup.")
    async def backup_check(self) -> str:
        results, errors = await self.run_all()
        if not results and not errors:
            return "No backups are set up to check. Add them in Rose's settings under backup checks."
        lines = [describe(r) for r in results]
        if errors:
            lines.append("Settings problems: " + "; ".join(errors[:3]) + ".")
        self.ctx.show("backups", "\n".join(lines))
        return " ".join(lines)

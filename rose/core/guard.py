"""Asks first for anything risky, enforced in code.

Every action Rose can take goes through ``Guard.run``. Risky actions
(installing, deleting, admin rights, sending a message, buying, restarting a
service, shutting down, or any shell command that is not plainly read-only) show a short
plan and wait for your Allow. No answer within the time limit means Deny.
The AI cannot skip this: the check happens here, outside the AI.
"""

from __future__ import annotations

import asyncio
import enum
import re
import shlex
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from .activity import ActivityLog


class Risk(enum.IntEnum):
    SAFE = 0
    ASK = 1
    NEVER = 2


@dataclass
class Action:
    kind: str
    summary: str
    details: dict[str, Any] = field(default_factory=dict)
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])


ASK_KINDS = {
    "install", "uninstall", "delete", "sudo", "send_message", "buy", "restart_service",
    "power", "shell", "auto_send", "write_file_outside_home", "agent", "camera",
    "move_files", "post", "calendar_change", "email_draft", "apply_code", "record_call",
}

# Shell commands that are always asked about (kept for other modules; classify
# now asks about every shell command that isn't on the read-only allowlist).
_RISKY_SHELL = re.compile(
    r"(^|[\s;&|(])(sudo|doas|su|rm|rmdir|del|erase|rd|format|mkfs\S*|dd|shred|chmod|chown|"
    r"pacman|yay|paru|apt|apt-get|dnf|zypper|pip|pipx|npm|winget|choco|scoop|"
    r"systemctl|shutdown|reboot|poweroff|halt|kill|killall|pkill|taskkill|"
    r"curl|wget|iwr|Invoke-WebRequest|git\s+push|git\s+reset|docker\s+(rm|stop|restart|kill|system))\b",
    re.IGNORECASE,
)
_NEVER_SHELL = re.compile(
    r"(rm\s+-[a-z]*r[a-z]*f?\s+(/|~|\$HOME)(\s|$)|:\(\)\s*\{|mkfs\S*\s+/dev/(sd|nvme)|dd\s+.*of=/dev/(sd|nvme)|"
    r"Remove-Item\s+.*-Recurse.*C:\\\s*$|format\s+c:)",
    re.IGNORECASE,
)


# Read-only commands that may run without asking. Anything not on this list
# (or used with other arguments than listed here) waits for your Allow.
_READ_ONLY_ANY_ARGS = {
    "ls", "pwd", "whoami", "date", "uptime", "df", "du", "free", "uname", "cat", "head", "tail", "wc",
    "ps", "nproc", "lsblk", "which", "echo", "id", "groups", "sensors", "hostname", "nvidia-smi",
}
# Commands that are read-only only with these sub-commands.
_READ_ONLY_SUB = {
    "systemctl": {"status", "is-active", "is-enabled", "is-failed"},
    "git": {"status", "log", "diff", "show"},
    "docker": {"inspect"},
}
_READ_ONLY_EXACT = {
    ("top", "-bn1"), ("top", "-b", "-n1"), ("top", "-b", "-n", "1"),
    ("docker", "ps"), ("docker", "ps", "-a"), ("docker", "stats", "--no-stream"), ("docker", "version"),
    ("ip", "a"), ("ip", "addr"), ("ip", "address"), ("ip", "addr", "show"), ("ip", "r"), ("ip", "route"),
    ("ip", "link"), ("ip", "link", "show"), ("git", "branch"), ("git", "branch", "--show-current"),
}
# Shell features that can run hidden commands, redirect into files or start background jobs.
# A lone | or & is checked after splitting on && and ||. The bracket, glob, tilde, @ and %
# characters are here because the shell expands them AFTER this check: PowerShell runs
# "echo (Remove-Item ...)" and "@(...)"/"{...}", bash turns "~/.ss*/id_*" into a secret
# file's name, and cmd expands %VAR%. Any of them means: ask first.
_SHELL_META = ("$(", "`", ">", "<", "$", "(", ")", "@", "{", "}", "*", "?", "[", "]", "~", "%")
# Files whose contents should not be read out without asking (``environ`` covers
# /proc/<pid>/environ, and PowerShell's env: drive, which hold secret settings).
_SECRET_PATH = re.compile(r"(\.ssh|\.gnupg|id_rsa|id_ed25519|\.env\b|secrets?\.|shadow|\.netrc|\.pgpass|"
                          r"credentials|\.aws|\.kube|token|password|environ|\b(env|variable):)", re.IGNORECASE)
# Options that turn an otherwise read-only command into one that writes or changes something.
_UNSAFE_OPTS = {
    "git": ("--output", "-o", "--ext-diff", "--textconv"),
    "date": ("-s", "--set"),
    "sensors": ("-s", "--set"),
}


def _command_word(word: str) -> str:
    """``/bin/rm`` or ``\\rm`` -> ``rm``."""
    return word.lstrip("\\").rsplit("/", 1)[-1]


def _ps_shows_env(arg: str) -> bool:
    """BSD-style ``e`` (``ps e``, ``ps auxe``, ``ps eww``), ``-E`` (macOS) or any env column."""
    if "env" in arg.lower():
        return True
    if arg.startswith("--"):
        return False
    if arg.startswith("-"):
        return "E" in arg[1:]  # "-e"/"-ef" (all processes) is fine, "-E" shows the environment
    return "e" in arg.lower()  # BSD options without a dash: "e" adds the environment


def _part_is_read_only(part: str) -> bool:
    if "|" in part or "&" in part:
        return False  # a pipe or a background job
    try:
        words = shlex.split(part, posix=True)
    except ValueError:
        return False
    if not words:
        return True
    first = words[0].lstrip("\\")
    cmd = _command_word(words[0])
    if first not in (cmd, f"/bin/{cmd}", f"/usr/bin/{cmd}", f"/usr/local/bin/{cmd}"):
        return False  # a program from some other folder could be anything
    args = words[1:]
    if any(_SECRET_PATH.search(a) for a in args):
        return False
    bad = _UNSAFE_OPTS.get(cmd, ())
    if any(a == o or a.startswith(o + "=") or (len(o) == 2 and a.startswith(o)) for a in args for o in bad):
        return False
    if cmd == "hostname" and any(not a.startswith("-") or a in ("-F", "--file", "-b", "--boot") for a in args):
        return False  # "hostname NAME" renames the computer
    if cmd == "ps" and any(_ps_shows_env(a) for a in args):
        return False  # "ps e", "ps eww", "ps -E" print every program's environment (secrets)
    if cmd == "nvidia-smi" and any(not (a in ("-q", "-L", "--query") or a.startswith(("--query-", "--format=")))
                                   for a in args):
        return False  # other options change GPU settings
    if cmd in _READ_ONLY_ANY_ARGS:
        return True
    if cmd in _READ_ONLY_SUB and args and args[0] in _READ_ONLY_SUB[cmd]:
        return True
    return (cmd, *args) in _READ_ONLY_EXACT


def shell_is_read_only(cmd: str) -> bool:
    """True only when every part of ``cmd`` (split on ; && || and new lines) is
    a known read-only command with no redirect, pipe or command substitution."""
    if not cmd.strip() or any(m in cmd for m in _SHELL_META):
        return False
    parts = re.split(r"&&|\|\||;|\n|\r", cmd)
    return all(_part_is_read_only(p) for p in parts)


def classify(action: Action) -> Risk:
    if action.kind == "shell":
        cmd = str(action.details.get("command", ""))
        if _NEVER_SHELL.search(cmd):
            return Risk.NEVER
        if action.details.get("code"):
            return Risk.ASK  # code Rose wrote herself always waits for your Allow
        folder = str(action.details.get("folder") or action.details.get("cwd") or "")
        if folder and (_SECRET_PATH.search(folder) or "~" in folder or folder.lstrip().startswith("/proc")):
            return Risk.ASK  # "cat config" inside ~/.ssh reads a secret just the same
        # Only a strict read-only allowlist runs without asking; everything
        # else (including anything _RISKY_SHELL names) waits for your Allow.
        return Risk.SAFE if shell_is_read_only(cmd) else Risk.ASK
    if action.kind in ASK_KINDS:
        return Risk.ASK
    return Risk.SAFE


Approver = Callable[[Action], Awaitable[bool | None]]


class Guard:
    """Runs actions, asking you first when they are risky."""

    def __init__(self, activity: ActivityLog, timeout: float = 60.0) -> None:
        self.activity = activity
        self.timeout = timeout
        self._approvers: list[Approver] = []
        self._pending: dict[str, asyncio.Future[bool]] = {}
        # Told when a question closes (answered anywhere, or timed out), so
        # every place that showed it can take it down.
        self.closed_listeners: list[Callable[[str], None]] = []

    def add_approver(self, approver: Approver) -> None:
        """Approvers show the question somewhere (notch, voice, Telegram)."""
        self._approvers.append(approver)

    def answer(self, action_id: str, allowed: bool) -> bool:
        """Called when you press Allow or Deny anywhere."""
        fut = self._pending.get(action_id)
        if fut and not fut.done():
            fut.set_result(allowed)
            return True
        return False

    @property
    def pending(self) -> list[str]:
        return [k for k, f in self._pending.items() if not f.done()]

    async def approve(self, action: Action) -> bool:
        risk = classify(action)
        if risk is Risk.SAFE:
            return True
        if risk is Risk.NEVER:
            self.activity.record("blocked", f"Refused: {action.summary}", **action.details)
            return False
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[bool] = loop.create_future()
        self._pending[action.id] = fut
        try:
            for approver in self._approvers:
                loop.create_task(self._ask_one(approver, action))
            try:
                allowed = await asyncio.wait_for(asyncio.shield(fut), self.timeout)
            except asyncio.TimeoutError:
                allowed = False
        finally:
            self._pending.pop(action.id, None)
            for listener in list(self.closed_listeners):
                try:
                    listener(action.id)
                except Exception:  # noqa: BLE001
                    pass
        self.activity.record("approval", f"{'Allowed' if allowed else 'Denied'}: {action.summary}")
        return allowed

    async def _ask_one(self, approver: Approver, action: Action) -> None:
        try:
            result = await approver(action)
        except Exception:  # noqa: BLE001 - one broken approver must not block the others
            return
        if result is not None:
            self.answer(action.id, bool(result))

    async def run(self, action: Action, fn: Callable[[], Awaitable[Any]]) -> tuple[bool, Any]:
        """Approve, then run ``fn``. Returns ``(ran, result)``."""
        if not await self.approve(action):
            return False, None
        result = await fn()
        self.activity.record(action.kind, action.summary, **action.details)
        return True, result

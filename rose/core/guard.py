"""Asks first for anything risky, enforced in code.

Every action Rose can take goes through ``Guard.run``. Risky actions
(installing, deleting, admin rights, sending a message, buying, restarting a
service, shutting down, or a shell command that looks dangerous) show a short
plan and wait for your Allow. No answer within the time limit means Deny.
The AI cannot skip this: the check happens here, outside the AI.
"""

from __future__ import annotations

import asyncio
import enum
import re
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

# Shell commands that are always asked about.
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


def classify(action: Action) -> Risk:
    if action.kind == "shell" and action.details.get("code"):
        return Risk.ASK  # code Rose wrote herself always waits for your Allow
    if action.kind == "shell":
        cmd = str(action.details.get("command", ""))
        if _NEVER_SHELL.search(cmd):
            return Risk.NEVER
        return Risk.ASK if _RISKY_SHELL.search(cmd) or any(c in cmd for c in (">", "|")) else Risk.SAFE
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

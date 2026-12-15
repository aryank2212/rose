"""Small shared helper: reach the owner's own Telegram chat through the phone skill.

The phone skill only ever sends to the owner's own chat id, so nothing here
can reach anyone else. When the phone skill isn't running, callers fall back
to a high-priority notice on the laptop.
"""

from __future__ import annotations

import logging
from typing import Any

log = logging.getLogger("rose.owner_ping")


def owner_phone(ctx: Any) -> Any:
    """The running phone skill, or None if Telegram isn't set up."""
    sm = ctx.extras.get("skill_manager")
    phone = sm.skills.get("phone") if sm is not None else None
    if phone is None or getattr(phone, "client", None) is None or not getattr(phone, "owner_chat", 0):
        return None
    return phone


def _host_ping(ctx: Any) -> Any:
    """Inside Rose 1.1 the host can text the owner's own chat with its own bot (``extras["owner_ping"]``)."""
    ping = ctx.extras.get("owner_ping")
    ready = getattr(ping, "ready", None)
    if ping is None or (callable(ready) and not ready()):
        return None
    return ping


def reachable(ctx: Any) -> bool:
    """Can a ping reach the owner's phone at all (the phone skill, or the host's own bot)?"""
    return owner_phone(ctx) is not None or _host_ping(ctx) is not None


async def ping_owner(ctx: Any, text: str) -> bool:
    """Send text to the owner's own Telegram chat. True when it went out."""
    phone = owner_phone(ctx)
    host = _host_ping(ctx) if phone is None else None
    if phone is None and host is None:
        return False
    try:
        if phone is not None:
            await phone.send(text)
            return True
        return bool(await host(text))
    except Exception as exc:  # noqa: BLE001 - never let a failed ping crash a watcher
        log.warning("Telegram ping failed: %s", type(exc).__name__)
        return False


def spoken_clock(hour: int, minute: int) -> str:
    """7:42 PM style, without strftime's platform-specific flags."""
    return f"{hour % 12 or 12}:{minute:02d} {'AM' if hour < 12 else 'PM'}"

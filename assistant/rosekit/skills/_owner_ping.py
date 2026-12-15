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


async def ping_owner(ctx: Any, text: str) -> bool:
    """Send text to the owner's own Telegram chat. True when it went out."""
    phone = owner_phone(ctx)
    if phone is None:
        return False
    try:
        await phone.send(text)
        return True
    except Exception as exc:  # noqa: BLE001 - never let a failed ping crash a watcher
        log.warning("Telegram ping failed: %s", type(exc).__name__)
        return False


def spoken_clock(hour: int, minute: int) -> str:
    """7:42 PM style, without strftime's platform-specific flags."""
    return f"{hour % 12 or 12}:{minute:02d} {'AM' if hour < 12 else 'PM'}"

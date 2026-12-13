"""The shared context every part of Rose receives."""

from __future__ import annotations

import asyncio
import logging
import sys
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from .activity import ActivityLog
from .bus import Bus
from .guard import Guard
from .settings import Settings
from .state import VoiceState
from .tools import ToolBox

if TYPE_CHECKING:
    from ..brain.base import Brain
    from ..desktop.base import Desktop
    from ..messaging.hub import MessagingHub

log = logging.getLogger("rose")


def current_platform() -> str:
    if sys.platform.startswith("win"):
        return "windows"
    if sys.platform == "darwin":
        return "mac"
    return "linux"


SpeakFn = Callable[[str], Awaitable[None]]
ShowFn = Callable[[str, str], None]


@dataclass
class Context:
    settings: Settings
    bus: Bus = field(default_factory=Bus)
    activity: ActivityLog = field(default_factory=ActivityLog)
    state: VoiceState = field(default_factory=VoiceState)
    platform: str = field(default_factory=current_platform)
    guard: Guard = None  # type: ignore[assignment]
    tools: ToolBox = None  # type: ignore[assignment]
    brain: "Brain | None" = None
    desktop: "Desktop | None" = None
    messaging: "MessagingHub | None" = None
    _speak: SpeakFn | None = None
    _show: ShowFn | None = None
    extras: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.guard is None:
            self.guard = Guard(self.activity)
        if self.tools is None:
            self.tools = ToolBox(self.guard)

    @property
    def owner(self) -> str:
        return self.settings.get("owner", "name")

    # -- output ------------------------------------------------------------
    def set_voice(self, speak: SpeakFn) -> None:
        self._speak = speak

    def set_screen(self, show: ShowFn) -> None:
        self._show = show

    async def say(self, text: str) -> None:
        """Speak in English (the voice layer enforces the English-only rule)."""
        if self._speak is not None:
            await self._speak(text)
        else:
            log.info("Rose: %s", text)
        self.show("rose", text)

    def show(self, kind: str, text: str) -> None:
        if self._show is not None:
            try:
                self._show(kind, text)
            except Exception:  # noqa: BLE001
                log.exception("Screen update failed")

    def later(self, seconds: float, text: str) -> asyncio.Task[None]:
        async def run() -> None:
            await asyncio.sleep(seconds)
            await self.bus.emit("notice", text=text, priority="high")

        return asyncio.get_running_loop().create_task(run())

"""A small async event bus.

Every part of Rose talks through events instead of calling each other
directly. A skill that crashes while handling an event is logged and
skipped; it cannot take the rest of Rose down.
"""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

log = logging.getLogger("rose.bus")

Handler = Callable[["Event"], Awaitable[None] | None]


@dataclass
class Event:
    name: str
    data: dict[str, Any] = field(default_factory=dict)
    source: str = "rose"

    def __getitem__(self, key: str) -> Any:
        return self.data[key]

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)


class Bus:
    def __init__(self) -> None:
        self._handlers: dict[str, list[Handler]] = defaultdict(list)
        self._history: list[Event] = []
        self.keep_history = False

    def on(self, name: str, handler: Handler) -> Callable[[], None]:
        """Subscribe to an event. ``"*"`` receives every event."""
        self._handlers[name].append(handler)

        def off() -> None:
            if handler in self._handlers[name]:
                self._handlers[name].remove(handler)

        return off

    async def emit(self, name: str, /, source: str = "rose", **data: Any) -> Event:
        event = Event(name=name, data=data, source=source)
        if self.keep_history:
            self._history.append(event)
        for handler in list(self._handlers.get(name, ())) + list(self._handlers.get("*", ())):
            try:
                result = handler(event)
                if asyncio.iscoroutine(result):
                    await result
            except Exception:  # noqa: BLE001 - one bad handler must not stop the rest
                log.exception("Handler for %s failed", name)
        return event

    def emit_soon(self, name: str, /, source: str = "rose", **data: Any) -> None:
        """Fire an event from synchronous code (for example a UI thread)."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop and loop.is_running():
            loop.create_task(self.emit(name, source, **data))
        else:
            asyncio.run(self.emit(name, source, **data))

    @property
    def history(self) -> list[Event]:
        return list(self._history)

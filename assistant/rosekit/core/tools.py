"""Tools: the actions the brain may ask for.

A tool is a plain async function with a name, a one-line description and a
JSON-schema for its arguments. ``ToolBox.call`` runs it, passing risky ones
through the guard first. Owner-only settings have no tool at all, so the AI
has no way to switch on the auto-texter or the webcam.
"""

from __future__ import annotations

import inspect
import json
import logging
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from .guard import Action, Guard

log = logging.getLogger("rose.tools")

Handler = Callable[..., Awaitable[Any]]


@dataclass
class Tool:
    name: str
    description: str
    handler: Handler
    parameters: dict[str, Any] = field(default_factory=lambda: {"type": "object", "properties": {}})
    # Guard kind: when set, the call is shown to you for Allow/Deny when risky.
    action_kind: str | None = None
    summarize: Callable[[dict[str, Any]], str] | None = None
    owner_skill: str = ""

    def declaration(self) -> dict[str, Any]:
        return {"name": self.name, "description": self.description, "parameters": self.parameters}


def tool(
    name: str,
    description: str,
    properties: dict[str, Any] | None = None,
    required: list[str] | None = None,
    action_kind: str | None = None,
    summarize: Callable[[dict[str, Any]], str] | None = None,
) -> Callable[[Handler], Handler]:
    """Decorator that marks a skill method as a tool."""

    def wrap(fn: Handler) -> Handler:
        fn.__rose_tool__ = {  # type: ignore[attr-defined]
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties or {},
                "required": required or [],
            },
            "action_kind": action_kind,
            "summarize": summarize,
        }
        return fn

    return wrap


def collect(obj: Any, owner_skill: str = "") -> list[Tool]:
    tools = []
    # Look at the class without running properties (a property may need
    # something that isn't set up yet, and must not stop the skill loading).
    for name in dir(type(obj)):
        raw = inspect.getattr_static(obj, name, None)
        meta = getattr(raw, "__rose_tool__", None)
        if meta:
            tools.append(Tool(handler=getattr(obj, name), owner_skill=owner_skill, **meta))
    return tools


FORBIDDEN_TOOL_WORDS = (
    "owner_only", "auto_texter", "reply_style", "set_webcam", "enable_webcam", "webcam_on", "allow_webcam",
)


class ToolBox:
    def __init__(self, guard: Guard) -> None:
        self.guard = guard
        self._tools: dict[str, Tool] = {}
        # Called after every finished tool call with (name, args, result).
        # Used by "teach by doing" and the activity view.
        self.listeners: list[Callable[[str, dict[str, Any], str], None]] = []

    def add(self, t: Tool) -> None:
        lowered = t.name.lower()
        if any(word in lowered for word in FORBIDDEN_TOOL_WORDS):
            raise ValueError(f"Tool {t.name} touches an owner-only switch; that is not allowed.")
        self._tools[t.name] = t

    def remove_skill(self, skill: str) -> None:
        for name in [n for n, t in self._tools.items() if t.owner_skill == skill]:
            del self._tools[name]

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    @property
    def names(self) -> list[str]:
        return sorted(self._tools)

    def declarations(self) -> list[dict[str, Any]]:
        return [t.declaration() for t in self._tools.values()]

    async def call(self, name: str, args: dict[str, Any] | str | None) -> str:
        t = self._tools.get(name)
        if t is None:
            return f"There is no tool called {name}."
        if isinstance(args, str):
            try:
                args = json.loads(args) if args.strip() else {}
            except json.JSONDecodeError:
                return f"The arguments for {name} were not valid JSON."
        args = dict(args or {})
        allowed_args = set(t.parameters.get("properties", {}))
        args = {k: v for k, v in args.items() if k in allowed_args}
        missing = [k for k in t.parameters.get("required", []) if k not in args]
        if missing:
            return f"{name} needs: {', '.join(missing)}."

        async def run() -> Any:
            return await t.handler(**args)

        try:
            if t.action_kind:
                summary = t.summarize(args) if t.summarize else f"{name} {json.dumps(args, ensure_ascii=False)}"
                ran, result = await self.guard.run(Action(t.action_kind, summary, dict(args)), run)
                if not ran:
                    return "Not done: you didn't allow it."
            else:
                result = await run()
        except Exception as exc:  # noqa: BLE001 - the brain gets a readable error
            log.exception("Tool %s failed", name)
            on_fail = getattr(self, "on_fail", None)
            if on_fail:
                try:
                    on_fail(name)
                except Exception:  # noqa: BLE001, S110
                    pass
            return f"{name} failed: {exc}"
        text = "Done." if result is None else (
            result if isinstance(result, str) else json.dumps(result, ensure_ascii=False, default=str))
        for listener in list(self.listeners):
            try:
                listener(name, args, text)
            except Exception:  # noqa: BLE001
                log.exception("Tool listener failed")
        return text


class ToolView:
    """A smaller toolbox: only some tools are visible and callable.

    Used for guest voices: a friend can ask for music or the weather, and
    nothing else exists for them, so no wording can reach your messages.
    """

    def __init__(self, box: ToolBox, allowed: set[str]) -> None:
        self.box = box
        self.allowed = set(allowed)
        self.listeners = box.listeners

    @property
    def names(self) -> list[str]:
        return [n for n in self.box.names if n in self.allowed]

    def get(self, name: str) -> Tool | None:
        return self.box.get(name) if name in self.allowed else None

    def declarations(self) -> list[dict[str, Any]]:
        return [t.declaration() for n in self.names if (t := self.box.get(n))]

    async def call(self, name: str, args: dict[str, Any] | str | None) -> str:
        if name not in self.allowed:
            return f"{name} isn't available to guests."
        return await self.box.call(name, args)

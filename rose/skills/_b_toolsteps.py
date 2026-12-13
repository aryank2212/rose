"""Shared, pure helpers for protocols and the agent squad: reading JSON out of a
brain reply and checking that a planned tool step is real and allowed.

No Skill subclass lives here, so the skill loader skips this module."""

from __future__ import annotations

import json
import re
from typing import Any

# Tools a planned step may never call: anything that runs protocols or squads
# (no recursion), and routines (a routine could start a protocol).
BLOCKED_PREFIXES = ("protocol_", "squad_")
BLOCKED_TOOLS = {"run_routine", "start_teaching", "done_teaching"}
BLOCKED_KINDS = {"auto_send"}
MAX_STEPS = 20


def extract_json(text: str) -> Any:
    """Pull the first JSON value (object or list) out of a brain reply.

    Handles code fences and chatter around the JSON. Raises ValueError when
    there is nothing readable."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("empty reply")
    body = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", body, re.DOTALL | re.IGNORECASE)
    if fence:
        body = fence.group(1).strip()
    try:
        return json.loads(body)
    except json.JSONDecodeError:
        pass
    decoder = json.JSONDecoder()
    for i, ch in enumerate(body):
        if ch in "[{":
            try:
                value, _ = decoder.raw_decode(body[i:])
                return value
            except json.JSONDecodeError:
                continue
    raise ValueError("no JSON found")


def build_catalog(tools: Any) -> dict[str, dict[str, Any]]:
    """A plain description of the toolbox: name -> kind, properties, required."""
    out: dict[str, dict[str, Any]] = {}
    for name in tools.names:
        t = tools.get(name)
        if t is None:
            continue
        params = t.parameters or {}
        out[name] = {
            "action_kind": t.action_kind,
            "properties": dict(params.get("properties", {})),
            "required": list(params.get("required", [])),
            "description": t.description,
        }
    return out


def is_blocked(name: str, catalog: dict[str, dict[str, Any]]) -> str:
    """Return a reason when a step may not call this tool, else ''."""
    if name in BLOCKED_TOOLS or name.startswith(BLOCKED_PREFIXES):
        return f"{name} can't be used inside a protocol or squad."
    meta = catalog.get(name)
    if meta is None:
        return f"there's no tool called {name}"
    if meta.get("action_kind") in BLOCKED_KINDS:
        return f"{name} sends things automatically, so it isn't allowed here."
    return ""


def allowed_tool_names(catalog: dict[str, dict[str, Any]]) -> list[str]:
    return sorted(n for n in catalog if not is_blocked(n, catalog))


def validate_step(step: Any, catalog: dict[str, dict[str, Any]]) -> tuple[dict[str, Any] | None, str]:
    """Check one step. Returns (clean step, '') or (None, reason)."""
    if not isinstance(step, dict):
        return None, "a step wasn't a tool call"
    name = step.get("tool")
    if not isinstance(name, str) or not name.strip():
        return None, "a step had no tool name"
    name = name.strip()
    reason = is_blocked(name, catalog)
    if reason:
        return None, reason
    args = step.get("args", {})
    if args is None:
        args = {}
    if not isinstance(args, dict):
        return None, f"the arguments for {name} weren't a list of named values"
    props = catalog[name].get("properties", {})
    args = {k: v for k, v in args.items() if k in props}
    missing = [k for k in catalog[name].get("required", []) if k not in args]
    if missing:
        return None, f"{name} needs {', '.join(missing)}"
    clean: dict[str, Any] = {"tool": name, "args": args}
    say = step.get("say")
    if isinstance(say, str) and say.strip():
        clean["say"] = say.strip()[:200]
    return clean, ""


def validate_steps(steps: Any, catalog: dict[str, dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    """Check a whole list. Any problem means the list is refused (problems are returned)."""
    if isinstance(steps, dict) and isinstance(steps.get("steps"), list):
        steps = steps["steps"]
    if not isinstance(steps, list) or not steps:
        return [], ["there were no steps"]
    if len(steps) > MAX_STEPS:
        return [], [f"that's more than {MAX_STEPS} steps"]
    clean, problems = [], []
    for step in steps:
        ok, why = validate_step(step, catalog)
        if ok is None:
            problems.append(why)
        else:
            clean.append(ok)
    return clean, problems


def tool_menu(catalog: dict[str, dict[str, Any]], limit: int = 400) -> str:
    """Allowed tools with their description and argument names, for a system prompt."""
    lines = []
    for name in allowed_tool_names(catalog)[:limit]:
        meta = catalog[name]
        args = ", ".join(meta.get("properties", {})) or "no arguments"
        lines.append(f"- {name}({args}): {str(meta.get('description', ''))[:140]}")
    return "\n".join(lines)


def first_sentence(text: str, limit: int = 140) -> str:
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    m = re.match(r"(.+?[.!?])(\s|$)", text)
    out = m.group(1) if m else text
    return out if len(out) <= limit else out[: limit - 3].rstrip() + "..."

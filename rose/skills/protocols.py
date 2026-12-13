"""Protocols: named lists of steps, like "House Party protocol" or "Night protocol".

"Rose, initiate night protocol" counts down, then runs each step through the
normal toolbox, so anything risky still asks you first. "Abort" stops it.
New protocols are described in plain speech and turned into steps by the
brain; every step is checked against the real tool list before saving."""

from __future__ import annotations

import asyncio
import re
from typing import Any

from ..core import paths
from ..core.jobs import get_jobs
from ..core.skills import Skill
from ..core.textio import JsonFile
from ..core.tools import tool
from ._b_toolsteps import build_catalog, extract_json, tool_menu, validate_step, validate_steps

BUILTIN: dict[str, list[dict[str, Any]]] = {
    "focus": [
        {"tool": "volume", "args": {"level": 30}, "say": "Volume to thirty."},
        {"tool": "open_app", "args": {"name": "${focus_app}"}, "say": "Opening your focus app."},
        {"tool": "start_focus", "args": {"minutes": 50}, "say": "Focus timer on."},
    ],
    "night": [
        {"tool": "volume", "args": {"level": 15}, "say": "Volume down."},
        {"tool": "brightness", "args": {"level": 30}, "say": "Dimming the screen."},
    ],
}

_PLACEHOLDER = re.compile(r"\$\{(\w+)\}")


# -- pure helpers ------------------------------------------------------------------------
def normalize_name(name: str) -> str:
    """'The House Party Protocol' -> 'house party'."""
    text = re.sub(r"[^\w\s-]", " ", str(name or "").lower())
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"^(the|my)\s+", "", text)
    text = re.sub(r"\s*\bprotocol\b$", "", text).strip()
    return text


def fill_placeholders(args: dict[str, Any], values: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """Replace ${key} in string args with values. Returns (args, complete);
    complete is False when a placeholder had no value (the step is skipped)."""
    out, complete = {}, True
    for key, val in args.items():
        if isinstance(val, str):
            def repl(m: re.Match) -> str:
                nonlocal complete
                got = str(values.get(m.group(1), "") or "")
                if not got:
                    complete = False
                return got
            val = _PLACEHOLDER.sub(repl, val)
        out[key] = val
    return out, complete


def pretty_tool(name: str) -> str:
    return name.replace("_", " ")


def step_line(index: int, total: int, step: dict[str, Any]) -> str:
    return step.get("say") or f"Step {index} of {total}: {pretty_tool(step['tool'])}."


def countdown_text(name: str, seconds: int) -> list[str]:
    if seconds <= 0:
        return [f"Initiating {name} protocol."]
    nums = ", ".join(str(n) for n in range(seconds, 0, -1))
    return [f"Initiating {name} protocol in {nums}."]


def outcome_line(name: str, results: list[tuple[str, str]]) -> str:
    """results: (tool, result text). Spoken one-line wrap-up."""
    bad = [t for t, r in results if r.startswith("Not done") or " failed:" in r[:120]
           or r.startswith("There is no tool") or r.startswith("Skipped")]
    if not results:
        return f"The {name} protocol had nothing to do."
    if not bad:
        return f"{name.capitalize()} protocol complete."
    names = ", ".join(pretty_tool(t) for t in bad[:3])
    return f"{name.capitalize()} protocol finished, but {len(bad)} step{'s' if len(bad) > 1 else ''} didn't go through: {names}."


def describe_protocols(data: dict[str, list]) -> str:
    if not data:
        return "You have no protocols yet."
    parts = [f"{n} ({len(s)} step{'s' if len(s) != 1 else ''})" for n, s in sorted(data.items())]
    return "Your protocols: " + ", ".join(parts) + "."


SAVE_SYSTEM = (
    "You turn the owner's spoken description of a routine into tool steps for a voice assistant.\n"
    "Use ONLY these tools, with these argument names:\n{menu}\n\n"
    'Reply with only a JSON list, no other text. Each item is {{"tool": "name", "args": {{...}}, '
    '"say": "a short spoken line"}}. Keep it to the steps described, in order. '
    "If something can't be done with these tools, leave it out."
)


class Protocols(Skill):
    name = "protocols"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.file = JsonFile(paths.data_dir() / "protocols.json", BUILTIN)
        self.running: asyncio.Task | None = None
        self.running_name = ""
        self.job_id: int | None = None

    async def stop(self) -> None:
        if self.running and not self.running.done():
            self.running.cancel()

    def _cfg(self, key: str) -> Any:
        return self.ctx.settings.get("protocols", key)

    def _load(self) -> dict[str, list]:
        data = self.file.load()
        return data if isinstance(data, dict) else {}

    # -- run ------------------------------------------------------------------------------
    @tool("protocol_run", "Run a saved protocol (a named list of steps), e.g. 'house party' or 'night'.",
          {"name": {"type": "string", "description": "Protocol name, e.g. night"}}, ["name"])
    async def protocol_run(self, name: str) -> str:
        key = normalize_name(name)
        data = self._load()
        if key not in data:
            known = ", ".join(sorted(data)) or "none yet"
            return f"I don't have a {key} protocol. Saved ones: {known}."
        if self.running and not self.running.done():
            return f"The {self.running_name} protocol is still running. Say abort to stop it first."
        steps = list(data[key])
        self.running_name = key
        job = get_jobs(self.ctx).add(f"{key.capitalize()} protocol")
        self.job_id = job.id
        self.running = self.ctx.task(self._run(key, steps, job.id))
        job.task = self.running
        return f"Starting the {key} protocol. Say abort to stop it."

    async def _run(self, key: str, steps: list[dict[str, Any]], job_id: int) -> None:
        board = get_jobs(self.ctx)
        results: list[tuple[str, str]] = []
        try:
            seconds = max(0, min(int(self._cfg("countdown")), 10))
            for line in countdown_text(key, seconds):
                await self.ctx.say(line)
            await asyncio.sleep(0.4 * seconds)  # short beat after the spoken count
            catalog = build_catalog(self.ctx.tools)
            values = {"focus_app": self._cfg("focus_app")}
            total = len(steps)
            for i, raw in enumerate(steps, 1):
                step, why = validate_step(raw, catalog)
                tool_name = raw.get("tool", "?") if isinstance(raw, dict) else "?"
                if step is None:
                    results.append((str(tool_name), f"Skipped: {why}"))
                    continue
                args, complete = fill_placeholders(step["args"], values)
                if not complete:
                    results.append((step["tool"], "Skipped: a setting it needs is empty."))
                    board.progress(job_id, i / total, f"skipped {pretty_tool(step['tool'])}")
                    continue
                await self.ctx.say(step_line(i, total, step))
                board.progress(job_id, (i - 0.5) / total, pretty_tool(step["tool"]))
                result = await self.ctx.tools.call(step["tool"], args)
                results.append((step["tool"], result))
                board.progress(job_id, i / total, pretty_tool(step["tool"]))
                await asyncio.sleep(max(0.0, float(self._cfg("step_pause"))))
            # A skipped placeholder step is a setting gap, not a failure worth alarming about.
            real = [(t, r) for t, r in results if not r.startswith("Skipped: a setting")]
            line = outcome_line(key, real)
            board.finish(job_id, "done" if line.endswith("complete.") else "failed", line)
            self.ctx.activity.record("protocol", line)
            await self.ctx.say(line)
        except asyncio.CancelledError:
            board.finish(job_id, "cancelled", "aborted")
            raise

    @tool("protocol_abort", "Abort the protocol that is running right now.")
    async def protocol_abort(self) -> str:
        if not self.running or self.running.done():
            return "No protocol is running."
        name = self.running_name
        self.running.cancel()
        if self.job_id is not None:
            get_jobs(self.ctx).finish(self.job_id, "cancelled", "aborted")
        self.running = None
        self.running_name = ""
        return f"{name.capitalize()} protocol aborted." if name else "Protocol aborted."

    # -- manage ---------------------------------------------------------------------------
    @tool("protocol_list", "List the saved protocols.")
    async def protocol_list(self) -> str:
        return describe_protocols(self._load())

    @tool("protocol_save",
          "Save a new protocol from a spoken description of its steps, e.g. name 'house party', "
          "steps 'volume 70, open Spotify, play music'.",
          {"name": {"type": "string"}, "steps_description": {"type": "string"}}, ["name", "steps_description"])
    async def protocol_save(self, name: str, steps_description: str) -> str:
        key = normalize_name(name)
        if not key:
            return "What should the protocol be called?"
        if self.ctx.brain is None:
            return "I need the brain switched on to turn that into steps."
        catalog = build_catalog(self.ctx.tools)
        system = SAVE_SYSTEM.format(menu=tool_menu(catalog))
        try:
            reply = await self.ctx.brain.complete(
                f"Protocol name: {key}\nSteps described by the owner: {steps_description}", system=system)
            raw = extract_json(reply)
        except Exception:  # noqa: BLE001 - brain down or unreadable reply
            return "I couldn't turn that into steps. Try saying the steps more simply."
        steps, problems = validate_steps(raw, catalog)
        if problems:
            return f"I didn't save it: {problems[0]}."
        data = self._load()
        existed = key in data
        data[key] = steps
        self.file.save(data)
        names = ", ".join(pretty_tool(s["tool"]) for s in steps)
        return f"{'Updated' if existed else 'Saved'} the {key} protocol with {len(steps)} steps: {names}."

    @tool("protocol_delete", "Delete a saved protocol.", {"name": {"type": "string"}}, ["name"])
    async def protocol_delete(self, name: str) -> str:
        key = normalize_name(name)
        data = self._load()
        if key not in data:
            return f"There's no {key} protocol."
        old = data.pop(key)
        self.file.save(data)

        async def restore() -> str:
            current = self._load()
            current[key] = old
            self.file.save(current)
            return f"The {key} protocol is back."

        self.ctx.undo.push(f"deleting the {key} protocol", restore)
        return f"Deleted the {key} protocol."


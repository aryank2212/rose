"""Teach by doing: "Rose, watch me. Call this study mode." Then you ask for
things one by one (open Obsidian, play lo-fi, volume 30, start focus for 50
minutes). "Done teaching" saves it, and "study mode" replays every step."""

from __future__ import annotations

import json
from typing import Any

from ..core import paths
from ..core.skills import Skill
from ..core.tools import tool

# Never recorded: sending, risky, or about macros themselves.
SKIP = {"start_teaching", "done_teaching", "run_routine", "list_routines", "delete_routine",
        "send_message", "send_draft", "send_later", "run_command", "hand_to_agent", "restart_container",
        "restart_tunnel", "look_at_screen", "look_through_camera"}


class Macros(Skill):
    name = "macros"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.file = paths.data_dir() / "routines.json"
        self.recording: str | None = None
        self.steps: list[dict[str, Any]] = []

    def _load(self) -> dict[str, list[dict[str, Any]]]:
        try:
            return json.loads(self.file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save(self, data: dict) -> None:
        self.file.write_text(json.dumps(data, indent=1), encoding="utf-8")

    async def start(self) -> None:
        self.ctx.tools.listeners.append(self._heard)

    async def stop(self) -> None:
        if self._heard in self.ctx.tools.listeners:
            self.ctx.tools.listeners.remove(self._heard)

    def _heard(self, name: str, args: dict[str, Any], result: str) -> None:
        if self.recording and name not in SKIP and "failed" not in result[:80].lower():
            self.steps.append({"tool": name, "args": args})

    @tool("start_teaching", "Start recording a routine: the owner's next requests become its steps.",
          {"name": {"type": "string"}}, ["name"])
    async def start_teaching(self, name: str) -> str:
        self.recording, self.steps = name.strip().lower(), []
        self.ctx.show("mode", f"Learning: {name}")
        return f"I'm watching. Ask for each step, then say done teaching."

    @tool("done_teaching", "Stop recording and save the routine.")
    async def done_teaching(self) -> str:
        if not self.recording:
            return "I wasn't learning anything."
        name, steps = self.recording, self.steps
        self.recording, self.steps = None, []
        if not steps:
            return "I didn't see any steps, so I saved nothing."
        data = self._load()
        data[name] = steps
        self._save(data)
        return f"Saved {name} with {len(steps)} steps. Say run {name} any time."

    @tool("run_routine", "Run a routine the owner taught, by name.", {"name": {"type": "string"}}, ["name"])
    async def run_routine(self, name: str) -> str:
        data = self._load()
        key = name.strip().lower()
        if key not in data:
            close = [k for k in data if key in k or k in key]
            if len(close) != 1:
                return f"I don't have a routine called {name}." + (f" I know {', '.join(data)}." if data else "")
            key = close[0]
        problems = []
        for step in data[key]:
            result = await self.ctx.tools.call(step["tool"], step["args"])
            if "failed" in result[:80].lower() or result.startswith("There is no tool"):
                problems.append(result)
        return f"Ran {key}." + (f" Some steps had trouble: {' '.join(problems)}" if problems else "")

    @tool("list_routines", "List the routines the owner has taught.")
    async def list_routines(self) -> str:
        data = self._load()
        return ", ".join(f"{k} ({len(v)} steps)" for k, v in data.items()) or "No routines yet."

    @tool("delete_routine", "Delete a routine by name.", {"name": {"type": "string"}}, ["name"])
    async def delete_routine(self, name: str) -> str:
        data = self._load()
        if data.pop(name.strip().lower(), None) is None:
            return f"I don't have a routine called {name}."
        self._save(data)
        return f"Deleted {name}."

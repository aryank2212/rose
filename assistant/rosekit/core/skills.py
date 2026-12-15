"""Skills: each feature is one file.

Built-in skills live in ``rose/skills``. Your own skills are plain Python
files in the skills folder (``~/.config/rose/skills`` on Linux,
``%APPDATA%\\Rose\\skills`` on Windows). Drop a file in and Rose picks it up
within a few seconds, no restart needed. A skill that fails to load or
crashes is switched off and reported; the rest keep working.

A skill file defines a subclass of ``Skill``::

    from rosekit.core.skills import Skill
    from rosekit.core.tools import tool

    class Coffee(Skill):
        name = "coffee"

        @tool("coffee_timer", "Start a 4 minute coffee timer.")
        async def coffee_timer(self):
            self.ctx.later(240, "Your coffee is ready.")
            return "Timer set for 4 minutes."
"""

from __future__ import annotations

import asyncio
import importlib
import importlib.util
import inspect
import logging
import pkgutil
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .tools import collect

if TYPE_CHECKING:
    from .context import Context

log = logging.getLogger("rose.skills")


class Skill:
    name: str = ""
    description: str = ""
    # Platforms the skill supports: "linux", "windows". Empty means all.
    platforms: tuple[str, ...] = ()

    def __init__(self, ctx: "Context") -> None:
        self.ctx = ctx

    async def start(self) -> None:
        """Called once when Rose starts or the skill file appears."""

    async def stop(self) -> None:
        """Called when Rose stops or the skill file is removed."""


class SkillManager:
    def __init__(self, ctx: "Context", user_dir: Path | None = None) -> None:
        self.ctx = ctx
        self.user_dir = user_dir
        self.skills: dict[str, Skill] = {}
        self.failed: dict[str, str] = {}
        self._mtimes: dict[Path, float] = {}
        self._file_skills: dict[Path, list[str]] = {}
        self._watch_task: asyncio.Task[None] | None = None

    async def add(self, skill: Skill, *, user: bool = False) -> bool:
        """Load a skill. A ``user`` skill (your skills folder or a plugin) may not
        take the name of a skill that is already loaded, or of a tool another
        skill owns: it would replace that one without stopping it."""
        name = skill.name or type(skill).__name__.lower()
        if skill.platforms and self.ctx.platform not in skill.platforms:
            return False
        if user and name in self.skills:
            log.warning("Skill %s from your skills folder not loaded: a skill with that name is already loaded", name)
            return False
        try:
            tools = list(collect(skill, owner_skill=name))
            if user:
                clash = [t.name for t in tools
                         if (old := self.ctx.tools.get(t.name)) is not None and old.owner_skill != name]
                if clash:
                    log.warning("Skill %s from your skills folder not loaded: tool %s already belongs to another skill",
                                name, ", ".join(clash))
                    return False
            for t in tools:
                self.ctx.tools.add(t)
            await skill.start()
        except Exception as exc:  # noqa: BLE001
            log.exception("Skill %s failed to start", name)
            self.ctx.tools.remove_skill(name)
            self.failed[name] = str(exc)
            return False
        self.skills[name] = skill
        self.failed.pop(name, None)
        return True

    async def remove(self, name: str) -> None:
        skill = self.skills.pop(name, None)
        self.ctx.tools.remove_skill(name)
        if skill:
            try:
                await skill.stop()
            except Exception:  # noqa: BLE001
                log.exception("Skill %s failed to stop", name)

    async def load_builtin(self, only: set[str] | None = None) -> None:
        import rosekit.skills as pkg

        for info in pkgutil.iter_modules(pkg.__path__):
            if only is not None and info.name not in only:
                continue
            try:
                module = importlib.import_module(f"rosekit.skills.{info.name}")
            except Exception as exc:  # noqa: BLE001 - e.g. a missing optional dependency
                self.failed[info.name] = str(exc)
                log.warning("Skill %s not loaded: %s", info.name, exc)
                continue
            for cls in _skill_classes(module):
                await self.add(cls(self.ctx))

    # -- your own skill files ---------------------------------------------
    async def scan_user_dir(self) -> None:
        if not self.user_dir or not self.user_dir.exists():
            return
        seen = set()
        for path in sorted([*self.user_dir.glob("*.py"), *self.user_dir.glob("plugins/*.py")]):
            if path.name.startswith("_"):
                continue
            seen.add(path)
            mtime = path.stat().st_mtime
            if self._mtimes.get(path) == mtime:
                continue
            self._mtimes[path] = mtime
            await self._load_file(path)
        for gone in set(self._mtimes) - seen:
            self._mtimes.pop(gone, None)
            for name in self._file_skills.pop(gone, []):
                await self.remove(name)
                await self.ctx.bus.emit("skill.removed", name=name)

    async def _load_file(self, path: Path) -> None:
        for name in self._file_skills.pop(path, []):
            await self.remove(name)
        module_name = f"rose_user_skill_{path.stem}"
        try:
            spec = importlib.util.spec_from_file_location(module_name, path)
            if spec is None or spec.loader is None:
                raise ImportError("cannot read file")
            module = importlib.util.module_from_spec(spec)
            sys.modules[module_name] = module
            spec.loader.exec_module(module)
        except Exception as exc:  # noqa: BLE001
            self.failed[path.stem] = str(exc)
            await self.ctx.bus.emit("skill.failed", name=path.stem, error=str(exc))
            return
        names = []
        for cls in _skill_classes(module):
            skill = cls(self.ctx)
            if await self.add(skill, user=True):
                names.append(skill.name or cls.__name__.lower())
        self._file_skills[path] = names
        for n in names:
            await self.ctx.bus.emit("skill.added", name=n)

    async def watch(self, every: float = 3.0) -> None:
        while True:
            try:
                await self.scan_user_dir()
            except Exception:  # noqa: BLE001
                log.exception("Skill folder scan failed")
            await asyncio.sleep(every)

    def start_watching(self) -> None:
        if self._watch_task is None:
            self._watch_task = asyncio.get_running_loop().create_task(self.watch())

    async def stop_all(self) -> None:
        if self._watch_task:
            self._watch_task.cancel()
        for name in list(self.skills):
            await self.remove(name)


def _skill_classes(module: Any) -> list[type[Skill]]:
    out = []
    for _, obj in inspect.getmembers(module, inspect.isclass):
        if issubclass(obj, Skill) and obj is not Skill and obj.__module__ == module.__name__:
            out.append(obj)
    return out

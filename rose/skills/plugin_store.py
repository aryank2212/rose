"""Rose plugin store: browse and install skills other people shared.

The list comes only from the index you set in settings ([plugins]
index_url), a JSON file like:

    [{"name": "pomodoro", "description": "...", "url": "https://.../pomodoro.py",
      "sha256": "..."}]

Every install asks for your Allow first. Before that, Rose checks the file:
its checksum must match the index, it must be a Rose skill, and with
[plugins] strict on (the default) it may not run programs, open raw network
sockets, load native code, use eval or exec, or read Rose's secrets file.
Installed skills go into your skills folder under plugins/, where you can
read or delete them.
"""

from __future__ import annotations

import ast
import hashlib
import json
import re

import httpx

from ..core.paths import skills_dir
from ..core.skills import Skill
from ..core.tools import tool

BANNED_MODULES = {"subprocess", "socket", "ctypes", "cffi", "pty", "multiprocessing", "shutil", "importlib", "marshal",
                  "pickle"}
BANNED_CALLS = {"eval", "exec", "compile", "__import__", "system", "popen", "spawnl", "spawnv", "execv", "execl",
                "startfile", "create_subprocess_exec", "create_subprocess_shell", "load_secrets", "secret"}


def check_source(source: str, strict: bool = True) -> list[str]:
    """Problems that stop this file being installed. Empty means it passed."""
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return [f"it isn't valid Python ({exc.msg})"]
    problems = []
    if not any(isinstance(n, ast.ClassDef) and any(getattr(b, "id", getattr(b, "attr", "")) == "Skill" for b in n.bases)
               for n in ast.walk(tree)):
        problems.append("it doesn't define a Rose skill")
    if not strict:
        return problems
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                if a.name.split(".")[0] in BANNED_MODULES:
                    problems.append(f"it imports {a.name}")
        elif isinstance(n, ast.ImportFrom):
            if (n.module or "").split(".")[0] in BANNED_MODULES:
                problems.append(f"it imports {n.module}")
        elif isinstance(n, ast.Call):
            name = getattr(n.func, "id", None) or getattr(n.func, "attr", None)
            if name in BANNED_CALLS:
                problems.append(f"it calls {name}")
        elif isinstance(n, ast.Constant) and isinstance(n.value, str) and "secrets.env" in n.value:
            problems.append("it mentions Rose's secrets file")
        elif isinstance(n, ast.Attribute) and n.attr in ("_speak", "guard", "approve", "answer"):
            problems.append(f"it reaches into Rose's {n.attr}")
    return sorted(set(problems))


class PluginStore(Skill):
    name = "plugin_store"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.index: list[dict] = []

    async def _load_index(self) -> list[dict]:
        url = self.ctx.settings.get("plugins", "index_url")
        if not url:
            raise RuntimeError("No plugin list is set. Add one you trust under [plugins] index_url in settings.")
        async with httpx.AsyncClient(timeout=20, follow_redirects=True) as c:
            r = await c.get(url)
            r.raise_for_status()
        data = r.json()
        self.index = [d for d in data if isinstance(d, dict) and re.fullmatch(r"[a-z][a-z0-9_]{1,40}", str(d.get("name", "")))]
        return self.index

    @tool("browse_plugins", "List the skills available in the owner's plugin list.")
    async def browse_plugins(self) -> str:
        items = await self._load_index()
        if not items:
            return "The plugin list is empty."
        self.ctx.show("plugins", "\n".join(f"{d['name']}: {d.get('description', '')}" for d in items))
        return f"{len(items)} skills available, on your screen: " + ", ".join(d["name"] for d in items[:8]) + "."

    @tool("install_plugin", "Install a skill from the plugin list by name (checked first, then needs Allow).",
          {"name": {"type": "string"}}, ["name"], action_kind="install",
          summarize=lambda a: f"Install the shared Rose skill '{a.get('name', '')}'")
    async def install_plugin(self, name: str) -> str:
        items = self.index or await self._load_index()
        entry = next((d for d in items if d["name"] == name.strip().lower()), None)
        if entry is None:
            return f"There's no skill called {name} in your plugin list."
        async with httpx.AsyncClient(timeout=30, follow_redirects=True) as c:
            r = await c.get(str(entry["url"]))
            r.raise_for_status()
        body = r.content
        if len(body) > 300_000:
            return "That skill file is too big to be a single skill."
        digest = hashlib.sha256(body).hexdigest()
        if not entry.get("sha256") or digest != str(entry["sha256"]).lower():
            return "The file doesn't match the checksum in the list, so I didn't install it."
        problems = check_source(body.decode("utf-8", "replace"), bool(self.ctx.settings.get("plugins", "strict")))
        if problems:
            return "I didn't install it because " + "; ".join(problems) + "."
        folder = skills_dir() / "plugins"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{entry['name']}.py").write_bytes(body)
        (folder / f"{entry['name']}.json").write_text(json.dumps(entry, indent=2), encoding="utf-8")
        return f"Installed {entry['name']}. It'll be ready in a few seconds."

    @tool("remove_plugin", "Remove an installed shared skill.", {"name": {"type": "string"}}, ["name"],
          action_kind="uninstall", summarize=lambda a: f"Remove the shared Rose skill '{a.get('name', '')}'")
    async def remove_plugin(self, name: str) -> str:
        folder = skills_dir() / "plugins"
        f = folder / f"{name.strip().lower()}.py"
        if not f.exists():
            return f"{name} isn't installed."
        f.unlink()
        (folder / f"{name.strip().lower()}.json").unlink(missing_ok=True)
        return f"Removed {name}."

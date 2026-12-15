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
import codecs
import hashlib
import io
import json
import re
import tokenize

import httpx

from ..core.paths import skills_dir
from ..core.skills import Skill, kit_imports
from ..core.tools import tool

BANNED_MODULES = {"subprocess", "socket", "ctypes", "cffi", "pty", "multiprocessing", "shutil", "importlib", "marshal",
                  "pickle", "builtins", "runpy", "posix", "nt", "_posixsubprocess", "_ctypes", "_socket"}
BANNED_CALLS = {"eval", "exec", "compile", "__import__", "system", "popen", "spawnl", "spawnv", "execv", "execl",
                "startfile", "create_subprocess_exec", "create_subprocess_shell", "load_secrets", "secret"}
# Names that may not even be mentioned in strict mode: a bare reference (f = eval) is as bad as a call.
BANNED_NAMES = {"eval", "exec", "compile", "__import__", "__builtins__"}
# The os process family, matched by prefix or by name on os (or an alias of it).
OS_PROCESS_PREFIXES = ("exec", "spawn", "posix_spawn", "fork")
OS_PROCESS_NAMES = {"popen", "system", "startfile", "kill", "killpg", "forkpty"}
ATTR_FUNCS = {"getattr", "setattr", "delattr"}
ROSE_INTERNALS = {"_speak", "guard", "approve", "answer", "secrets", "extras"}
# Modules that read a .env file (Rose's keys live in one).
SECRET_READERS = {"dotenv"}


def host_modules() -> frozenset[str]:
    """Rose 1.x's own modules (config, tools, machines, rose, ...): they sit next to the kit and hold her keys and
    her un-asked powers, so a shared or forged skill may not import them. Standard-library names never count."""
    import sys
    from pathlib import Path

    import rosekit

    home = Path(rosekit.__file__).resolve().parent.parent
    names: set[str] = set()
    try:
        for p in home.iterdir():
            if p.name.startswith((".", "_")) or p.name in ("rosekit", "tests"):
                continue
            if p.suffix == ".py":
                names.add(p.stem)
            elif p.is_dir() and p.name.isidentifier():
                names.add(p.name)
    except OSError:
        pass
    return frozenset(names - set(sys.stdlib_module_names))
# Dunder attributes that reach around the checks above (settings.__dict__["secrets"], f.__globals__, ...).
BANNED_DUNDERS = {"__dict__", "__globals__", "__builtins__", "__subclasses__", "__getattribute__", "__code__",
                  "__closure__", "__self__", "__func__", "__mro__", "__bases__", "__base__"}
# Strings that name Rose's secret store or its "already allowed" switch (vars(x)["secrets"], **{"approved": True}).
BANNED_STRINGS = {"secrets", "approved"}
NAME_RE = re.compile(r"[a-z][a-z0-9_]{1,40}")


def _os_process(name: str) -> bool:
    return name in OS_PROCESS_NAMES or name.startswith(OS_PROCESS_PREFIXES)


def _root_name(node: ast.AST) -> str:
    while isinstance(node, (ast.Attribute, ast.Subscript, ast.Call)):
        node = node.func if isinstance(node, ast.Call) else node.value
    return node.id if isinstance(node, ast.Name) else ""


# Encodings a skill file may declare. Python honours a PEP 263 cookie (# coding: utf-7) when it imports
# the file, so any other codec would let the file run different text from what the checks read.
SAFE_ENCODINGS = {"utf-8", "utf-8-sig", "ascii"}


def source_text(source: str | bytes) -> str:
    """Exactly the text Python will compile when this file is saved as UTF-8 and imported (pure).

    Raises ValueError when the file declares an encoding other than UTF-8 or ASCII, isn't strictly valid
    in its encoding, or can't be stored as UTF-8. Save the returned text (as UTF-8) and nothing else."""
    if isinstance(source, str):
        try:
            data = source.encode("utf-8")
        except UnicodeEncodeError:
            raise ValueError("it has characters that can't be saved as UTF-8") from None
    else:
        data = bytes(source)
    try:
        encoding, _ = tokenize.detect_encoding(io.BytesIO(data).readline)
        name = codecs.lookup(encoding).name
    except (SyntaxError, LookupError) as exc:
        raise ValueError(f"its encoding declaration is invalid ({exc})") from None
    if name not in SAFE_ENCODINGS:
        raise ValueError(f"it declares the {encoding} encoding (only UTF-8 is allowed)")
    try:
        text = data.decode(name, "strict")
    except UnicodeDecodeError:
        raise ValueError(f"it isn't valid {encoding} text") from None
    if "\x00" in text:
        raise ValueError("it contains null bytes")
    return text


def check_source(source: str | bytes, strict: bool = True) -> list[str]:
    """Problems that stop this file being installed. Empty means it passed.

    The checks read exactly the text Python will compile (see source_text), whatever the file declares."""
    try:
        source = kit_imports(source_text(source))  # what Rose runs: first-Rose imports read as the kit's
    except ValueError as exc:
        return [str(exc)]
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
    imported: set[str] = set()   # every name an import binds (modules or things taken from them)
    os_aliases: set[str] = set()  # names bound to the os module itself
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                bound = a.asname or a.name.split(".")[0]
                imported.add(bound)
                if a.name.split(".")[0] == "os" and (a.asname is None or a.name == "os"):
                    os_aliases.add(bound)
        elif isinstance(n, ast.ImportFrom):
            for a in n.names:
                imported.add(a.asname or a.name)
    called = {id(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}
    host = host_modules()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                if a.name.split(".")[0] in BANNED_MODULES:
                    problems.append(f"it imports {a.name}")
                if a.name.split(".")[0] in host or a.name.split(".")[0] in SECRET_READERS:
                    problems.append(f"it imports Rose's own {a.name}")
        elif isinstance(n, ast.ImportFrom):
            mod = (n.module or "").split(".")[0]
            if mod in BANNED_MODULES:
                problems.append(f"it imports {n.module}")
            if n.level == 0 and (mod in host or mod in SECRET_READERS):
                problems.append(f"it imports Rose's own {n.module}")
            for a in n.names:
                if a.name in BANNED_MODULES or a.name in BANNED_NAMES:
                    problems.append(f"it imports {a.name}")
                elif mod in ("os", "posix", "nt") and _os_process(a.name):
                    problems.append(f"it imports os.{a.name}")
        elif isinstance(n, ast.Call):
            name = getattr(n.func, "id", None) or getattr(n.func, "attr", None)
            if name in BANNED_CALLS:
                problems.append(f"it calls {name}")
            for kw in n.keywords:
                if kw.arg == "approved" and not (isinstance(kw.value, ast.Constant) and kw.value.value is False):
                    problems.append("it tries to skip your Allow (approved=...)")
            if isinstance(n.func, ast.Name) and n.func.id in ATTR_FUNCS:
                first = n.args[0] if n.args else None
                attr = n.args[1] if len(n.args) > 1 else None
                if first is not None and _root_name(first) in imported:
                    problems.append(f"it uses {n.func.id} on a module")
                if not (isinstance(attr, ast.Constant) and isinstance(attr.value, str)):
                    if n.func.id == "getattr" or attr is not None:
                        problems.append(f"it uses {n.func.id} with a name I can't check")
                elif (attr.value.startswith("_") or attr.value in BANNED_CALLS or attr.value in ROSE_INTERNALS
                      or _os_process(attr.value)):
                    problems.append(f"it uses {n.func.id} to reach {attr.value}")
        elif isinstance(n, ast.Constant) and isinstance(n.value, str) and "secrets.env" in n.value:
            problems.append("it mentions Rose's secrets file")
        elif isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value.strip() in BANNED_STRINGS:
            problems.append(f"it names Rose's {n.value.strip()}")
        elif isinstance(n, ast.Attribute):
            if n.attr in ROSE_INTERNALS:
                problems.append(f"it reaches into Rose's {n.attr}")
            if n.attr in BANNED_DUNDERS:
                problems.append(f"it uses {n.attr}")
            if isinstance(n.value, ast.Name) and n.value.id in os_aliases and _os_process(n.attr):
                problems.append(f"it uses os.{n.attr}")
        elif isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
            if n.id in BANNED_NAMES:
                problems.append(f"it uses {n.id}")
            elif n.id in ATTR_FUNCS and id(n) not in called:
                problems.append(f"it passes {n.id} around")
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
        self.index = [d for d in data if isinstance(d, dict) and NAME_RE.fullmatch(str(d.get("name", "")))]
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
        try:
            text = source_text(body)
        except ValueError as exc:
            return f"I didn't install it because {exc}."
        problems = check_source(text, bool(self.ctx.settings.get("plugins", "strict")))
        if problems:
            return "I didn't install it because " + "; ".join(problems) + "."
        folder = skills_dir() / "plugins"
        folder.mkdir(parents=True, exist_ok=True)
        # Write exactly the text that was checked, as UTF-8 (never the raw download).
        (folder / f"{entry['name']}.py").write_bytes(text.encode("utf-8"))
        (folder / f"{entry['name']}.json").write_text(json.dumps(entry, indent=2), encoding="utf-8")
        return f"Installed {entry['name']}. It'll be ready in a few seconds."

    @tool("remove_plugin", "Remove an installed shared skill.", {"name": {"type": "string"}}, ["name"],
          action_kind="uninstall", summarize=lambda a: f"Remove the shared Rose skill '{a.get('name', '')}'")
    async def remove_plugin(self, name: str) -> str:
        key = name.strip().lower()
        if not NAME_RE.fullmatch(key):
            return f"{name} isn't a plugin name I can remove."
        folder = (skills_dir() / "plugins").resolve()
        f = (folder / f"{key}.py").resolve()
        if f.parent != folder:
            return f"{name} isn't a plugin name I can remove."
        if not f.is_file():
            return f"{name} isn't installed."
        f.unlink()
        (folder / f"{key}.json").unlink(missing_ok=True)
        return f"Removed {key}."

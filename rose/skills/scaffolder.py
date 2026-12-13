"""Project scaffolder: "Rose, start a new fastapi project called weather api".

Rose makes the folder under [scaffold] root (default ~/code), writes a README,
.gitignore, a src layout, tests and the project file, makes a .venv for Python
projects, and runs git init with a first local commit. Nothing is installed;
Rose tells you the install command instead. It never writes into a folder that
already has files, and a folder outside your home needs your Allow.
"""

from __future__ import annotations

import keyword
import re
import sys
from pathlib import Path

from ..core.guard import Action
from ..core.skills import Skill
from ..core.tools import tool
from ._devtools import git_run, inside_home, run_argv

KINDS = ("python", "node", "web", "fastapi", "cli")
PY_KINDS = ("python", "fastapi", "cli")

_PY_GITIGNORE = """__pycache__/
*.py[cod]
.venv/
venv/
build/
dist/
*.egg-info/
.pytest_cache/
.mypy_cache/
.ruff_cache/
.coverage
htmlcov/
.env
"""

_NODE_GITIGNORE = """node_modules/
dist/
build/
coverage/
.env
npm-debug.log*
"""

_WEB_GITIGNORE = """.DS_Store
node_modules/
.env
"""


# -- pure helpers --------------------------------------------------------------------------
def sanitize_name(name: str) -> str:
    """A safe folder name: lower case letters, digits and dashes, at most 50 characters."""
    s = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
    s = re.sub(r"-{2,}", "-", s)[:50].strip("-")
    if not s:
        raise ValueError("That name has no letters or digits I can use for a folder.")
    return s


def package_name(folder: str) -> str:
    """The Python package for a folder name: dashes become underscores, never starting with a digit
    or being a Python keyword."""
    p = re.sub(r"\W", "_", folder.replace("-", "_"))
    p = f"p_{p}" if p[:1].isdigit() else p
    if keyword.iskeyword(p) or not p.isidentifier():
        p = f"{p}_pkg"  # "class" or "import" can't be imported as a package
    return p


def normalize_kind(kind: str) -> str:
    k = (kind or "").strip().lower().replace(" ", "")
    aliases = {"py": "python", "javascript": "node", "js": "node", "nodejs": "node", "node.js": "node",
               "website": "web", "html": "web", "site": "web", "api": "fastapi", "command": "cli",
               "commandline": "cli", "command-line": "cli", "tool": "cli"}
    k = aliases.get(k, k)
    if k not in KINDS:
        raise ValueError(f"I can make {', '.join(KINDS[:-1])} or {KINDS[-1]} projects, not {kind}.")
    return k


def _readme(title: str, kind: str, body: str) -> str:
    return f"# {title}\n\nA new {kind} project.\n\n{body}"


def _python_files(folder: str, kind: str) -> dict[str, str]:
    pkg = package_name(folder)
    deps: list[str] = []
    extra = ""
    if kind == "fastapi":
        deps = ["fastapi>=0.110", "uvicorn>=0.29"]
    if kind == "cli":
        extra = f'\n[project.scripts]\n{folder} = "{pkg}.cli:main"\n'
    dep_lines = "".join(f'    "{d}",\n' for d in deps)
    pyproject = (
        "[build-system]\n"
        'requires = ["setuptools>=68"]\n'
        'build-backend = "setuptools.build_meta"\n\n'
        "[project]\n"
        f'name = "{folder}"\n'
        'version = "0.1.0"\n'
        f'description = "{folder}"\n'
        'readme = "README.md"\n'
        'requires-python = ">=3.11"\n'
        f"dependencies = [\n{dep_lines}]\n\n"
        "[project.optional-dependencies]\n"
        'dev = ["pytest>=8"' + (', "httpx>=0.27"' if kind == "fastapi" else "") + "]\n"
        f"{extra}\n"
        "[tool.setuptools.packages.find]\n"
        'where = ["src"]\n\n'
        "[tool.pytest.ini_options]\n"
        'testpaths = ["tests"]\n'
        'pythonpath = ["src"]\n'
    )
    files = {
        "pyproject.toml": pyproject,
        ".gitignore": _PY_GITIGNORE,
        f"src/{pkg}/__init__.py": f'"""{folder}."""\n\n__version__ = "0.1.0"\n',
    }
    if kind == "python":
        files[f"src/{pkg}/core.py"] = 'def greet(name: str) -> str:\n    return f"Hello, {name}!"\n'
        files["tests/test_core.py"] = (f"from {pkg}.core import greet\n\n\n"
                                       "def test_greet():\n    assert greet(\"world\") == \"Hello, world!\"\n")
        run = f"python -m {pkg}"
        files[f"src/{pkg}/__main__.py"] = f"from .core import greet\n\nprint(greet(\"world\"))\n"
    elif kind == "cli":
        files[f"src/{pkg}/cli.py"] = (
            "import argparse\n\n\n"
            "def build_parser() -> argparse.ArgumentParser:\n"
            f"    parser = argparse.ArgumentParser(prog=\"{folder}\")\n"
            "    parser.add_argument(\"name\", nargs=\"?\", default=\"world\")\n"
            "    return parser\n\n\n"
            "def main(argv: list[str] | None = None) -> int:\n"
            "    args = build_parser().parse_args(argv)\n"
            "    print(f\"Hello, {args.name}!\")\n"
            "    return 0\n\n\n"
            "if __name__ == \"__main__\":\n"
            "    raise SystemExit(main())\n")
        files[f"src/{pkg}/__main__.py"] = "from .cli import main\n\nraise SystemExit(main())\n"
        files["tests/test_cli.py"] = (f"from {pkg}.cli import main\n\n\n"
                                      "def test_main_greets(capsys):\n"
                                      "    assert main([\"rose\"]) == 0\n"
                                      "    assert \"Hello, rose!\" in capsys.readouterr().out\n")
        run = f"{folder} --help"
    else:  # fastapi
        files[f"src/{pkg}/app.py"] = (
            "from fastapi import FastAPI\n\n"
            f"app = FastAPI(title=\"{folder}\")\n\n\n"
            "@app.get(\"/health\")\n"
            "def health() -> dict:\n"
            "    return {\"status\": \"ok\"}\n")
        files["tests/test_app.py"] = (
            "import pytest\n\n"
            "pytest.importorskip(\"fastapi\")\n"
            "from fastapi.testclient import TestClient  # noqa: E402\n\n"
            f"from {pkg}.app import app  # noqa: E402\n\n\n"
            "def test_health():\n"
            "    r = TestClient(app).get(\"/health\")\n"
            "    assert r.status_code == 200\n"
            "    assert r.json() == {\"status\": \"ok\"}\n")
        run = f"uvicorn {pkg}.app:app --reload --app-dir src"
    files["tests/__init__.py"] = ""
    files["README.md"] = _readme(folder, kind, (
        "## Setup\n\n```\npython -m venv .venv\nsource .venv/bin/activate   # Windows: .venv\\Scripts\\activate\n"
        "pip install -e \".[dev]\"\n```\n\n"
        f"## Run\n\n```\n{run}\n```\n\n## Test\n\n```\npytest\n```\n"))
    return files


def _node_files(folder: str) -> dict[str, str]:
    package = (
        "{\n"
        f'  "name": "{folder}",\n'
        '  "version": "0.1.0",\n'
        '  "description": "",\n'
        '  "type": "module",\n'
        '  "main": "src/index.js",\n'
        '  "scripts": {\n'
        '    "start": "node src/index.js",\n'
        '    "test": "node --test"\n'
        "  },\n"
        '  "license": "MIT"\n'
        "}\n")
    return {
        "package.json": package,
        ".gitignore": _NODE_GITIGNORE,
        "src/index.js": ("export function greet(name) {\n  return `Hello, ${name}!`;\n}\n\n"
                         "if (import.meta.url === `file://${process.argv[1]}`) {\n"
                         "  console.log(greet(\"world\"));\n}\n"),
        "test/index.test.js": ("import { test } from \"node:test\";\nimport assert from \"node:assert/strict\";\n"
                               "import { greet } from \"../src/index.js\";\n\n"
                               "test(\"greet\", () => {\n  assert.equal(greet(\"world\"), \"Hello, world!\");\n});\n"),
        "README.md": _readme(folder, "Node", "## Run\n\n```\nnpm start\n```\n\n## Test\n\n```\nnpm test\n```\n"),
    }


def _web_files(folder: str) -> dict[str, str]:
    return {
        "index.html": ("<!doctype html>\n<html lang=\"en\">\n<head>\n  <meta charset=\"utf-8\">\n"
                       "  <meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
                       f"  <title>{folder}</title>\n  <link rel=\"stylesheet\" href=\"src/style.css\">\n</head>\n"
                       f"<body>\n  <main>\n    <h1>{folder}</h1>\n    <p id=\"status\">Loading...</p>\n  </main>\n"
                       "  <script type=\"module\" src=\"src/main.js\"></script>\n</body>\n</html>\n"),
        "src/style.css": ("*, *::before, *::after { box-sizing: border-box; }\n"
                          "body { margin: 0; font-family: system-ui, sans-serif; line-height: 1.5; }\n"
                          "main { max-width: 48rem; margin: 3rem auto; padding: 0 1rem; }\n"),
        "src/main.js": "document.getElementById(\"status\").textContent = \"Ready.\";\n",
        "tests/README.md": "Open index.html in a browser and check the page says Ready.\n",
        ".gitignore": _WEB_GITIGNORE,
        "README.md": _readme(folder, "web", "## Run\n\nOpen index.html, or serve the folder:\n\n"
                                            "```\npython -m http.server 8000\n```\n"),
    }


def templates(folder: str, kind: str) -> dict[str, str]:
    """Relative path -> file text for a new project."""
    kind = normalize_kind(kind)
    if kind in PY_KINDS:
        return _python_files(folder, kind)
    if kind == "node":
        return _node_files(folder)
    return _web_files(folder)


def install_hint(kind: str, windows: bool = False) -> str:
    """The command the owner runs to install dependencies (Rose never runs it)."""
    if kind in PY_KINDS:
        pip = r".venv\Scripts\pip" if windows else ".venv/bin/pip"
        return f'{pip} install -e ".[dev]"'
    if kind == "node":
        return "npm install"
    return ""


def is_empty_or_missing(path: Path) -> bool:
    return not path.exists() or (path.is_dir() and not any(path.iterdir()))


def write_files(target: Path, files: dict[str, str]) -> int:
    target.mkdir(parents=True, exist_ok=True)
    for rel, text in files.items():
        f = target / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
    return len(files)


class Scaffolder(Skill):
    name = "scaffolder"

    def _root(self, where: str) -> Path:
        base = where.strip() or str(self.ctx.settings.get("scaffold", "root"))
        return Path(base).expanduser()

    async def _create(self, target: Path, folder: str, kind: str) -> str:
        n = write_files(target, templates(folder, kind))
        notes = [f"{n} files"]
        if kind in PY_KINDS and self.ctx.settings.get("scaffold", "make_venv"):
            code, out = await run_argv([sys.executable, "-m", "venv", ".venv"], cwd=target, timeout=180)
            notes.append("a venv" if code == 0 else "no venv (making it failed)")
        code, out = await git_run(target, "init", "-q")
        if code != 0:
            notes.append("no git repo (git init failed)")
        else:
            await git_run(target, "add", "-A")
            code, out = await git_run(target, "commit", "-q", "-m", f"Start {folder} ({kind} scaffold)")
            if code == 0:
                notes.append("a first commit")
            elif "user.email" in out or "identity" in out.lower():
                notes.append("git ready but no commit yet, because git needs your name and email "
                             "(git config --global user.name and user.email)")
            else:
                notes.append("git ready but the first commit failed")
        return ", ".join(notes)

    @tool("scaffold_project",
          "Create a new project folder with starter files, tests, git and (for Python) a venv. "
          "Kinds: python, node, web, fastapi, cli. Nothing is installed.",
          {"name": {"type": "string", "description": "Project name."},
           "kind": {"type": "string", "description": "python, node, web, fastapi or cli."},
           "where": {"type": "string", "description": "Parent folder. Empty means the scaffold root in settings."}},
          ["name"])
    async def scaffold_project(self, name: str, kind: str = "", where: str = "") -> str:
        try:
            folder = sanitize_name(name)
            kind = normalize_kind(kind or str(self.ctx.settings.get("scaffold", "default_kind")))
        except ValueError as exc:
            return str(exc)
        target = self._root(where) / folder
        if not is_empty_or_missing(target):
            return f"{target} already exists and isn't empty, so I left it alone. Pick another name."

        async def make() -> str:
            return await self._create(target, folder, kind)

        if inside_home(target):
            made = await make()
        else:
            ran, made = await self.ctx.guard.run(
                Action("write_file_outside_home", f"Create a new {kind} project at {target}",
                       {"path": str(target), "kind": kind}), make)
            if not ran:
                return "Okay, I didn't create it."
        self.ctx.extras["project"] = str(target)
        self.ctx.activity.record("scaffold", f"Created {kind} project {folder}", path=str(target))
        hint = install_hint(kind, self.ctx.platform == "windows")
        self.ctx.show("scaffold", f"{target}\n{made}" + (f"\nInstall with: {hint}" if hint else ""))
        tail = f" To install its packages, run {hint} in that folder." if hint else ""
        return f"Created the {kind} project {folder} in {target} with {made}.{tail}"

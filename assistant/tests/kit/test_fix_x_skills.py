"""Fixer X regressions: run_numbers, plugin_store/skill_forge, self_upgrade."""

from __future__ import annotations

import asyncio

import pytest

from rosekit.core.context import Context
from rosekit.core.settings import Settings
from rosekit.skills import run_numbers as rn
from rosekit.skills import self_upgrade as up
from rosekit.skills import skill_forge as sf
from rosekit.skills.plugin_store import check_source


# -- 1. run_numbers: aliased file calls and introspection builtins ------------------------
@pytest.mark.parametrize("code", [
    "f = open\nf('/etc/passwd').read()",
    "o = open\nprint(o('../x').read())",
    "import numpy as np\no = np.loadtxt\nprint(o('/etc/passwd'))",
    "import numpy as np\ns = np.savetxt\ns('/tmp/x.txt', [1])",
    "print(list(map(open, ['/etc/passwd'])))",
    "import functools\np = functools.partial(open, '/etc/passwd')",
    "from numpy import loadtxt\nx = loadtxt\nx('/etc/hosts')",
    "import matplotlib.pyplot as plt\ng = plt.savefig\ng('/home/x/a.png')",
    "fs = [open]\nfs[0]('/etc/passwd')",
    "b = builtins",
    "print(globals())",
    "print(vars())",
    "print(locals())",
    "breakpoint()",
    "x = input()",
    "g = getattr",
])
def test_static_check_rejects_aliases(code):
    assert rn.check_code(code) is not None, code


@pytest.mark.parametrize("code", [
    "import re\nprint(re.compile('a+').findall('aaa'))",
    "load = 3.5\nprint(load * 2)",
    "def total(load):\n    return load * 2\nprint(total(3))",
    "with open('ok.txt', 'w') as f:\n    f.write('1')",
])
def test_static_check_still_allows_plain_code(code):
    assert rn.check_code(code) is None, code


def test_allow_card_shows_short_program_whole():
    code = "\n".join(f"x{i} = {i}" for i in range(25)) + "\nprint(x24)"  # 26 lines -> cut
    short = "\n".join(f"y{i} = {i}" for i in range(24)) + "\nprint(y0)"  # 25 lines -> whole
    assert rn.preview(short) == short
    p = rn.preview(code)
    assert "and 6 more lines" in p and "print(x24)" not in p


async def test_tool_card_has_whole_short_program():
    from conftest import FakeBrain

    body = "\n".join(f"a{i} = {i}" for i in range(9)) + "\nprint('total', a8)"
    ctx = Context(settings=Settings.load())
    ctx.brain = FakeBrain(reply="```python\n" + body + "\n```")
    asked = []

    async def approver(action):
        asked.append(action)
        return False

    ctx.guard.add_approver(approver)
    assert "didn't run" in await rn.RunNumbers(ctx).run_numbers("sum")
    assert asked[0].summary.endswith(body) and asked[0].details["code"] == body


# -- 2. run_numbers: output cap is "too long", not "failed" --------------------------------
def test_spoken_result_too_long():
    said = rn.spoken_result({"code": -9, "too_long": True, "output": "x " * 3000}, 15)
    assert "printed too much" in said and "failed" not in said and "x x" in said
    assert len(said) < 320


async def test_run_sandboxed_too_long_keeps_output():
    res = await rn.run_sandboxed("while True:\n    print('row')", timeout=20)
    assert res["too_long"] and res["output"].startswith("row")
    assert "printed too much" in rn.spoken_result(res, 20)


# -- 3. plugin_store strict check and forge approval card ----------------------------------
SKILL = "from rosekit.core.skills import Skill\nclass A(Skill):\n    name = 'a'\n"


@pytest.mark.parametrize("extra, word", [
    ("import os\nos.execvp('sh', ['sh'])\n", "execvp"),
    ("import os\nos.spawnlp(0, 'sh')\n", "spawnlp"),
    ("import os\nos.posix_spawn('/bin/sh', [], {})\n", "posix_spawn"),
    ("import os\nos.fork()\n", "fork"),
    ("import os\nos.kill(1, 9)\n", "kill"),
    ("import os as o\nf = o.system\n", "system"),
    ("from os import execv\n", "execv"),
    ("from os import popen as p\n", "popen"),
    ("import importlib\n", "importlib"),
    ("import ctypes\n", "ctypes"),
    ("import subprocess\n", "subprocess"),
    ("import socket\n", "socket"),
    ("import multiprocessing\n", "multiprocessing"),
    ("import pty\n", "pty"),
    ("import builtins\n", "builtins"),
    ("f = eval\n", "eval"),
    ("f = exec\n", "exec"),
    ("f = __import__\n", "__import__"),
    ("c = compile\n", "compile"),
    ("import os\ngetattr(os, 'sys' + 'tem')('ls')\n", "getattr"),
    ("import os\ngetattr(os, 'getcwd')()\n", "module"),
    ("import httpx\nsetattr(httpx, 'x', 1)\n", "module"),
    ("def f(o, n):\n    return getattr(o, n)\n", "can't check"),
    ("def f(o):\n    return getattr(o, '__class__')\n", "__class__"),
    ("def f(o):\n    return getattr(o, 'guard')\n", "guard"),
    ("g = getattr\n", "getattr"),
])
def test_strict_check_source_rejects(extra, word):
    problems = check_source(SKILL + extra, strict=True)
    assert problems and any(word in p for p in problems), problems


def test_strict_check_source_allows_ordinary_code():
    ok = SKILL + ("import re\nimport os.path\nimport asyncio\nfrom rose.core import paths\n"
                  "def f(o):\n    return getattr(o, 'name', ''), os.path.join('a', 'b')\n"
                  "async def g(p):\n    await p.wait()\n")
    assert check_source(ok, strict=True) == []
    # Non-strict still only asks for a Rose skill.
    assert check_source(SKILL + "import subprocess\nf = eval\n", strict=False) == []


def test_forge_refuses_getattr_into_restricted():
    code = SKILL + "def f(ctx):\n    return getattr(ctx.settings, 'secrets')\n"
    assert any("secrets" in p for p in sf.check_forged(code, set(), set()))


def test_forge_approval_shows_imports_and_head():
    short = "\n".join(f"x{i} = {i}" for i in range(60))
    assert sf.approval_code(short) == short
    rows = ["import httpx"] + [f"x{i} = {i}" for i in range(80)] + ["    import json", "from os import path"]
    card = sf.approval_code("\n".join(rows))
    assert card.startswith("83 lines.")
    assert "import json" in card and "from os import path" in card and "import httpx" in card
    assert "x38 = 38" in card and "x39 = 39" not in card and "and 43 more lines" in card


# -- 4. self_upgrade: git root must be Rose; weekly loop survives a reload -----------------
def _rose_tree(root, name="rose-assistant"):
    (root / ".git").mkdir(parents=True)
    (root / "rose").mkdir()
    (root / "rose" / "__init__.py").write_text("")
    (root / "pyproject.toml").write_text(f'[project]\nname = "{name}"\nversion = "0.3.0"\n')


def test_find_git_root_ignores_unrelated_repo(tmp_path):
    (tmp_path / ".git").mkdir()  # e.g. a dotfiles repo in $HOME
    pkg = tmp_path / "venv" / "site-packages" / "rose"
    pkg.mkdir(parents=True)
    assert up.find_git_root(pkg) is None
    assert up.upgrade_argv(None, "o/rose", "py")[1:3] == ["-m", "pip"]


def test_find_git_root_needs_rose_project_name(tmp_path):
    _rose_tree(tmp_path / "a", name="something-else")
    assert up.find_git_root(tmp_path / "a" / "rose") is None
    _rose_tree(tmp_path / "b")
    assert up.find_git_root(tmp_path / "b" / "rose") == tmp_path / "b"


def test_find_git_root_rejects_rose_checkout_not_running(tmp_path):
    _rose_tree(tmp_path)
    pkg = tmp_path / ".venv" / "lib" / "site-packages" / "rose"
    pkg.mkdir(parents=True)
    assert up.find_git_root(pkg) is None


async def test_weekly_loop_starts_without_started_event():
    ctx = Context(settings=Settings.load())
    if not ctx.settings.get("upgrade", "weekly_check"):
        pytest.skip("weekly check is off by default")
    first = up.SelfUpgrade(ctx)
    await first.start()  # no "rose.started" event, as after a hot reload
    assert first.loop_task is not None and not first.loop_task.done()
    task = first.loop_task
    await first.start()
    await first._on_started(None)
    assert first.loop_task is task  # still only one loop
    await first.stop()
    await asyncio.sleep(0)
    assert task.cancelled() or task.done()
    second = up.SelfUpgrade(ctx)  # the reloaded skill
    await second.start()
    assert second.loop_task is not None and second.loop_task is not task
    await second.stop()

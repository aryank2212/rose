"""Team g: run the numbers (static check, sandbox, guard)."""

from __future__ import annotations

import sys

import pytest

from rosekit.core.context import Context
from rosekit.core.guard import Action, Risk, classify
from rosekit.core.settings import Settings
from rosekit.skills import run_numbers as rn
from conftest import FakeBrain


@pytest.mark.parametrize("code", [
    "import os\nprint(1)",
    "import subprocess",
    "from socket import socket",
    "import shutil",
    "import ctypes",
    "import requests",
    "import httpx",
    "import urllib.request",
    "from urllib import request",
    "import sys",
    "eval('1+1')",
    "exec('print(1)')",
    "__import__('os')",
    "x = getattr(int, 'real')",
    "open('/etc/passwd', 'w').write('x')",
    "open('../escape.txt', 'w')",
    "open('~/x.txt', 'a')",
    "f = open(name, 'w')",
    "open('ok.txt', mode)",
    "print(().__class__.__bases__)",
    "import matplotlib\nmatplotlib.os.system('ls')",
    "import numpy as np\nnp.savetxt('/tmp/x.txt', [1])",
    "import matplotlib.pyplot as plt\nplt.savefig('/home/x/a.png')",
    "import pathlib",
    "import operator",
    "from . import thing",
    "print(__builtins__)",
    "def f(:\n pass",
])
def test_static_check_rejects(code):
    assert rn.check_code(code) is not None


@pytest.mark.parametrize("code", [
    "import math\nprint(round(math.pi, 3))",
    "from statistics import mean\nprint(mean([1, 2, 3]))",
    "from fractions import Fraction\nfrom decimal import Decimal\nprint(Fraction(1, 3) + 1, Decimal('1.1'))",
    "import numpy as np\nprint(np.arange(3).sum())",
    "import matplotlib\nmatplotlib.use('Agg')\nimport matplotlib.pyplot as plt\nplt.plot([1, 2])\n"
    "plt.savefig(OUTPUT_PNG)",
    "with open('notes.txt', 'w') as f:\n    f.write('scratch')\nprint(open('notes.txt').read())",
    "if __name__ == '__main__':\n    print(2 ** 10)",
])
def test_static_check_allows(code):
    assert rn.check_code(code) is None


def test_extract_code_from_fence_and_plain():
    assert rn.extract_code("Sure:\n```python\nprint(1)\n```\n") == "print(1)"
    assert rn.extract_code("print(2)") == "print(2)"


def test_preview_shows_first_lines():
    code = "\n".join(f"x{i} = {i}" for i in range(40))
    p = rn.preview(code)
    assert p.startswith("x0 = 0") and "x19 = 19" in p and "x20" not in p and "and 20 more lines" in p
    short = "\n".join(f"x{i} = {i}" for i in range(10))
    assert rn.preview(short) == short  # a short program is shown whole


def test_guard_always_asks_for_generated_code():
    action = Action("shell", "Run this", rn.run_details("q", "print(1)"))
    assert classify(action) is Risk.ASK
    assert action.details["code"] == "print(1)"


def test_sandbox_env_has_no_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "nope")
    env = rn.sandbox_env(tmp_path, tmp_path / "chart.png")
    assert "GEMINI_API_KEY" not in env
    assert env["HOME"] == str(tmp_path) and env["OUTPUT_PNG"].endswith("chart.png")


def test_spoken_result_variants():
    assert "took longer" in rn.spoken_result({"timed_out": True}, 15)
    assert "failed: ZeroDivisionError" in rn.spoken_result(
        {"code": 1, "output": "Traceback\nZeroDivisionError: division by zero"}, 15)
    assert rn.spoken_result({"code": 0, "output": "The answer is 42."}, 15) == "The answer is 42."
    long = rn.spoken_result({"code": 0, "output": "word " * 200}, 15)
    assert long.endswith("on screen") and len(long) < 320


async def test_run_sandboxed_real_python():
    res = await rn.run_sandboxed("import math\nprint(math.factorial(5))\nprint(OUTPUT_PNG.endswith('chart.png'))",
                                 timeout=20)
    assert res["code"] == 0, res
    assert res["output"].splitlines() == ["120", "True"]


async def test_run_sandboxed_cwd_is_fresh_temp_dir():
    res = await rn.run_sandboxed("with open('a.txt', 'w') as f:\n    f.write('hi')\nprint(open('a.txt').read())",
                                 timeout=20)
    assert res["output"] == "hi"


async def test_run_sandboxed_caps_output():
    res = await rn.run_sandboxed("while True:\n    print('x' * 100)", timeout=20)
    assert len(res["output"]) <= rn.OUTPUT_CAP
    assert not res["timed_out"]


async def test_run_sandboxed_timeout():
    res = await rn.run_sandboxed("while True:\n    pass", timeout=1)
    assert res["timed_out"]


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="resource limits are Linux only")
async def test_run_sandboxed_memory_limit():
    res = await rn.run_sandboxed("x = bytearray(900 * 1024 * 1024)\nprint('big')", timeout=20)
    assert res["code"] != 0 and "big" not in res["output"]


async def test_tool_refuses_bad_code_without_asking():
    ctx = Context(settings=Settings.load())
    ctx.brain = FakeBrain(reply="```python\nimport os\nos.system('ls')\n```")
    asked = []

    async def approver(action):
        asked.append(action)
        return True

    ctx.guard.add_approver(approver)
    skill = rn.RunNumbers(ctx)
    out = await skill.run_numbers("list files")
    assert "didn't run" in out and "imports os" in out
    assert asked == []


async def test_tool_asks_then_runs():
    ctx = Context(settings=Settings.load())
    ctx.brain = FakeBrain(reply="```python\nprint('The EMI is 15,900 rupees a month.')\n```")
    asked = []

    async def approver(action):
        asked.append(action)
        return True

    ctx.guard.add_approver(approver)
    out = await rn.RunNumbers(ctx).run_numbers("emi")
    assert asked and asked[0].kind == "shell" and "print(" in asked[0].summary
    assert asked[0].details["code"].startswith("print(")
    assert out == "The EMI is 15,900 rupees a month."


async def test_tool_denied_does_not_run():
    ctx = Context(settings=Settings.load())
    ctx.brain = FakeBrain(reply="print(1)")

    async def approver(action):
        return False

    ctx.guard.add_approver(approver)
    assert "didn't run" in await rn.RunNumbers(ctx).run_numbers("one")


async def test_tool_without_brain():
    ctx = Context(settings=Settings.load())
    assert "brain" in await rn.RunNumbers(ctx).run_numbers("2+2")

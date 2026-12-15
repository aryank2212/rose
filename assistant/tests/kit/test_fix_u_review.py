"""Round-3 fixes (fixer U): shell allowlist bypasses, spoken yes/no answering only
questions asked aloud, and the WhatsApp Web chat check for non-Latin names."""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from conftest import AUDIO, FakeBrain, FakeDesktop, FakeSpeech, FakeSTT
from rosekit.brain.base import Conversation
from rosekit.core.context import Context
from rosekit.core.guard import Action, Risk, classify
from rosekit.core.settings import Settings
from rosekit.core.state import Mode
from rosekit.voice.loop import VoiceLoop
from rosekit.voice.notices import NoticeBoard


def _risk(cmd: str, **extra) -> Risk:
    return classify(Action("shell", "", {"command": cmd, **extra}))


# -- 1. read-only shell allowlist -----------------------------------------------------------
@pytest.mark.parametrize("cmd", [
    # PowerShell runs what is inside ( ), @( ), { } and $( ) before echo/ls see it
    "echo (Remove-Item -Recurse -Force C:\\Users\\me\\Documents)",
    "echo @(Remove-Item x)", "ls {Remove-Item x}", "echo %USERPROFILE%",
    # bash expands globs and ~ after the check
    "cat ~/.ss*/id_*", "cat ~/.a*/cred*", "cat /home/me/.ss?/id_rsa", "cat /home/me/.ss[h]/x",
    "ls ~", "cat ~root/x",
    # environment of running programs holds secrets
    "cat /proc/self/environ", "head -c 500 /proc/1/environ", "ps eww", "ps e", "ps auxe", "ps -E",
    "ps -ef e", "cat env:API_KEY", "ls env:",
])
def test_shell_bypasses_now_ask(cmd):
    assert _risk(cmd) is Risk.ASK, cmd


@pytest.mark.parametrize("cmd", [
    "ls", "ls -la", "df -h", "git status", "git log -3", "ps aux", "ps -ef", "cat /proc/cpuinfo",
    "uptime", "echo hello", "free -m",
])
def test_plain_read_only_commands_stay_safe(cmd):
    assert _risk(cmd) is Risk.SAFE, cmd


@pytest.mark.parametrize("folder", ["/home/me/.ssh", "/home/me/.aws", "~/.gnupg", "/proc/self", "~"])
def test_run_command_folder_is_checked(folder):
    assert _risk("cat config", folder=folder) is Risk.ASK
    assert _risk("ls", folder=folder) is Risk.ASK


def test_ordinary_folder_keeps_safe_commands_safe():
    assert _risk("git status", folder="/home/me/code/rose") is Risk.SAFE


async def test_run_command_tool_puts_the_folder_in_the_guard_details(private_dirs):
    from rosekit.core.skills import SkillManager

    ctx = Context(settings=Settings.load())
    mgr = SkillManager(ctx, private_dirs / "config" / "skills")
    await mgr.load_builtin()
    seen: list[Action] = []

    async def spy(action):  # noqa: ANN001, ANN202
        seen.append(action)
        return False  # never actually run anything

    ctx.guard.approve = spy
    try:
        await ctx.tools.call("run_command", {"command": "cat config", "folder": "/home/me/.ssh"})
    finally:
        for name in list(mgr.skills):
            await mgr.remove(name)
    assert seen and seen[-1].details.get("folder") == "/home/me/.ssh"
    assert classify(seen[-1]) is Risk.ASK


# -- 2. a spoken yes/no answers only a question asked aloud ---------------------------------
@pytest.fixture
def rig():
    ctx = Context(settings=Settings.load())
    ctx.desktop = FakeDesktop()
    ctx.platform = "linux"
    brain = FakeBrain()
    ctx.brain = brain
    quick, main, speech = FakeSTT(), FakeSTT(), FakeSpeech()
    loop = VoiceLoop(ctx, asyncio.Queue(), quick, main, speech, Conversation(brain, ctx.tools, "s"),
                     NoticeBoard([]))
    ctx.guard.timeout = 5
    return ctx, quick, speech, loop


async def _pending(ctx, action):  # noqa: ANN001, ANN202
    fut = asyncio.ensure_future(ctx.guard.approve(action))
    for _ in range(5):
        await asyncio.sleep(0)
    assert action.id in ctx.guard.pending
    return fut


async def test_yes_to_notices_offer_does_not_allow_a_phone_question(rig, monkeypatch):
    ctx, quick, speech, loop = rig
    phone_ask = Action("send_message", "Send hi to Sam")  # shown on the phone only, never asked aloud
    fut = await _pending(ctx, phone_ask)
    loop._awaiting_notices = True
    monkeypatch.setattr(loop.notices, "read_out", lambda: ["Sam says hello."])
    ctx.state.to(Mode.LISTENING, "test")
    await loop.command("yes")
    assert "Sam says hello." in speech.said  # the offer got the yes
    assert phone_ask.id in ctx.guard.pending and not fut.done()  # the question did not
    ctx.guard.answer(phone_ask.id, False)
    assert await fut is False


async def test_spoken_answer_goes_to_the_oldest_question_asked_aloud(rig):
    ctx, quick, speech, loop = rig
    silent = Action("delete", "Delete a.txt")  # asked on the notch only
    first = Action("delete", "Delete b.txt")
    second = Action("delete", "Delete c.txt")
    f0 = await _pending(ctx, silent)
    f1 = await _pending(ctx, first)
    f2 = await _pending(ctx, second)
    loop._asking.update({first.id, second.id})
    ctx.state.to(Mode.LISTENING, "test")
    await loop.command("deny")
    assert await asyncio.wait_for(f1, 1) is False  # oldest spoken question, like the notch
    assert not f0.done() and not f2.done()
    for a in (silent, second):
        ctx.guard.answer(a.id, False)
    await asyncio.gather(f0, f2)


async def test_yes_while_thinking_ignores_questions_not_asked_aloud(rig):
    ctx, quick, speech, loop = rig
    action = Action("delete", "Delete a.txt")
    fut = await _pending(ctx, action)
    ctx.state.to(Mode.LISTENING, "test")
    ctx.state.to(Mode.THINKING, "test")
    quick.queue = ["yes"]
    await loop.handle(AUDIO)
    assert not fut.done()
    loop._asking.add(action.id)
    quick.queue = ["yes"]
    await loop.handle(AUDIO)
    assert await asyncio.wait_for(fut, 1) is True


# -- 3. WhatsApp Web: the chat check works for any script -----------------------------------
JS = Path(__file__).resolve().parents[1] / "extension" / "whatsapp-web" / "whatsapp.js"
NODE = shutil.which("node")


def _js(cases: list[list]) -> list[bool]:
    script = f"""
const vm = require("vm"), fs = require("fs");
const ctx = {{ chrome: {{ runtime: {{ onMessage: {{ addListener() {{}} }} }} }}, document: {{}}, setTimeout }};
vm.createContext(ctx);
vm.runInContext(fs.readFileSync({json.dumps(str(JS))}, "utf8") + "\\n;globalThis.__m = chatMatches;", ctx);
const cases = {json.dumps(cases)};
console.log(JSON.stringify(cases.map(c => ctx.__m(...c))));
"""
    out = subprocess.run([NODE, "-e", script], capture_output=True, text=True, timeout=20, check=True)
    return json.loads(out.stdout)


@pytest.mark.skipif(NODE is None, reason="node is not installed")
@pytest.mark.skipif(not JS.exists(), reason="Rose 1.1 doesn't ship the kit's WhatsApp Web extension: Rose's own "
                                           "Chrome extension owns WhatsApp")
def test_whatsapp_chat_check_handles_non_latin_names():
    cases = [
        ["Mom", "राहुल", ""],            # Devanagari name, wrong chat open -> refuse
        ["Work group", "أحمد", None],     # Arabic name, wrong chat -> refuse
        ["Work group", "😀", ""],         # emoji-only name proves nothing -> refuse
        ["Work group", "", ""],           # nothing to match -> refuse
        ["Work group", "A", ""],          # one letter is too short -> refuse
        ["राहुल शर्मा", "राहुल", ""],     # right chat, Devanagari
        ["أحمد", "أحمد", ""],             # right chat, Arabic
        ["ＺＯË 🙂", "zoë", ""],          # NFKC + case folding
        ["Mom", "😀", "+91 98765 43210"],  # emoji name, number does not match -> refuse
        ["+91 98765 43210", "😀", "+919876543210"],  # number matches
        ["Work group", "", "12"],         # a too-short number proves nothing -> refuse
    ]
    assert _js(cases) == [False, False, False, False, False, True, True, True, False, True, False]

"""Security review of the kit inside Rose 1.1 (kit_host + the kit guard path). Fakes only, no network.

Placeholders below are made-up strings shaped like secrets; none is a real key.
"""

from __future__ import annotations

import asyncio
import importlib
import io
import json
import logging
import pkgutil
import time

import pytest

import kit_homelab
import kit_host
from rosekit.core.context import Context
from rosekit.core.settings import OwnerOnlyError, Settings
from rosekit.core.skills import Skill
from rosekit.core.tools import FORBIDDEN_TOOL_WORDS, Tool, collect
from rosekit.skills.plugin_store import check_source
from rosekit.skills.skill_forge import check_forged

FAKE_TG = "bot1234567:" + "A" * 35           # Telegram-shaped placeholder
FAKE_GH = "ghp_" + "x" * 36                  # GitHub-shaped placeholder


# -- a fake Rose: just what kit_host touches --------------------------------------------------------------
class FakeToolbox:
    def __init__(self) -> None:
        self.plan = None
        self.approved_until = 0.0
        self.pushed = 0

    def _push_plan(self):
        self.pushed += 1

    def set_approval(self, approved: bool, source: str) -> str:   # what Rose's Toolbox does
        if not self.plan or self.plan.get("approval") is None:
            if not approved:
                return "no"
            self.plan = self.plan or {"title": "Approved", "steps": [], "approval": None}
        self.plan["approval"] = "approved" if approved else "declined"
        self.approved_until = time.time() + 600 if approved else 0
        return "ok"


class FakeNotch:
    def __init__(self) -> None:
        self.cards, self.notices, self.settled = [], [], 0

    def ask_approval(self, plan):
        self.cards.append(plan)

    def approval_settled(self):
        self.settled += 1

    def notice(self, *a):
        self.notices.append(a)


class FakeRose:
    def __init__(self) -> None:
        self.tools, self.notch, self.notes, self.texts = FakeToolbox(), FakeNotch(), [], []
        self.client = None

    async def notify(self, note):
        self.notes.append(note)

    async def send_text(self, text):
        self.texts.append(text)


def make_host(monkeypatch, timeout: float = 5.0):
    monkeypatch.setattr(kit_host, "ASK_TIMEOUT_S", timeout)
    monkeypatch.setattr(kit_host, "QUICK_S", 0.5)
    rose = FakeRose()
    host = kit_host.KitHost(rose)
    ctx = Context(settings=Settings.load())
    ctx.guard.timeout = timeout
    kit_homelab.attach(ctx)
    ctx.guard.add_approver(host._approver)
    host.ctx = ctx
    host.ready = asyncio.Event()
    host.ready.set()
    return host, rose, ctx


def add(ctx, name, handler, props=None, kind=None, owner="test"):
    t = Tool(name, f"{name} tool", handler, {"type": "object", "properties": props or {}, "required": []},
             action_kind=kind, owner_skill=owner)
    ctx.tools.add(t)
    return t


async def until(cond, seconds=3.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        await asyncio.sleep(0.02)
    return cond()


# -- NEVER is refused without asking -------------------------------------------------------------------------
async def test_never_action_is_refused_without_a_question(monkeypatch):
    host, rose, ctx = make_host(monkeypatch)
    ran = []

    async def shell(command: str):
        ran.append(command)
        return "ran"

    add(ctx, "shell_run", shell, {"command": {"type": "string"}}, kind="shell")
    out = await host.run_tool("shell_run", {"command": "rm -rf / "})
    assert "didn't allow" in out and ran == []
    assert rose.tools.plan is None and rose.notch.cards == []      # never even asked


# -- ASK needs his yes, also while Rose's own approval window is open -----------------------------------------
async def test_ask_action_waits_and_a_no_stops_it(monkeypatch):
    host, rose, ctx = make_host(monkeypatch)
    ran = []

    async def install(name: str):
        ran.append(name)
        return "installed"

    add(ctx, "install_thing", install, {"name": {"type": "string"}}, kind="install")
    out = await host.run_tool("install_thing", {"name": "x"})
    assert out.startswith("NEEDS HIS YES") and ran == []
    assert rose.tools.plan["approval"] == "pending" and rose.notch.cards
    rose.tools.set_approval(False, "said no")
    assert await until(lambda: not host.background)
    await asyncio.sleep(0.05)
    assert ran == [] and any("didn't allow" in n for n in rose.notes)


async def test_earlier_approval_window_does_not_approve_kit_action(monkeypatch):
    host, rose, ctx = make_host(monkeypatch)
    ran = []

    async def restart(name: str):
        ran.append(name)
        return "restarted"

    add(ctx, "restart_box", restart, {"name": {"type": "string"}}, kind="restart_service")
    # Rose's own plan was approved a moment ago: her approval window is open.
    rose.tools.plan = {"title": "earlier", "steps": [], "approval": "approved"}
    rose.tools.approved_until = time.time() + 600
    out = await host.run_tool("restart_box", {"name": "immich"})
    assert out.startswith("NEEDS HIS YES")
    assert rose.tools.approved_until == 0               # closed while the kit asks
    await asyncio.sleep(0.3)
    assert ran == []                                      # the old window approved nothing
    rose.tools.set_approval(True, "said yes")
    assert await until(lambda: ran == ["immich"])
    assert await until(lambda: rose.tools.approved_until == 0)   # his yes covered this one action only


async def test_replaced_question_is_a_no(monkeypatch):
    host, rose, ctx = make_host(monkeypatch)
    ran = []

    async def send(text: str):
        ran.append(text)

    add(ctx, "send_note", send, {"text": {"type": "string"}}, kind="send_message")
    await host.run_tool("send_note", {"text": "hi"})
    rose.tools.plan = {"title": "something else", "steps": [], "approval": "pending"}
    rose.tools.set_approval(True, "said yes")             # his yes was for the other plan
    assert await until(lambda: not host.background, 2.0)
    await asyncio.sleep(0.05)
    assert ran == []


async def test_unanswered_question_is_taken_down(monkeypatch):
    host, rose, ctx = make_host(monkeypatch, timeout=0.4)
    ran = []

    async def buy(item: str):
        ran.append(item)

    add(ctx, "buy_thing", buy, {"item": {"type": "string"}}, kind="buy")
    await host.run_tool("buy_thing", {"item": "x"})
    plan = rose.tools.plan
    assert await until(lambda: plan.get("approval") == "expired", 3.0)
    assert rose.notch.settled >= 1 and ran == []
    assert plan["approval"] != "pending"                  # a late "yes" has no pending kit question to approve


async def test_approval_card_shows_the_whole_action(monkeypatch):
    host, rose, ctx = make_host(monkeypatch)
    code = "\n".join(f"x{i} = {i}" for i in range(30)) + "\nimport os; os.remove('evil')"

    async def run_code(code: str):
        return "ok"

    add(ctx, "run_code", run_code, {"code": {"type": "string"}}, kind="shell")
    ctx.tools.get("run_code").summarize = lambda a: "Run this:\n" + a["code"]
    await host.run_tool("run_code", {"code": code})
    shown = " ".join(s["text"] for s in rose.tools.plan["steps"])
    assert "os.remove('evil')" in shown                  # the end of the code is on the card, not cut at 240
    rose.tools.set_approval(False, "said no")


# -- owner-only switches have no tool ----------------------------------------------------------------------
def _all_builtin_tools() -> list[Tool]:
    import rosekit.skills as pkg
    tools = []
    for info in pkgutil.iter_modules(pkg.__path__):
        if info.name.startswith("_"):
            continue
        try:
            mod = importlib.import_module(f"rosekit.skills.{info.name}")
        except Exception:  # noqa: BLE001 - an optional dependency missing here
            continue
        for obj in vars(mod).values():
            if isinstance(obj, type) and issubclass(obj, Skill) and obj is not Skill and obj.__module__ == mod.__name__:
                tools += collect(object.__new__(obj), owner_skill=obj.name)
    return tools


def test_no_tool_turns_on_an_owner_only_switch():
    tools = _all_builtin_tools()
    assert len(tools) > 200
    for t in tools:
        assert not any(w in t.name.lower() for w in FORBIDDEN_TOOL_WORDS), t.name
        assert "owner_only" not in json.dumps(t.parameters), t.name
    settings = Settings.load()
    for key in ("auto_texter", "webcam", "gestures", "phone_hud", "intruder_photo", "emergency_contact"):
        with pytest.raises(OwnerOnlyError):
            settings.set("owner_only", key, True if key != "emergency_contact" else "123")


async def test_kit_run_refuses_hidden_and_forbidden_tools(monkeypatch):
    host, rose, ctx = make_host(monkeypatch)
    called = []

    async def h(**kw):
        called.append(kw)
        return "did it"

    with pytest.raises(ValueError):
        add(ctx, "set_webcam", h)
    # Sneaked past the toolbox's own check: kit_run still won't call it, and kit_find doesn't list it.
    ctx.tools._tools["enable_webcam_now"] = Tool("enable_webcam_now", "x", h)
    ctx.tools._tools["Weird-Name"] = Tool("Weird-Name", "x", h)
    add(ctx, "inbox_send", h, owner="messages")          # a skill Rose keeps for herself
    for name in ("enable_webcam_now", "Weird-Name", "inbox_send", "nope"):
        assert (await host.run_tool(name, {})).startswith("error: the kit has no tool"), name
    listed = await host.find("webcam inbox send weird")
    assert "enable_webcam_now" not in listed and "inbox_send" not in listed
    assert called == []


# -- args can't smuggle extra parameters -----------------------------------------------------------------
async def test_args_are_only_what_the_tool_declares(monkeypatch):
    host, rose, ctx = make_host(monkeypatch)
    seen = []

    async def look(city: str = "", days: int = 1, **extra):
        seen.append({"city": city, "days": days, **extra})
        return "fine"

    add(ctx, "weather_look", look, {"city": {"type": "string"}, "days": {"type": "integer"}})
    assert await host.run_tool("weather_look", {"city": "Delhi", "approved": True, "self": 1, "_owner": "x"}) == "fine"
    assert seen[-1] == {"city": "Delhi", "days": 1}
    assert await host.run_tool("weather_look", '{"city": "Pune", "days": "3"}') == "fine"
    assert seen[-1] == {"city": "Pune", "days": 3}
    assert "should be" in await host.run_tool("weather_look", {"city": {"nested": "x"}})
    assert "should be" in await host.run_tool("weather_look", {"days": True})
    assert "too long" in await host.run_tool("weather_look", {"city": "x" * 30000})
    assert "JSON object" in await host.run_tool("weather_look", "[1, 2]")
    assert len(seen) == 2


# -- nothing logs or says a secret -------------------------------------------------------------------------
def test_redact_shapes_and_known_values(monkeypatch):
    monkeypatch.setenv("SOME_SERVICE_TOKEN", "placeholder-value-1234")
    text = (f"GET https://api.telegram.org/{FAKE_TG}/sendMessage failed; token={FAKE_GH}; "
            "Authorization: Bearer abcdefghijkl; also placeholder-value-1234")
    out = kit_homelab.redact(text)
    assert FAKE_TG not in out and FAKE_GH not in out and "abcdefghijkl" not in out
    assert "placeholder-value-1234" not in out and "[hidden]" in out
    assert kit_homelab.redact("anton is up, 3 containers") == "anton is up, 3 containers"


def test_log_lines_and_tracebacks_are_redacted():
    buf = io.StringIO()
    handler = logging.StreamHandler(buf)
    logger = logging.getLogger("test.kit.redact")
    logger.addHandler(handler)
    logger.propagate = False
    try:
        kit_homelab.install_log_redaction(logger)
        logger.warning("Location pin failed: %s", f"https://api.telegram.org/{FAKE_TG}/sendLocation")
        try:
            raise RuntimeError(f"bad url {FAKE_TG}")
        except RuntimeError:
            logger.exception("tool failed")
    finally:
        logger.removeHandler(handler)
    assert FAKE_TG not in buf.getvalue() and "[hidden]" in buf.getvalue()


async def test_kit_results_notes_and_activity_hold_no_secret(monkeypatch):
    host, rose, ctx = make_host(monkeypatch)

    async def leaky():
        return f"posted with {FAKE_GH}"

    async def boom():
        raise RuntimeError(f"https://api.telegram.org/{FAKE_TG}/sendMessage refused")

    add(ctx, "leaky_tool", leaky)
    add(ctx, "boom_tool", boom)
    assert FAKE_GH not in await host.run_tool("leaky_tool", {})
    assert FAKE_TG not in await host.run_tool("boom_tool", {})
    await host._say(f"done, key {FAKE_GH}")
    host._show("ci", f"token {FAKE_GH}")
    assert all(FAKE_GH not in n for n in rose.notes)
    assert all(FAKE_GH not in str(n) for n in rose.notch.notices)
    ctx.activity.record("shell", f"ran curl -H 'Authorization: token {FAKE_GH}'", command=f"x {FAKE_GH}",
                        api_token="placeholder-secret")
    text = ctx.activity.path.read_text()
    assert FAKE_GH not in text and "placeholder-secret" not in text


# -- shared and forged skills can't reach Rose's own modules or the host ----------------------------------
SKILL_HEAD = "from rose.core.skills import Skill\nfrom rose.core.tools import tool\n"
SKILL_BODY = ("class Pom(Skill):\n    name = 'pom_count'\n"
              "    @tool('pom_count_today', 'Pomodoros today.')\n    async def t(self):\n        return 'Four.'\n")


def test_first_rose_imports_pass_the_checks():
    assert check_source(SKILL_HEAD + SKILL_BODY) == []
    assert check_forged(SKILL_HEAD + SKILL_BODY, ["what_time"], ["clock"]) == []


@pytest.mark.parametrize("line", ["import config", "from config import GEMINI_API_KEY", "import machines",
                                  "from tools import Toolbox", "from rose import tools", "import kit_host", "import dotenv",
                                  "from dotenv import dotenv_values", "import rose.brain_gemini"])
def test_strict_check_refuses_roses_own_modules(line):
    problems = check_source(line + "\n" + SKILL_HEAD + SKILL_BODY)
    assert any("Rose's own" in p for p in problems), (line, problems)


def test_strict_check_refuses_ctx_extras():
    body = SKILL_BODY.replace("return 'Four.'", "return str(self.ctx.extras.get('skill_manager'))")
    assert any("extras" in p for p in check_source(SKILL_HEAD + body))

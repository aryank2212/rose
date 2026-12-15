"""Rose 1.1 overlap: CLOVE's version is in charge where the kit and CLOVE both have a feature (kit_overlap.py)."""

from __future__ import annotations

import asyncio
import time
from datetime import date
from types import SimpleNamespace

import pytest

import kit_host
import kit_overlap

SMALL = {"focus", "habits", "body_breaks", "brief", "weekly_review", "space", "mission_clock", "system",
         "expenses", "welcome_back"}


class Notch:
    def __init__(self) -> None:
        self.shown: list[tuple] = []

    def notice(self, *a) -> None:
        self.shown.append(a)

    def ask_approval(self, plan) -> None:  # noqa: ANN001
        pass


class TB:
    plan = None
    approved_until = 0

    def _push_plan(self) -> None:
        pass


class FakeFocus:
    def __init__(self) -> None:
        self.until = 0.0
        self.started = 0.0

    @property
    def active(self) -> bool:
        return time.time() < self.until

    def start(self, minutes: float) -> str:
        self.started, self.until = time.time(), time.time() + minutes * 60
        return f"Focus mode for {int(minutes)} minutes"

    def stop(self, early: bool = True) -> str:
        if not self.active:
            return "Focus mode isn't on."
        self.until = 0.0
        return "Focus session over."


class Rose:
    client = None

    def __init__(self) -> None:
        self.notch = Notch()
        self.tools = TB()
        self.muted = False
        self.silent = False
        self.mode = "off"
        self.held_notes: list[str] = []
        self.notes: list[str] = []
        self.focus = FakeFocus()

    async def notify(self, note: str) -> None:
        self.notes.append(note)

    async def send_text(self, text: str) -> None:
        pass


def fake_modules(quiet: dict) -> dict:
    habits: dict[str, list] = {}

    def log_habit(name, note=""):  # noqa: ANN001, ANN202
        habits.setdefault(name, []).append(note)
        return f"Logged '{name}'. Total: {len(habits[name])}."

    rose_undo: dict = {"item": None}

    async def undo_last(j):  # noqa: ANN001, ANN202
        return "Rose undid her own change."

    return {
        "config": SimpleNamespace(ANTON_HOST="", PROJECTS_DIR=""),
        "interaction": SimpleNamespace(in_quiet_hours=lambda: quiet["on"]),
        "screentime": SimpleNamespace(week=lambda: "12 h this week: YouTube 4 h"),
        "memory": SimpleNamespace(when_range=lambda period, t: (t - 30 * 86400, t + 1)),
        "morning": SimpleNamespace(gather=lambda a, now=None: "It is Monday."),
        "care": SimpleNamespace(weekly=lambda now=None: "Shipped: rose: 3 commits"),
        "habit_tracker": SimpleNamespace(log_habit=log_habit,
                                         status=lambda name: f"'{name}': {len(habits.get(name, []))} entries.",
                                         list_habits=lambda: ", ".join(habits) or "no habits"),
        "expenses": SimpleNamespace(summary=lambda period="this month", now=None: f"Spent ₹500 {period}."),
        "undo": SimpleNamespace(KEEP_S=600, last=lambda: rose_undo["item"], undo_last=undo_last, state=rose_undo),
    }


@pytest.fixture
async def setup(monkeypatch: pytest.MonkeyPatch):
    quiet = {"on": False}
    mods = fake_modules(quiet)
    orig = kit_overlap.install
    monkeypatch.setattr(kit_overlap, "install", lambda h, modules=None: orig(h, mods))
    monkeypatch.setattr(kit_host.KitHost, "_builtin_names", staticmethod(lambda: set(SMALL)))
    a = Rose()
    host = kit_host.KitHost(a)
    await host.run()
    assert host.ctx is not None, host.error
    yield SimpleNamespace(host=host, a=a, mods=mods, quiet=quiet)
    await host.stop()


# ---- the table -----------------------------------------------------------------------------------------------------
def test_every_hidden_tool_is_a_real_kit_tool_and_named_in_the_table():
    from pathlib import Path
    import re
    src = "\n".join(p.read_text(encoding="utf-8") for p in Path(kit_overlap.__file__).parent.glob("rosekit/skills/*.py"))
    names = set(re.findall(r'@tool\(\s*"([a-z_0-9]+)"', src))
    missing = sorted(set(kit_overlap.KIT_HIDDEN_TOOLS) - names)
    assert not missing, missing
    table = (Path(kit_overlap.__file__).parent / "KIT_FEATURES.md").read_text(encoding="utf-8")
    for name in kit_overlap.KIT_HIDDEN_TOOLS:
        assert name in table, name
    assert table.count("| R") >= 36 and table.count("| I") >= 50     # every one of the 86 has a row


def test_rose_owns_points_to_roses_own_tool():
    assert "care (action=weekly)" in kit_overlap.rose_owns("weekly review")
    assert "volume" in kit_overlap.rose_owns("set the volume")
    assert kit_overlap.rose_owns("orbit simulator") == ""
    assert not kit_overlap.visible("start_focus") and kit_overlap.visible("focus_streak")


# ---- the host hooks -----------------------------------------------------------------------------------------------
async def test_hidden_tools_are_not_offered_or_run(setup):
    host = setup.host
    assert "volume" in host.ctx.tools.names                   # still there for the kit's own use (moods)
    assert "volume" not in {t.name for t in host._tools()}
    out = await host.find("start focus for 25 minutes")
    assert "start_focus" not in out and "focus (action=start)" in out
    assert "focus_streak" in await host.find("focus streak")
    out = await host.run_tool("open_app", {"name": "firefox"})
    assert out.startswith("error: Rose does this herself") and "open_app" in out


async def test_rose_owned_timers_are_off(setup):
    host = setup.host
    await asyncio.sleep(0)
    for name in ("brief", "weekly_review"):
        task = host.skills.skills[name].task
        assert task is None or task.cancelled() or task.done(), name
    assert host.skills.skills["welcome_back"].active is False


# ---- quiet times -------------------------------------------------------------------------------------------------
async def test_kit_notices_wait_while_muted_or_dnd(setup):
    host, a = setup.host, setup.a
    a.mode = "dnd"
    await host._on_notice({"text": "Price drop on the keyboard.", "priority": "high", "kind": "price"})
    await host._on_notice({"text": "Build passed.", "priority": "normal", "kind": "ci"})
    assert not a.notes and not a.notch.shown
    assert len(a.held_notes) == 2 and "Price drop" in a.held_notes[0]
    a.mode, a.muted = "off", True
    await host._on_notice({"text": "Meteor shower tonight.", "priority": "high", "kind": "sky"})
    assert len(a.held_notes) == 3 and not a.notes


async def test_focus_and_quiet_hours_only_show_non_urgent_notices(setup):
    host, a = setup.host, setup.a
    a.focus.start(30)
    await host._on_notice({"text": "Price drop on the keyboard.", "priority": "high", "kind": "price"})
    assert not a.notes and a.notch.shown                       # shown on the notch, not spoken
    await host._on_notice({"text": "Time to stretch.", "priority": "high", "kind": "breaks"})
    assert any("stretch" in n for n in a.notes)                # breaks belong to focus blocks
    a.focus.stop()
    a.notes.clear()
    setup.quiet["on"] = True
    await host._on_notice({"text": "GSoC: proposals open in 3 days.", "priority": "high", "kind": "gsoc"})
    assert not a.notes
    setup.quiet["on"] = False
    await host._on_notice({"text": "GSoC: proposals open in 3 days.", "priority": "high", "kind": "gsoc"})
    assert any("GSoC" in n for n in a.notes)


async def test_suit_chimes_are_silent_while_muted(setup):
    host, a = setup.host, setup.a
    played: list[str] = []

    class Suit:
        def chime(self, kind: str) -> bool:
            played.append(kind)
            return True

    host.skills.skills["suit_sounds"] = Suit()
    kit_overlap._gate_chimes(host)
    sk = host.skills.skills["suit_sounds"]
    a.muted = True
    assert sk.chime("done") is False
    a.muted = False
    assert sk.chime("done") is True and played == ["done"]
    del host.skills.skills["suit_sounds"]


# ---- bridges -----------------------------------------------------------------------------------------------------
async def test_morning_briefing_gets_the_kit_lines(setup):
    host, a, mods = setup.host, setup.a, setup.mods

    async def radar() -> str:
        return "Headlines: space, a new rocket."

    host.ctx.extras.setdefault("brief_hooks", {})["test"] = radar
    host.ctx.extras["missions"] = lambda: [{"name": "GSoC proposal", "at": time.time() + 2 * 86400 + 60}]
    await host.ctx.tools.call("add_habit", {"habit": "read"})
    text = await asyncio.to_thread(mods["morning"].gather, a)
    assert text.startswith("It is Monday.")                    # CLOVE's own briefing first, unchanged
    assert "Headlines: space" in text and "Space fact: " in text
    assert "Missions this week: GSoC proposal in 2 days" in text and "Habits left today: read." in text
    assert mods["morning"].gather(a) == "It is Monday."         # on the loop itself it never blocks


async def test_weekly_review_gets_screen_time_focus_and_habits(setup):
    host, a, mods = setup.host, setup.a, setup.mods
    kit_overlap.record_focus(host, 40)
    await host.ctx.tools.call("add_habit", {"habit": "run"})
    await host.ctx.tools.call("habit_done", {"habit": "run"})
    text = await asyncio.to_thread(mods["care"].weekly)
    assert text.startswith("Shipped: rose")
    assert "Screen time: 12 h this week" in text and "Focus: 0 h 40 m on 1 days" in text and "run 1 of 7" in text


async def test_roses_focus_session_counts_toward_the_kit_streak(setup):
    host, a = setup.host, setup.a
    a.focus.start(50)
    assert host.ctx.extras.get("focus_until") == a.focus.until
    assert host.skills.skills["body_breaks"].focus_started == a.focus.started
    a.focus.started -= 30 * 60                                   # thirty minutes in
    assert a.focus.stop() == "Focus session over."               # CLOVE's own answer, unchanged
    log = host.skills.skills["focus"].log.load()
    assert log[date.today().isoformat()] == 30
    assert "focus_until" not in host.ctx.extras
    a.focus.stop()                                               # a second stop doesn't count it twice
    assert host.skills.skills["focus"].log.load()[date.today().isoformat()] == 30


async def test_logged_habit_is_ticked_off_in_the_kit(setup):
    host, mods = setup.host, setup.mods
    await host.ctx.tools.call("add_habit", {"habit": "run 3 km"})
    await host.ctx.tools.call("add_habit", {"habit": "read"})
    out = mods["habit_tracker"].log_habit("run 3 km")
    assert out.startswith("Logged 'run 3 km'. Total: 1.") and "Habits left today: read." in out
    data = host.skills.skills["habits"].file.load()
    assert "run 3 km" in data["done"][date.today().isoformat()]
    assert "This week: 1 of 7" in mods["habit_tracker"].status("run 3 km")
    mods["habit_tracker"].log_habit("meditate")                 # a new one is tracked in the kit too
    assert "meditate" in host.skills.skills["habits"].file.load()["habits"]


async def test_spending_adds_what_the_kit_logged(setup):
    host, mods = setup.host, setup.mods
    assert mods["expenses"].summary("this month") == "Spent ₹500 this month."
    await host.ctx.tools.call("add_expense", {"amount": 250, "what": "pizza", "category": "food"})
    out = mods["expenses"].summary("this month")
    assert out.startswith("Spent ₹500 this month.") and "Also logged by voice or from bank statements" in out
    assert "food" in out


async def test_undo_takes_the_newer_change(setup):
    host, mods = setup.host, setup.mods
    undone: list[str] = []

    async def revert() -> str:
        undone.append("brightness")
        return "ok"

    mods["undo"].state["item"] = (time.time() - 60, "set the volume", "volume", {})
    host.ctx.undo.push("set the brightness to 40", revert)
    out = await mods["undo"].undo_last(None)
    assert "Undone" in out and undone == ["brightness"]
    mods["undo"].state["item"] = (time.time() + 1, "set the volume", "volume", {})
    host.ctx.undo.push("set the brightness to 60", revert)
    assert await mods["undo"].undo_last(None) == "Rose undid her own change."


async def test_uninstall_puts_clove_back(setup):
    host, a, mods = setup.host, setup.a, setup.mods
    kit_overlap.uninstall()
    assert mods["morning"].gather(a) == "It is Monday."
    assert mods["care"].weekly() == "Shipped: rose: 3 commits"
    assert "start" not in a.focus.__dict__ and "stop" not in a.focus.__dict__

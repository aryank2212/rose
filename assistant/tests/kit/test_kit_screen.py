"""kit_screen: the kit's screen and voice on Rose Notch and Rose's window, with fakes for both."""

from __future__ import annotations

import asyncio
import threading
import time

import numpy as np
import pytest

import kit_screen
from rosekit.core.context import Context
from rosekit.core.settings import Settings


class FakeNotch:
    def __init__(self, available: bool = True) -> None:
        self.available = available
        self.notices: list[tuple] = []
        self.lives: list[tuple[str, dict]] = []

    def notice(self, app, kind, sender, text=""):  # noqa: ANN001
        self.notices.append((app, kind, sender, text))

    def live(self, op, **fields):  # noqa: ANN001
        self.lives.append((op, fields))


class FakeUI:
    def __init__(self) -> None:
        self.sent: list[dict] = []

    def send(self, **msg):  # noqa: ANN003
        self.sent.append(msg)


class FakeSpeaker:
    def __init__(self) -> None:
        self.written: list[bytes] = []

    def write(self, pcm: bytes) -> None:
        self.written.append(pcm)


class FakeTools:
    def __init__(self) -> None:
        self.customized: list[tuple[str, str]] = []

    def _customize(self, a: dict) -> str:
        self.customized.append((a["key"], a["value"]))
        return f"set {a['key']} {a['value']}."


class FakeRose:
    def __init__(self) -> None:
        self.notch = FakeNotch()
        self.ui = FakeUI()
        self.speaker = FakeSpeaker()
        self.tools = FakeTools()
        self.connected = True
        self.mic = object()                       # like real Rose: a mic, a brain listening, not muted
        self.brains = {"gemini": object()}
        self.active, self.switching = "gemini", ""
        self.muted = self.silent = False
        self.notes: list[str] = []

    async def notify(self, note: str) -> None:
        self.notes.append(note)

    def speaking(self) -> bool:
        return False


class FakeHost:
    def __init__(self, a=None) -> None:  # noqa: ANN001
        self.a = a or FakeRose()
        self.skills = None

    async def _say(self, text: str) -> None:
        await kit_screen.say(self, text)

    def _show(self, kind: str, text: str) -> None:
        kit_screen.show(self, kind, text)


@pytest.fixture
def host():
    return FakeHost()


@pytest.fixture
async def screen(host):  # noqa: ANN001
    ctx = Context(settings=Settings.load())
    s = kit_screen.install(host, ctx)
    s.earcons = lambda: (True, 0.18)
    s.user_name = lambda: "Aryan"
    s.prefs = lambda: {"persona": "butler", "style": "normal"}
    s.catch_up = lambda since: "Nothing new since 10:00."
    s.reminders_today = lambda: 2
    yield s
    s.uninstall()


# ---- what goes where ------------------------------------------------------------------------------------
async def test_panels_go_to_window_card_and_notch(screen, host):  # noqa: ANN001
    host.ctx = screen.ctx
    screen.ctx.show("news", "1. one\n2. two\n3. three\n4. four")
    report = [m for m in host.a.ui.sent if m["type"] == "report"]
    assert report and report[0]["title"] == "Rose kit: News" and "4. four" in report[0]["text"]
    assert host.a.notch.notices == [("Rose", "message", "News", "1. one 2. two 3. three")]


async def test_voice_state_and_captions_are_dropped(screen, host):  # noqa: ANN001
    for kind in ("listening", "thinking", "speaking", "asleep", "muted", "you", "rose", "ask", "_x"):
        screen.ctx.show(kind, "something")
    await screen.ctx.say("hello there")       # say also shows a "rose" line: not drawn twice
    assert host.a.notch.notices == [] and host.a.ui.sent == []
    assert any("hello there" in n for n in host.a.notes)


async def test_chatty_kinds_are_throttled_and_repeats_dropped(screen, host):  # noqa: ANN001
    screen.ctx.show("mode", "Dictation on")
    screen.ctx.show("mode", "Dictation off")     # within the mode gap
    screen.ctx.show("mode", "Dictation on")
    assert len(host.a.notch.notices) == 1
    toasts = [m for m in host.a.ui.sent if m["type"] == "toast"]
    assert [t["text"] for t in toasts] == ["Dictation on"]
    screen.ctx.show("mode", "")                    # a clear never shows an empty line
    assert len(host.a.notch.notices) == 1


def test_throttle_gap_and_repeat():
    now = [0.0]
    t = kit_screen.Throttle(clock=lambda: now[0])
    assert t.allow("news", "a")
    assert not t.allow("news", "b")              # same kind inside the default gap
    now[0] += 3
    assert t.allow("news", "b")
    now[0] += 3
    assert not t.allow("news", "a")              # same text inside REPEAT_S
    now[0] += kit_screen.REPEAT_S
    assert t.allow("news", "a")


async def test_private_kinds_stay_in_the_window(screen, host):  # noqa: ANN001
    screen.ctx.show("phone_hud", "Phone HUD (same Wi-Fi only): http://192.168.1.5:8771/p/hud?key=SECRETKEY")
    screen.ctx.show("ocr", "my bank balance is 10")
    notch_text = " ".join(n[3] for n in host.a.notch.notices)
    assert "SECRETKEY" not in notch_text and "bank" not in notch_text
    assert "It's in Rose's window." in notch_text
    assert any("SECRETKEY" in m.get("text", "") for m in host.a.ui.sent if m["type"] == "report")


async def test_chess_board_is_monospace(screen, host):  # noqa: ANN001
    screen.ctx.show("chess", "r n b q\np p p p")
    card = next(m for m in host.a.ui.sent if m["type"] == "report")
    assert card["text"].startswith("```\n") and card["text"].endswith("\n```")


async def test_show_from_another_thread_lands_on_the_loop(screen, host):  # noqa: ANN001
    th = threading.Thread(target=lambda: screen.ctx.show("alert", "Disk almost full"))
    th.start()
    th.join()
    assert host.a.notch.notices == []             # not touched from the other thread
    await asyncio.sleep(0.05)
    assert host.a.notch.notices and host.a.notch.notices[0][3] == "Disk almost full"


async def test_kit_host_show_and_say_go_through_kit_screen():
    import kit_host

    a = FakeRose()
    h = kit_host.KitHost(a)
    h._show("alert", "Battery low")
    await h._say("Done with the backup")
    assert a.notch.notices[0][2:] == ("Alert", "Battery low")
    assert any(m["type"] == "toast" and m["level"] == "warn" for m in a.ui.sent)
    assert a.notes and "Done with the backup" in a.notes[0]


# ---- mission clock on Rose Notch ---------------------------------------------------------------------------
async def test_missions_become_notch_timers_only_when_they_change(screen, host):  # noqa: ANN001
    now = time.time()
    missions = [{"name": "GSoC proposal", "at": now + 3 * 86400}, {"name": "Exam", "at": now + 3600}]
    screen.ctx.extras["missions"] = lambda: list(missions)
    assert screen.sync_missions(force=True)
    ops = host.a.notch.lives
    assert ops[0] == ("timer-cancel", {"label": "Mission: "})
    timers = [f for op, f in ops if op == "timer"]
    assert [t["label"] for t in timers] == ["Mission: Exam", "Mission: GSoC proposal"]
    assert 3500 < timers[0]["seconds"] <= 3600
    host.a.notch.lives.clear()
    screen.ctx.show("badge", "T-1h 0m")           # the minute tick: nothing changed, nothing pushed
    assert host.a.notch.lives == [] and host.a.notch.notices == []
    missions.pop()
    screen.ctx.show("badge", "T-3d 0h")
    assert [op for op, _ in host.a.notch.lives] == ["timer-cancel", "timer"]


async def test_missions_wait_for_rose_notch(screen, host):  # noqa: ANN001
    host.a.notch.available = False
    screen.ctx.extras["missions"] = lambda: [{"name": "Demo", "at": time.time() + 600}]
    assert not screen.sync_missions()
    host.a.notch.available = True
    assert screen.sync_missions()                   # it came up: pushed now even though the list didn't change


# ---- pages open in his browser through Rose ---------------------------------------------------------------
async def test_local_pages_open_through_rose_and_others_as_before(screen):  # noqa: ANN001
    from rosekit.desktop import extras

    opened, before = [], []
    screen.open_url = opened.append
    screen._orig_open = before.append
    extras.open_path("http://127.0.0.1:8770/p/hud")
    extras.open_path("/home/me/chart.png")
    extras.open_path("http://192.168.1.5:8771/p/hud")
    assert opened == ["http://127.0.0.1:8770/p/hud"]
    assert before == ["/home/me/chart.png", "http://192.168.1.5:8771/p/hud"]


def test_uninstall_puts_the_opener_back(host):  # noqa: ANN001
    from rosekit.desktop import extras

    orig = extras.open_path
    s = kit_screen.install(host, Context(settings=Settings.load()))
    assert extras.open_path is not orig
    s.uninstall()
    assert extras.open_path is orig


def test_install_sets_quiet_defaults(screen):  # noqa: ANN001
    st = screen.ctx.settings
    assert st.get("suit_sounds", "on") is False
    assert st.get("hud", "welcome_back") is False
    assert "tk_call" not in screen.ctx.extras


# ---- skills that Rose already has ---------------------------------------------------------------------
async def _load(screen, host, *names):  # noqa: ANN001, ANN202
    from rosekit.core import paths
    from rosekit.core.skills import SkillManager

    sm = SkillManager(screen.ctx, paths.skills_dir())
    screen.ctx.extras["skill_manager"] = sm
    screen.ctx.extras["skills_failed"] = sm.failed
    await sm.load_builtin(only=set(names))
    host.skills = sm
    kit_screen.adapt(host)
    return sm


async def test_personality_presets_set_roses_persona(screen, host):  # noqa: ANN001
    sm = await _load(screen, host, "personality")
    out = await screen.ctx.tools.call("personality_preset", {"name": "be like Jarvis"})
    assert host.a.tools.customized == [("persona", "butler"), ("style", "normal")]
    assert "set persona butler" in out
    host.a.tools.customized.clear()
    await screen.ctx.tools.call("personality_preset", {"name": "buddy"})
    assert host.a.tools.customized[0] == ("persona", "friend")
    host.a.tools.customized.clear()
    await screen.ctx.tools.call("set_personality", {"trait": "chattiness", "level": "low"})
    assert host.a.tools.customized == [("style", "brief")]
    status = await screen.ctx.tools.call("personality_status", {})
    assert "butler" in status
    assert "personality_prompt" not in screen.ctx.extras
    for name in list(sm.skills):
        await sm.remove(name)


async def test_welcome_back_is_roses_and_miss_merges(screen, host):  # noqa: ANN001
    sm = await _load(screen, host, "welcome_back")
    screen.catch_up = lambda since: "Since 10:00 (while he was away):\nMessages:\n- Mom"
    out = await screen.ctx.tools.call("what_did_i_miss", {})
    assert out.startswith("Since 10:00") and "Mom" in out
    wb = sm.skills["welcome_back"]
    wb.on_command(time.time() + 10 * 3600)             # a long gap: the kit's own line stays quiet
    assert wb.pending is None
    for name in list(sm.skills):
        await sm.remove(name)


async def test_suit_sounds_play_quietly_through_roses_speaker(screen, host):  # noqa: ANN001
    sm = await _load(screen, host, "suit_sounds")
    suit = sm.skills["suit_sounds"]
    assert suit.chime("done") is False                 # off by default here
    await screen.ctx.tools.call("suit_sounds", {"on": True})
    await asyncio.sleep(0.2)
    assert host.a.speaker.written
    pcm = np.frombuffer(b"".join(host.a.speaker.written), dtype=np.int16)
    assert np.max(np.abs(pcm)) <= int(0.18 * 32767) + 1      # no louder than Rose's earcons
    host.a.speaker.written.clear()
    suit.throttle.last = -1e9
    host.a.speaking = lambda: True                    # never over her voice
    suit.chime("warning")
    await asyncio.sleep(0.2)
    assert host.a.speaker.written == []
    for name in list(sm.skills):
        await sm.remove(name)


async def test_ambient_is_a_local_page(screen, host):  # noqa: ANN001
    from rosekit.core.pages import get_pages

    sm = await _load(screen, host, "ambient")
    amb = sm.skills["ambient"]
    pages = get_pages(screen.ctx)
    assert amb.url() == pages.url("ambient") and amb.url().startswith("http://127.0.0.1:")
    assert "/p/ambient/state.json" in pages.pages["ambient"].html
    opened = []
    screen.open_url = opened.append
    screen.ctx.extras["ambient_data"] = _ambient_data
    await screen.ctx.tools.call("ambient_display", {})
    await asyncio.sleep(0.05)
    assert opened == [pages.url("ambient")]
    assert pages.state("ambient").get("weather") == "22 C"
    for name in list(sm.skills):
        await sm.remove(name)


async def _ambient_data() -> dict:
    return {"weather": "22 C"}


# ---- boot roll call -----------------------------------------------------------------------------------------
async def test_boot_roll_call_once_with_true_state(screen, host, monkeypatch):  # noqa: ANN001
    monkeypatch.setattr(kit_screen, "_booted", False)
    screen.ctx.extras["missions"] = lambda: [{"name": "Exam", "at": time.time() + 7200}]
    host.a.connected = False
    line = await screen.roll_call()
    assert "Voice is off." in line and "2 reminders today." in line and "Exam in 2 hours" in line
    host.a.connected = True
    assert await screen.boot_announce(wait=0)
    assert any("All systems online" in n and "Voice ready." in n for n in host.a.notes)
    assert any(m["type"] == "toast" and "All systems online" in m["text"] for m in host.a.ui.sent)
    host.a.notes.clear()
    assert not await screen.boot_announce(wait=0)     # a reconnect or a restarted kit: not again
    assert host.a.notes == []


async def test_boot_skill_uses_roses_roll_call(screen, host, monkeypatch):  # noqa: ANN001
    monkeypatch.setattr(kit_screen, "_booted", False)
    sm = await _load(screen, host, "boot")
    boot = sm.skills["boot"]
    out = await screen.ctx.tools.call("boot_sequence", {})
    assert "Voice ready." in out and "2 reminders today." in out
    assert await boot.announce(wait=0)
    for name in list(sm.skills):
        await sm.remove(name)

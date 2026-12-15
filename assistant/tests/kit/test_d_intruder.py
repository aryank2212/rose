"""Intruder alert: the journal matcher, the Windows parser and the alert path."""

from __future__ import annotations

from datetime import datetime

import pytest

from conftest import FakeDesktop
from rosekit.core.context import Context
from rosekit.core.settings import OwnerPass, Settings
from rosekit.skills import intruder as mod
from rosekit.skills.intruder import (
    Intruder, alert_text, access_denied, logonui_running, match_failed_unlock, notable_windows_failures,
    parse_locked_hint, parse_wevtutil_text,
)

SAMPLES_HIT = {
    "pam_unix(hyprlock:auth): authentication failure; logname= uid=1000 euid=1000 tty= ruser= rhost=  user=me":
        "hyprlock",
    "pam_unix(gdm-password:auth): authentication failure; logname= uid=0 euid=0 tty=/dev/tty1 ruser= rhost=  user=me":
        "gdm-password",
    "pam_unix(sddm:auth): authentication failure; logname= uid=0 euid=0 tty=:0 ruser= rhost=  user=me": "sddm",
    "pam_unix(swaylock:auth): authentication failure; logname=me uid=1000 euid=1000 tty= ruser= rhost=  user=me":
        "swaylock",
    "pam_unix(i3lock:auth): authentication failure; logname=me uid=1000 euid=1000 tty= ruser= rhost=  user=me":
        "i3lock",
    "pam_unix(kde:auth): authentication failure; logname= uid=1000 euid=1000 tty= ruser= rhost=  user=me": "kde",
    "pam_unix(login:auth): authentication failure; logname=LOGIN uid=0 euid=0 tty=tty2 ruser= rhost=  user=me":
        "login",
    "FAILED LOGIN (1) on '/dev/tty2' FOR 'me', Authentication failure": "login",
    "kscreenlocker_greet: authentication failure": "kscreenlocker_greet",
}

SAMPLES_MISS = [
    "pam_unix(sudo:auth): authentication failure; logname=me uid=1000 euid=0 tty=/dev/pts/1 ruser=me rhost=  user=me",
    "pam_unix(polkit-1:auth): authentication failure; logname=me uid=1000 euid=0 tty= ruser=me rhost=  user=me",
    "pam_unix(sshd:auth): authentication failure; logname= uid=0 euid=0 tty=ssh ruser= rhost=10.0.0.5  user=me",
    "pam_unix(hyprlock:auth): session opened for user me",
    "Started Session 4 of User me.",
    "",
    "hyprlock: unlocked successfully",
]


@pytest.mark.parametrize("line,service", list(SAMPLES_HIT.items()))
def test_matcher_hits(line, service):
    assert match_failed_unlock(line) == service


@pytest.mark.parametrize("line", SAMPLES_MISS)
def test_matcher_misses(line):
    assert match_failed_unlock(line) is None


WEVTUTIL = """Event[0]:
  Log Name: Security
  Source: Microsoft-Windows-Security-Auditing
  Date: 2026-12-13T19:42:10.1230000Z
  Event ID: 4625
  Task: Logon
  Keyword: Audit Failure
  Description:
An account failed to log on.

Logon Type:\t\t\t7

Event[1]:
  Log Name: Security
  Date: 2026-12-13T18:00:00.0000000Z
  Event ID: 4625
  Description:
Logon Type:\t\t\t3
"""


def test_wevtutil_parse_and_filter():
    events = parse_wevtutil_text(WEVTUTIL)
    assert [e["logon_type"] for e in events] == [7, 3]
    fresh = notable_windows_failures(events, set())
    assert len(fresh) == 1 and fresh[0]["date"].startswith("2026-12-13T19:42")
    seen = {f"{fresh[0]['date']}|{fresh[0]['record']}"}
    assert notable_windows_failures(events, seen) == []


def test_small_helpers():
    assert access_denied("Failed to read events. Access is denied.")
    assert not access_denied("ok")
    assert parse_locked_hint("yes") is True and parse_locked_hint("LockedHint=no") is False
    assert parse_locked_hint("") is None
    assert logonui_running("LogonUI.exe   1234 Console  1  50,000 K")
    assert not logonui_running("INFO: No tasks are running which match the specified criteria.")
    assert alert_text(datetime(2026, 12, 13, 19, 42)) == "Someone typed a wrong password on your laptop at 7:42 PM."
    assert "3 wrong tries" in alert_text(datetime(2026, 12, 13, 0, 5), extra_tries=2)
    assert "12:05 AM" in alert_text(datetime(2026, 12, 13, 0, 5))


class FakePhone:
    def __init__(self):
        self.client = object()
        self.owner_chat = 42
        self.sent = []

    async def send(self, text, buttons=None):
        self.sent.append(text)


class FakeSM:
    def __init__(self, phone):
        self.skills = {"phone": phone}


@pytest.fixture
def ctx():
    c = Context(settings=Settings.load())
    c.desktop = FakeDesktop()
    return c


async def test_alert_goes_to_owner_phone_when_locked(ctx):
    phone = FakePhone()
    ctx.extras["skill_manager"] = FakeSM(phone)
    skill = Intruder(ctx)

    async def locked():
        return True

    skill.is_locked = locked
    entry = await skill.on_failure("hyprlock", when=datetime(2026, 12, 13, 19, 42))
    assert entry["alerted"] and entry["photo"] == ""
    assert phone.sent == ["Someone typed a wrong password on your laptop at 7:42 PM."]
    # inside the cooldown: counted, not sent again
    await skill.on_failure("hyprlock", when=datetime(2026, 12, 13, 19, 43))
    assert len(phone.sent) == 1 and skill.pending_tries == 1
    assert "2 wrong passwords logged" in await skill.intruder_log()


async def test_unlocked_screen_is_not_an_intruder(ctx):
    phone = FakePhone()
    ctx.extras["skill_manager"] = FakeSM(phone)
    skill = Intruder(ctx)

    async def unlocked():
        return False

    skill.is_locked = unlocked
    entry = await skill.on_failure("login")
    assert not entry["notable"] and phone.sent == []
    assert "screen was unlocked" in await skill.intruder_log()


async def test_unknown_lock_state_counts(ctx):
    skill = Intruder(ctx)
    notices = []
    ctx.bus.on("notice", lambda e: notices.append(e.data["text"]))

    async def unknown():
        return None

    skill.is_locked = unknown
    entry = await skill.on_failure("sddm")
    assert entry["alerted"]
    assert notices and notices[0].startswith("Someone typed a wrong password")  # no Telegram: laptop notice


async def test_photo_only_with_both_owner_switches(ctx, monkeypatch, tmp_path):
    shots = []

    def fake_grab(path):
        shots.append(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"jpg")
        return path

    monkeypatch.setattr(mod, "grab_frame", fake_grab)
    skill = Intruder(ctx)

    async def locked():
        return True

    skill.is_locked = locked
    owner = OwnerPass("settings-window")
    ctx.settings.set("owner_only", "webcam", True, owner=owner)
    await skill.on_failure("hyprlock")
    assert shots == []  # intruder_photo still off
    ctx.settings.set("owner_only", "intruder_photo", True, owner=owner)
    skill.last_alert = 0.0
    entry = await skill.on_failure("hyprlock")
    assert len(shots) == 1 and entry["photo"].endswith(".jpg")
    assert shots[0].parent.name == "intruder"


async def test_photo_without_opencv_says_so(ctx, monkeypatch):
    def no_cv(path):
        raise ImportError("cv2")

    monkeypatch.setattr(mod, "grab_frame", no_cv)
    owner = OwnerPass("settings-window")
    ctx.settings.set("owner_only", "webcam", True, owner=owner)
    ctx.settings.set("owner_only", "intruder_photo", True, owner=owner)
    skill = Intruder(ctx)

    async def locked():
        return True

    skill.is_locked = locked
    entry = await skill.on_failure("hyprlock")
    assert entry["alerted"] and entry["photo"] == ""
    assert "opencv" in skill.note


async def test_status_and_empty_log(ctx):
    skill = Intruder(ctx)
    assert "No wrong passwords" in await skill.intruder_log()
    skill.status = "watching"
    assert "watching" in await skill.intruder_status()
    ctx.settings.set("intruder", "on", False)
    assert "off" in await skill.intruder_status()


async def test_journal_follow_restarts_and_stops(ctx, monkeypatch):
    """The follow subprocess is started with create_subprocess_exec, fed lines, restarted when it dies."""
    import asyncio

    starts = []

    class FakeStream:
        def __init__(self, lines):
            self.lines = list(lines)

        def __aiter__(self):
            return self

        async def __anext__(self):
            await asyncio.sleep(0)
            if not self.lines:
                raise StopAsyncIteration
            return self.lines.pop(0)

    class FakeProc:
        returncode = 0

        def __init__(self):
            self.stdout = FakeStream([b"pam_unix(hyprlock:auth): authentication failure; user=me\n"])

        def kill(self):
            pass

        async def wait(self):
            return 0

    async def fake_exec(*cmd, **kw):
        starts.append(cmd)
        return FakeProc()

    monkeypatch.setattr(mod.asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(mod.shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(mod, "START_DELAY", 0)
    real_sleep = asyncio.sleep
    monkeypatch.setattr(mod.asyncio, "sleep", lambda s: real_sleep(0))
    ctx.platform = "linux"
    skill = Intruder(ctx)
    hits = []

    async def record(service, when=None):
        hits.append(service)

    skill.on_failure = record
    await skill.start()
    for _ in range(50):
        await real_sleep(0)
        if len(starts) >= 2:
            break
    await skill.stop()
    assert starts[0][:2] == ("journalctl", "-f") and "cat" in starts[0]
    assert len(starts) >= 2  # restarted after the first reader ended
    assert hits and hits[0] == "hyprlock"
    assert skill.task is None

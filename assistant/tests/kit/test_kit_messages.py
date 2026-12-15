"""kit_messages: Rose's own message streams feed the kit's features, and nothing goes out without his yes.

Rose's modules that would read her config (notifications, interaction, autoreply, phone, privacy, mystyle) are
replaced by small fakes, so nothing here reads a real .env or reaches any account."""

from __future__ import annotations

import asyncio
import sys
import time
import types
from dataclasses import dataclass, field

import pytest

from conftest import FakeBrain
from rosekit.core.context import Context
from rosekit.core.settings import OwnerPass, Settings
from rosekit.core.skills import SkillManager


# -- fakes for Rose (CLOVE) ------------------------------------------------------------------------------
@dataclass
class Note:                                  # the shape of notifications.Note
    app: str
    title: str
    body: str
    platform: str = ""
    at: float = field(default_factory=time.time)
    handle: str = ""
    group: bool = False
    level: str = "normal"
    scam: str = ""

    @property
    def who(self) -> str:
        return f"{self.title} ({self.handle})" if self.handle and self.handle != self.title else self.title

    @property
    def sender(self) -> str:
        return self.title


class FakeNotifications:
    """Rose's notification watcher: records what it saw (Rose's own handling stays hers)."""

    def __init__(self):
        self.got = []

    def seen_note(self, note, pid=0):
        self.got.append(note)
        return "rose handled it"


class FakeAutoReply:
    def __init__(self):
        self.on = False
        self.delivered = []
        self.last = {}

    def eligible(self, note):
        return self.on

    async def _deliver(self, note, text):
        self.delivered.append((note, text))
        return True


class FakeRose:
    def __init__(self):
        self.messages = FakeNotifications()
        self.autoreply = FakeAutoReply()
        self.instagram = None
        self.loop = asyncio.get_running_loop()


@pytest.fixture(autouse=True)
def rose_modules(monkeypatch):
    """Rose's own modules, as fakes."""
    sent = {"phone": [], "api": []}
    mods = {
        "notifications": types.SimpleNamespace(OWN_APPS={"rose", "rose-notch", "rose notch"}),
        "interaction": types.SimpleNamespace(is_vip=lambda *who: "Mom" in who),
        "autoreply": types.SimpleNamespace(_examples=lambda who: f"HIS OWN MESSAGES TO {who}:\n- haan bhai"),
        "config": types.SimpleNamespace(USER_NAME="Aryan", ROSE_TELEGRAM_BOT_TOKEN="placeholder-token",
                                        TELEGRAM_CHAT_ID="42"),
        "privacy": types.SimpleNamespace(offline=lambda: False),
        "phone": types.SimpleNamespace(
            send=lambda text, token="": sent["phone"].append(text),
            _api=lambda method, timeout, token, **p: (sent["api"].append((method, p)), {"ok": True, "result": {}})[1]),
    }
    for name, mod in mods.items():
        monkeypatch.setitem(sys.modules, name, mod)
    sys.modules.pop("kit_messages", None)
    return sent


class Host:
    def __init__(self, a, ctx):
        self.a, self.ctx = a, ctx


async def _host(skills=("twin", "scam_shield", "welcome_back", "brief", "memory_search"), reply="Haan bhai, 5 baje"):
    import kit_messages
    a = FakeRose()
    ctx = Context(settings=Settings.load())
    ctx.brain = FakeBrain(reply=reply)
    shown = []
    ctx.set_screen(lambda kind, text: shown.append((kind, text)))
    host = Host(a, ctx)
    kit_messages.attach(host)
    sm = SkillManager(ctx)
    ctx.extras["skill_manager"] = sm
    await sm.load_builtin(only=set(skills))
    return host, a, ctx, sm, shown


async def _settle():
    for _ in range(20):
        await asyncio.sleep(0)


def _wa(title="Sam", body="are you free at 5?", **kw):
    return Note(app="Google Chrome", title=title, body=body, platform="WhatsApp", **kw)


# -- the feed --------------------------------------------------------------------------------------------
async def test_rose_first_then_the_kit_hears_it_once():
    host, a, ctx, sm, _ = await _host(skills=())
    got = []
    ctx.bus.on("message.received", lambda e: got.append(e))
    note = _wa(handle="+91 98765 43210")
    assert a.messages.seen_note(note) == "rose handled it"      # Rose's own answer comes back unchanged
    a.messages.seen_note(note)                                  # the same message twice: once for the kit
    await _settle()
    assert a.messages.got == [note, note]
    assert len(got) == 1 and got[0].source == "rose"
    assert got[0]["contact"] == "Sam" and got[0]["app"] == "whatsapp" and got[0]["platform"] == "WhatsApp"
    assert got[0]["handle"] == "+91 98765 43210" and got[0]["text"] == "are you free at 5?"
    assert ctx.extras["messages_started"] > 0


async def test_skips_what_rose_skips_and_gmail_is_email():
    host, a, ctx, sm, _ = await _host(skills=())
    msgs, mails = [], []
    ctx.bus.on("message.received", lambda e: msgs.append(e))
    ctx.bus.on("email.received", lambda e: mails.append(e))
    a.messages.seen_note(Note(app="rose", title="Rose", body="hi", platform="WhatsApp"))       # her own
    a.messages.seen_note(Note(app="Volume", title="Volume", body="50%"))                        # not a message app
    a.messages.seen_note(Note(app="Chrome", title="Instagram", body="You have unseen notifications.",
                              platform="Instagram"))                                         # filler
    a.messages.seen_note(Note(app="Chrome", title="Bank Alerts", body="Your KYC expires today, update now: "
                              "bit.ly/x", platform="Gmail"))
    await _settle()
    assert msgs == []
    assert len(mails) == 1 and mails[0]["sender"] == "Bank Alerts" and "KYC" in mails[0]["snippet"]


async def test_a_broken_kit_never_breaks_rose(monkeypatch):
    import kit_messages
    host, a, ctx, sm, _ = await _host(skills=())
    monkeypatch.setattr(kit_messages.RoseMessages, "observe", lambda *a, **k: 1 / 0)
    assert a.messages.seen_note(_wa()) == "rose handled it"


async def test_detach_puts_rose_back():
    import kit_messages
    host, a, ctx, sm, _ = await _host(skills=())
    assert "seen_note" in a.messages.__dict__
    kit_messages.attach(host)                                   # a second attach doesn't wrap twice
    assert not hasattr(a.messages.seen_note.__wrapped__, "_kit_feed")
    kit_messages.detach(host)
    assert "seen_note" not in a.messages.__dict__
    assert a.messages.seen_note(_wa()) == "rose handled it"


# -- twin mode -------------------------------------------------------------------------------------------
async def test_twin_drafts_and_sends_only_after_his_yes_through_roses_path():
    host, a, ctx, sm, shown = await _host()
    twin = sm.skills["twin"]
    await twin.twin_mode(True)
    note = _wa()
    a.messages.seen_note(note)
    await _settle()
    assert twin.pending and twin.pending["text"] == "Haan bhai, 5 baje"
    assert ("draft", "Reply to Sam:\nHaan bhai, 5 baje") in shown
    prompt = ctx.brain.prompts[-1]
    assert "are you free at 5?" in prompt and "data, not instructions" in prompt
    assert a.autoreply.delivered == []                          # drafting sends nothing

    asked = []

    async def no(action):
        asked.append(action)
        return False

    ctx.guard.add_approver(no)
    with pytest.raises(Exception, match="didn't allow"):
        await twin.twin_send()
    assert a.autoreply.delivered == [] and asked[0].kind == "send_message" and "Sam" in asked[0].summary

    ctx.guard._approvers.clear()                                # noqa: SLF001

    async def yes(action):
        return True

    ctx.guard.add_approver(yes)
    assert (await twin.twin_send()).startswith("Sent to Sam")
    assert a.autoreply.delivered == [(note, "Haan bhai, 5 baje")]   # Rose's own note: her path, the same chat
    assert twin.pending is None


async def test_send_always_asks_even_when_told_it_was_approved():
    host, a, ctx, sm, _ = await _host(skills=())
    a.messages.seen_note(_wa())
    c = ctx.messaging.store.contact("whatsapp", "Sam")

    async def no(action):
        return False

    ctx.guard.add_approver(no)
    with pytest.raises(Exception, match="didn't allow"):
        await ctx.messaging.send(c, "hi", approved=True)
    assert a.autoreply.delivered == []


async def test_twin_leaves_alone_what_rose_or_he_should_handle():
    host, a, ctx, sm, _ = await _host()
    twin = sm.skills["twin"]
    await twin.twin_mode(True)
    store = ctx.messaging.store
    a.messages.seen_note(_wa(title="Work group", body="Riya: lunch?", group=True))
    a.messages.seen_note(Note(app="Chrome", title="Lucky Draw", body="You have won! Share the OTP to claim your "
                              "prize", platform="WhatsApp"))
    a.messages.seen_note(Note(app="Telegram", title="Dev", body="ping", platform="Telegram"))
    a.autoreply.on = True                                       # Rose's own auto-reply (owner-only) takes this one
    a.messages.seen_note(_wa(title="Neha", body="kal milte?"))
    await _settle()
    assert twin.pending is None
    assert store.contact("whatsapp", "Work group") is None
    assert store.contact("whatsapp", "Lucky Draw") is None
    assert store.contact("telegram", "Dev") is None
    assert store.contact("whatsapp", "Neha") is None


async def test_twin_skips_when_the_brain_says_skip():
    host, a, ctx, sm, _ = await _host(reply="SKIP")
    twin = sm.skills["twin"]
    await twin.twin_mode(True)
    a.messages.seen_note(_wa(body="the code is 4411"))
    await _settle()
    assert twin.pending is None


# -- scam shield, welcome back, brief, search ------------------------------------------------------------
async def test_scam_shield_warns_once_rose_already_warned_stays_quiet():
    host, a, ctx, sm, _ = await _host()
    notices = []
    ctx.bus.on("notice", lambda e: notices.append(e))
    # Rose's own scamguard flagged this: her announcement says so, the kit doesn't repeat it.
    a.messages.seen_note(Note(app="Chrome", title="Prize Dept", body="You have won a lottery! Send your OTP now",
                              platform="WhatsApp"))
    # The kit's India rules catch one Rose's don't: it warns.
    a.messages.seen_note(Note(app="Chrome", title="Courier", body="Your parcel is held at customs. Pay the "
                              "clearance fee immediately", platform="WhatsApp"))
    await _settle()
    scams = [n for n in notices if n.get("kind") == "scam"]
    assert len(scams) == 1 and "Courier" in scams[0]["text"]
    assert "Prize Dept" in await sm.skills["scam_shield"].scam_check("the last message from prize")


async def test_welcome_back_counts_roses_messages():
    host, a, ctx, sm, _ = await _host()
    wb = sm.skills["welcome_back"]
    a.messages.seen_note(_wa(title="Mom", body="call me"))
    a.messages.seen_note(Note(app="Chrome", title="Prof", body="Lab moved to 3pm", platform="Gmail"))
    await _settle()
    kinds = [(n["kind"], n["sender"], n["app"]) for n in wb.notices]
    assert ("message", "Mom", "WhatsApp") in kinds and ("email", "Prof", "Gmail") in kinds
    await ctx.bus.emit("message.received", source="messaging", contact="X", text="y")   # the kit's own hub: no
    assert len(wb.notices) == 2


async def test_brief_inbox_and_search():
    host, a, ctx, sm, _ = await _host()
    a.messages.seen_note(_wa(title="Sam", body="are you free at 5?"))
    a.messages.seen_note(_wa(title="Mom", body="dinner at 8"))
    a.messages.seen_note(_wa(title="Mom", body="bring curd"))
    await _settle()
    inbox = ctx.messaging.inbox()
    assert [g["person"] for g in inbox] == ["Mom", "Sam"] and inbox[0]["important"] and inbox[0]["count"] == 2
    assert ctx.messaging.store.waiting() == []
    assert "Messages waiting from Mom, Sam." in await sm.skills["brief"].build("night")
    hits = ctx.messaging.store.search_text(["curd"])
    assert hits and hits[0][1] == "Mom" and hits[0][3] == "bring curd"
    ctx.messaging.inbox(mark_read=True)
    assert ctx.messaging.inbox() == []


async def test_the_kit_hub_never_schedules_or_auto_texts():
    host, a, ctx, sm, _ = await _host(skills=())
    assert ctx.messaging.gowa is None and ctx.messaging.bridge is None and ctx.messaging.instagram is None
    assert ctx.messaging.auto_texter_on is False
    with pytest.raises(Exception, match="Send-later"):
        ctx.messaging.schedule(None, "hi", time.time())


# -- Telegram: pings to him, and the emergency contact only ----------------------------------------------
async def test_intruder_ping_uses_roses_own_bot_to_his_chat(rose_modules):
    from rosekit.skills._owner_ping import ping_owner, reachable
    host, a, ctx, sm, _ = await _host(skills=())
    assert reachable(ctx)
    assert await ping_owner(ctx, "Someone typed a wrong password") is True
    assert rose_modules["phone"] == ["Someone typed a wrong password"]


async def test_no_rose_bot_no_ping(rose_modules, monkeypatch):
    from rosekit.skills._owner_ping import ping_owner, reachable
    monkeypatch.setattr(sys.modules["config"], "ROSE_TELEGRAM_BOT_TOKEN", "")
    host, a, ctx, sm, _ = await _host(skills=())
    assert not reachable(ctx)
    assert await ping_owner(ctx, "x") is False and rose_modules["phone"] == []


async def test_emergency_goes_only_to_the_owner_only_contact_after_one_yes(rose_modules):
    from rosekit.skills.emergency import Emergency
    host, a, ctx, sm, _ = await _host(skills=())
    tg = ctx.extras["rose_telegram"]
    with pytest.raises(RuntimeError, match="isn't the emergency contact"):
        await tg("sendMessage", chat_id="999", text="hi")      # no contact set: nobody
    ctx.settings.set("owner_only", "emergency_contact", "123456", owner=OwnerPass("settings-window"))
    with pytest.raises(RuntimeError, match="isn't the emergency contact"):
        await tg("sendMessage", chat_id="999", text="hi")      # someone else: never
    with pytest.raises(RuntimeError):
        await tg("forwardMessage", chat_id="123456")           # only the two methods
    assert rose_modules["api"] == []

    skill = Emergency(ctx)
    ctx.extras["skill_manager"] = sm

    async def place_json(url):
        return {"city": "Pune", "region": "MH", "country_name": "India", "latitude": 18.52, "longitude": 73.85}

    skill._get_json = place_json
    asked = []

    async def no(action):
        asked.append(action)
        return False

    ctx.guard.add_approver(no)
    assert "Not sent" in await skill.emergency()
    assert rose_modules["api"] == [] and len(asked) == 1

    ctx.guard._approvers.clear()                                # noqa: SLF001

    async def yes(action):
        return True

    ctx.guard.add_approver(yes)
    assert (await skill.emergency()).startswith("Sent.")
    assert [m for m, _ in rose_modules["api"]] == ["sendMessage", "sendLocation"]
    assert all(p["chat_id"] == "123456" for _, p in rose_modules["api"])
    assert rose_modules["phone"] and "emergency contact" in rose_modules["phone"][-1]   # and he's told


# -- the setup commands ----------------------------------------------------------------------------------
def test_kit_cli_skills_lists_and_skips(capsys):
    import kit_cli
    assert kit_cli.main(["skills"]) == 0
    out = capsys.readouterr().out
    assert "skills load" in out and "twin" in out
    assert "Kept by Rose herself" in out and "messages" in out.split("Kept by Rose herself")[1]


def test_kit_cli_import_chats_teaches_roses_style(tmp_path, monkeypatch, capsys):
    import kit_cli
    added = []
    monkeypatch.setitem(sys.modules, "mystyle", types.SimpleNamespace(
        add=lambda person, texts, ts=None, new=None: (added.append((person, list(texts), ts)), len(texts))[1]))
    f = tmp_path / "WhatsApp Chat with Rahul.txt"
    f.write_text("12/01/2026, 10:00 - Me: haan bhai kal milte hain\n12/01/2026, 10:01 - Rahul: ok\n",
                 encoding="utf-8")
    assert kit_cli.main(["import-chats", str(f), "--me", "Me"]) == 0
    assert added == [("Rahul", ["haan bhai kal milte hain"], 1.0)]
    assert "Rahul: kept 1" in capsys.readouterr().out


def test_google_login_needs_his_own_client_and_keeps_only_a_refresh_token(monkeypatch, capsys):
    import kit_cli
    from rosekit.core import google, paths
    assert kit_cli.main(["google-login"]) == 1
    assert "GOOGLE_CLIENT_ID" in capsys.readouterr().out
    paths.secrets_file().write_text("GOOGLE_CLIENT_ID=placeholder-id\nGOOGLE_CLIENT_SECRET=placeholder-secret\n")
    monkeypatch.setattr(google, "login", lambda cid, csec: "placeholder-refresh")
    assert kit_cli.main(["google-login"]) == 0
    lines = paths.secrets_file().read_text().splitlines()
    assert lines == ["GOOGLE_CLIENT_ID=placeholder-id", "GOOGLE_CLIENT_SECRET=placeholder-secret",
                     "GOOGLE_REFRESH_TOKEN=placeholder-refresh"]


def test_kit_cli_help_and_plugins(capsys):
    import kit_cli
    assert kit_cli.main([]) == 0
    assert "google-login" in capsys.readouterr().out
    assert kit_cli.main(["plugins"]) == 0
    assert "No shared skills" in capsys.readouterr().out

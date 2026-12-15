"""Regression tests for fixer Q: bridge deadlock, contact ties, auto-texter
identity, the local messaging server's checks, and one-shot CLI commands."""

import asyncio
import hashlib
import hmac
import json
import types

import pytest
from aiohttp.test_utils import TestClient, TestServer

from conftest import FakeBrain
from rosekit.core.context import Context
from rosekit.core.settings import OwnerPass, Settings
from rosekit.messaging import server
from rosekit.messaging.bridge import Bridge
from rosekit.messaging.contacts import Match, pick
from rosekit.messaging.hub import MessagingHub
from rosekit.messaging.store import Contact, Store


# -- 1. bridge: an incoming handler can send through the bridge -------------------
class FakeWS:
    def __init__(self, code: str) -> None:
        self.code = code
        self.q: asyncio.Queue = asyncio.Queue()
        self.sent: list[dict] = []
        self.closed = False

    async def receive_json(self):
        return {"code": self.code}

    async def send_json(self, data):
        self.sent.append(data)
        if data.get("op") == "wa_send":
            # The extension answers on the same socket the handler is reading.
            await self.q.put(types.SimpleNamespace(data=json.dumps({"rid": data["rid"], "ok": True, "id": "X"})))
            await self.q.put(None)

    async def close(self):
        self.closed = True

    def __aiter__(self):
        return self

    async def __anext__(self):
        msg = await self.q.get()
        if msg is None:
            raise StopAsyncIteration
        return msg


async def test_bridge_incoming_handler_can_send_a_reply_without_stalling():
    bridge = Bridge("code")
    replies = []

    async def on_incoming(app, data):
        replies.append(await bridge.request("wa_send", timeout=2, chat="x", text="hi"))

    bridge.on_incoming = on_incoming
    ws = FakeWS("code")
    await ws.q.put(types.SimpleNamespace(data=json.dumps({"op": "incoming", "text": "hey"})))
    await asyncio.wait_for(bridge.handle(ws), 3)
    for _ in range(50):
        if replies:
            break
        await asyncio.sleep(0.01)
    assert replies and replies[0]["ok"] is True


async def test_bridge_handler_errors_are_logged_not_fatal(caplog):
    bridge = Bridge("code")

    async def boom(app, data):
        raise RuntimeError("bad")

    bridge.on_incoming = boom
    ws = FakeWS("code")
    await ws.q.put(types.SimpleNamespace(data=json.dumps({"op": "incoming", "text": "1"})))
    await ws.q.put(None)
    await bridge.handle(ws)
    await asyncio.sleep(0.05)
    assert not bridge._tasks
    assert any("failed" in r.message for r in caplog.records)


# -- 2. contacts: same display name, different handles, is a real tie ----------------
def test_same_name_different_handles_is_ambiguous():
    a = Contact("whatsapp", "911111111111@s.whatsapp.net", "Riya")
    b = Contact("whatsapp", "912222222222@s.whatsapp.net", "Riya")
    one, choices = pick([Match(a, 1.0), Match(b, 1.0)])
    assert one is None and {c.handle for c in choices} == {a.handle, b.handle}
    one, choices = pick([Match(a, 1.0)])
    assert one is a and choices == []


def test_hub_resolve_asks_when_a_stranger_shares_a_name():
    ctx = Context(settings=Settings.load())
    hub = MessagingHub(ctx, Store())
    hub.remember("whatsapp", "911111111111@s.whatsapp.net", name="Riya")
    hub.remember("whatsapp", "919999999999@s.whatsapp.net", name="Riya")  # a stranger's push name
    res = hub.resolve("Riya", "whatsapp")
    assert res.contact is None and len(res.choices) == 2


# -- 3. auto-texter: push names never grant auto-replies -----------------------------
def gowa_log_hub(allowlist):
    import httpx

    from rosekit.messaging.whatsapp import GowaClient

    log = []

    def handler(request):
        log.append(request.url.path)
        if request.url.path == "/user/check":
            return httpx.Response(200, json={"results": {"is_on_whatsapp": True}})
        if request.url.path == "/send/message":
            return httpx.Response(200, json={"results": {"message_id": "ABC"}})
        if request.url.path.startswith("/chat/"):
            return httpx.Response(200, json={"results": {"data": [{"id": "ABC", "is_from_me": True}]}})
        return httpx.Response(404)

    ctx = Context(settings=Settings.load())
    ctx.brain = FakeBrain(reply="ok")
    owner = OwnerPass("settings-window")
    ctx.settings.set("owner_only", "auto_texter", True, owner=owner)
    ctx.settings.set("owner_only", "auto_texter_contacts", allowlist, owner=owner)
    hub = MessagingHub(ctx, Store(), GowaClient("http://gowa", transport=httpx.MockTransport(handler)))
    return hub, log


async def test_push_name_never_grants_auto_reply():
    hub, log = gowa_log_hub(["Mom"])
    await hub.incoming("whatsapp", "912222222222@s.whatsapp.net", "khana khaya?", name="Mom")
    assert "/send/message" not in log
    assert not hub.auto_texter_allows(Contact("whatsapp", "Mom", "Mom"))  # a WhatsApp Web chat title


async def test_auto_reply_by_number_or_owner_given_name():
    hub, log = gowa_log_hub(["+91 98765 43210", "Mummy"])
    await hub.incoming("whatsapp", "919876543210@s.whatsapp.net", "hi", name="Anything")
    assert "/send/message" in log
    stranger = hub.remember("whatsapp", "913333333333@s.whatsapp.net", name="Mummy")
    assert not hub.auto_texter_allows(stranger)
    mum = hub.name_contact(hub.remember("whatsapp", "914444444444@s.whatsapp.net", name="M"), "Mummy")
    assert hub.auto_texter_allows(mum)


# -- 4. the local server: GOWA secret, Host and Origin checks --------------------------
class FakeHub:
    def __init__(self):
        self.got = []
        self.bridge = None
        self.ctx = types.SimpleNamespace(extras={"ambient_page": "<p>hi</p>"})

    async def incoming(self, app, handle, text, **kw):
        self.got.append((app, handle, text))


GOWA_BODY = json.dumps({"from": "919876543210@s.whatsapp.net", "pushname": "A",
                        "message": {"text": "hello", "id": "M1"}}).encode()


def sig(secret, body):
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


async def client_for(hub, **kw):
    c = TestClient(TestServer(server.make_app(hub, **kw), host="127.0.0.1"))
    await c.start_server()
    return c


async def test_gowa_refused_without_a_secret():
    hub = FakeHub()
    c = await client_for(hub)
    try:
        r = await c.post("/gowa", data=GOWA_BODY, headers={"X-Hub-Signature-256": sig("", GOWA_BODY)})
        assert r.status == 403 and not hub.got
    finally:
        await c.close()


async def test_gowa_needs_a_valid_signature():
    hub = FakeHub()
    c = await client_for(hub, gowa_secret="s3cret")
    try:
        r = await c.post("/gowa", data=GOWA_BODY, headers={"X-Hub-Signature-256": sig("wrong", GOWA_BODY)})
        assert r.status == 401
        r = await c.post("/gowa", data=GOWA_BODY, headers={"X-Hub-Signature-256": sig("s3cret", GOWA_BODY)})
        assert r.status == 200 and hub.got and hub.got[0][2] == "hello"
    finally:
        await c.close()


async def test_wrong_host_and_cross_origin_are_refused():
    c = await client_for(FakeHub())
    try:
        assert (await c.get("/ambient")).status == 200
        assert (await c.get("/ambient", headers={"Host": "evil.example:8766"})).status == 403
        assert (await c.get("/ambient", headers={"Origin": "http://evil.example"})).status == 403
        assert (await c.get("/ambient.json", headers={"Origin": "chrome-extension://abc"})).status == 403
        # Instagram arrives through the tunnel under its public name; its signature guards it.
        assert (await c.post("/instagram", data=b"{}", headers={"Host": "rose.example.com"})).status == 401
    finally:
        await c.close()


async def test_extension_websocket_still_connects():
    hub = FakeHub()
    hub.bridge = Bridge("code")
    c = await client_for(hub)
    try:
        ws = await c.ws_connect("/bridge", headers={"Origin": "chrome-extension://abcdef"})
        await ws.send_json({"code": "code"})
        assert (await ws.receive_json())["ok"] is True
        await ws.close()
        with pytest.raises(Exception):
            await c.ws_connect("/bridge", headers={"Origin": "https://evil.example"})
    finally:
        await c.close()


# -- 5. one-shot commands never start the send-later scheduler -------------------------
def test_import_chats_does_not_start_the_scheduler(tmp_path, monkeypatch):
    from rosekit import __main__ as cli

    started = []
    monkeypatch.setattr(MessagingHub, "start", lambda self: started.append(self))
    f = tmp_path / "WhatsApp Chat with Rahul.txt"
    f.write_text("12/01/2026, 10:00 - Me: haan bhai kal milte hain\n12/01/2026, 10:01 - Rahul: ok\n",
                 encoding="utf-8")
    assert cli.main(["import-chats", str(f), "--me", "Me"]) == 0
    assert not started


def test_check_does_not_start_the_scheduler(monkeypatch):
    from rosekit import __main__ as cli
    from rosekit import app as app_mod
    from rosekit.skills import selfcheck

    tasks = []

    class FakeRose:
        def __init__(self, settings):
            self.ctx = Context(settings=settings)
            self.skills = types.SimpleNamespace(load_builtin=self._noop)

        async def _noop(self):
            return None

        def _desktop(self):
            return None

        async def _messaging(self):
            hub = MessagingHub(self.ctx, Store())
            hub.start()
            tasks.append(hub._sched_task)

        async def stop(self):
            return None

    async def no_checks(ctx):
        return []

    monkeypatch.setattr(app_mod, "Rose", FakeRose)
    monkeypatch.setattr(selfcheck, "run_checks", no_checks)
    built = []
    real_init = MessagingHub.__init__
    monkeypatch.setattr(MessagingHub, "__init__", lambda self, *a, **k: (built.append(self), real_init(self, *a, **k)))
    assert cli.main(["check"]) == 0
    # Rose 1.1: the kit runs inside Rose, whose own WhatsApp and Instagram stay in charge, so `check` never even
    # builds the kit's messaging hub (the first Rose built it, with the scheduler held back).
    assert tasks == [] and built == []
    assert MessagingHub.start is not None and MessagingHub.start.__name__ == "start"  # untouched

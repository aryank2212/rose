"""Regression tests for the core bugs the 0.3 review found."""

from __future__ import annotations

import asyncio

import pytest

from rosekit.core.guard import Action, Risk, classify
from rosekit.core.settings import SCHEMA


def test_pages_ports_dont_clash_with_the_messaging_bridge():
    bridge = SCHEMA["messaging"]["bridge_port"][1]
    assert SCHEMA["pages"]["port"][1] != bridge
    assert SCHEMA["pages"]["phone_port"][1] != bridge


def test_number_settings_accept_whole_numbers():
    for section, key in [("suit_sounds", "volume"), ("power", "rate_per_kwh")]:
        if section in SCHEMA and key in SCHEMA[section]:
            kind = SCHEMA[section][key][0]
            assert isinstance(3, kind), (section, key)


def test_dangerous_command_is_never_allowed_even_with_code():
    act = Action("shell", "run numbers", {"code": "x = 1", "command": "rm -rf / "})
    assert classify(act) is Risk.NEVER
    assert classify(Action("shell", "run numbers", {"code": "print(1)", "command": "python x.py"})) is Risk.ASK


@pytest.mark.asyncio
async def test_pages_reject_foreign_host_and_escape_titles():
    pytest.importorskip("aiohttp")
    from aiohttp.test_utils import TestClient, TestServer

    from rosekit.core.pages import Pages

    pages = Pages(port=8770)
    pages.add("demo", "<p>hi</p>", title="<script>x</script>")
    client = TestClient(TestServer(pages._app(False)))
    await client.start_server()
    try:
        bad = await client.get("/", headers={"Host": "evil.example:8770"})
        assert bad.status == 403
        good = await client.get("/", headers={"Host": "127.0.0.1:8770"})
        assert good.status == 200
        body = await good.text()
        assert "<script>x</script>" not in body and "&lt;script&gt;" in body
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_pages_bind_failure_cleans_up():
    pytest.importorskip("aiohttp")
    from rosekit.core.pages import Pages

    import socket

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen()
    port = sock.getsockname()[1]
    try:
        p = Pages(port=port)
        with pytest.raises(OSError):
            await p.start()
        assert p.runners == []
    finally:
        sock.close()


@pytest.mark.asyncio
async def test_email_first_fetch_is_quiet_then_new_mail_is_announced():
    from rosekit.core.context import Context
    from rosekit.core.settings import Settings
    from rosekit.skills.email_triage import EmailTriage

    ctx = Context(settings=Settings.load())
    seen = []
    ctx.bus.on("email.received", lambda e: seen.append(e.get("subject")))
    skill = EmailTriage(ctx)
    inbox = [{"id": "a"}]

    async def fake(method, url, params=None):  # noqa: ANN001, ANN202
        if url.endswith("/messages"):
            return {"messages": list(inbox)}
        mid = url.rsplit("/", 1)[1]
        return {"threadId": mid, "snippet": "s", "payload": {"headers": [
            {"name": "From", "value": "Asha <a@x.org>"}, {"name": "Subject", "value": f"mail {mid}"}]}}

    skill.google.request = fake
    await skill.unread()
    await asyncio.sleep(0.05)
    assert seen == []
    inbox.append({"id": "b"})
    await skill.unread()
    await asyncio.sleep(0.05)
    assert seen == ["mail b"]

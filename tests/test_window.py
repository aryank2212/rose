import json

from aiohttp.test_utils import TestClient, TestServer

from rose.web import Window


async def make():
    said = []

    async def on_text(t):
        said.append(t)

    w = Window(8770, on_text, lambda: said.append("MUTE"), lambda: None)
    client = TestClient(TestServer(w.app(), port=8770, host="127.0.0.1"))
    await client.start_server()
    return w, client, said


async def test_page_needs_token_and_right_host():
    w, c, _ = await make()
    try:
        assert (await c.get("/")).status == 403
        assert (await c.get(f"/?t={w.token}", headers={"Host": "evil.example:8770"})).status == 403
        r = await c.get(f"/?t={w.token}", headers={"Host": "127.0.0.1:8770"})
        assert r.status == 200 and "Type to Rose" in await r.text()
    finally:
        await c.close()


async def test_socket_refuses_other_websites_and_carries_typed_text():
    w, c, said = await make()
    try:
        bad = await c.get(f"/ws?t={w.token}", headers={"Host": "127.0.0.1:8770", "Origin": "https://evil.example"})
        assert bad.status == 403
        ws = await c.ws_connect(f"/ws?t={w.token}", headers={"Host": "127.0.0.1:8770",
                                                              "Origin": "http://127.0.0.1:8770"})
        first = json.loads((await ws.receive()).data)
        assert first["type"] == "history"
        await ws.send_str(json.dumps({"type": "say", "text": " what time is it "}))
        await ws.send_str(json.dumps({"type": "mute"}))
        w.emit({"type": "rose", "text": "noon"})
        got = []
        for _ in range(2):
            got.append(json.loads((await ws.receive(timeout=2)).data)["type"])
        assert "rose" in got
        assert sorted(said) == ["MUTE", "what time is it"]
        await ws.close()
    finally:
        await c.close()

"""Small local web server for incoming messages and the browser extension.

* ``POST /gowa``        GOWA's webhook (set GOWA's WHATSAPP_WEBHOOK to this address)
* ``GET/POST /instagram`` Instagram's webhook (reach it through your Cloudflare tunnel)
* ``GET /bridge``       websocket for the Rose browser extension (needs the pairing code)

It listens on 127.0.0.1 only. Instagram webhook calls are accepted only with a
valid signature from your app secret.
"""

from __future__ import annotations

import hmac
import logging
from typing import TYPE_CHECKING

from aiohttp import web

from .instagram import parse_webhook, verify_signature
from .whatsapp import parse_gowa_webhook

if TYPE_CHECKING:
    from .hub import MessagingHub

log = logging.getLogger("rose.server")


def make_app(hub: "MessagingHub", ig_app_secret: str = "", ig_verify_token: str = "",
             gowa_secret: str = "") -> web.Application:
    app = web.Application(client_max_size=2 * 1024 * 1024)

    async def gowa(request: web.Request) -> web.Response:
        body = await request.read()
        if gowa_secret:
            sig = request.headers.get("X-Hub-Signature-256", "")
            if not verify_signature(gowa_secret, body, sig):
                return web.Response(status=401)
        try:
            payload = await request.json()
        except ValueError:
            return web.Response(status=400)
        msg = parse_gowa_webhook(payload) if isinstance(payload, dict) else None
        if msg:
            await hub.incoming("whatsapp", msg["handle"], msg["text"], name=msg["name"], external_id=msg["id"])
        return web.json_response({"ok": True})

    async def ig_verify(request: web.Request) -> web.Response:
        q = request.query
        if q.get("hub.mode") == "subscribe" and ig_verify_token and hmac.compare_digest(
            q.get("hub.verify_token", ""), ig_verify_token
        ):
            return web.Response(text=q.get("hub.challenge", ""))
        return web.Response(status=403)

    async def ig_event(request: web.Request) -> web.Response:
        body = await request.read()
        if not verify_signature(ig_app_secret, body, request.headers.get("X-Hub-Signature-256", "")):
            log.warning("Dropped an Instagram webhook with a bad signature")
            return web.Response(status=401)
        try:
            payload = await request.json()
        except ValueError:
            return web.Response(status=400)
        for msg in parse_webhook(payload):
            await hub.incoming("instagram", msg["handle"], msg["text"], external_id=msg["id"])
        return web.Response(text="EVENT_RECEIVED")

    async def bridge(request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=30)
        await ws.prepare(request)
        if hub.bridge is not None:
            await hub.bridge.handle(ws)
        else:
            await ws.close()
        return ws

    app.router.add_post("/gowa", gowa)
    app.router.add_get("/instagram", ig_verify)
    app.router.add_post("/instagram", ig_event)
    async def ambient(request: web.Request) -> web.Response:
        page = hub.ctx.extras.get("ambient_page")
        if not page:
            return web.Response(status=404, text="The ambient skill isn't running.")
        return web.Response(text=page, content_type="text/html")

    async def ambient_json(request: web.Request) -> web.Response:
        fn = hub.ctx.extras.get("ambient_data")
        data = await fn() if fn else {}
        return web.json_response(data)

    app.router.add_get("/bridge", bridge)
    app.router.add_get("/ambient", ambient)
    app.router.add_get("/ambient.json", ambient_json)
    return app


async def start(hub: "MessagingHub", port: int, **kw: str) -> web.AppRunner:
    runner = web.AppRunner(make_app(hub, **kw), access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", port)
    await site.start()
    return runner

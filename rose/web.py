"""Rose's window: a small local page that shows what she hears and says.

It is served only on 127.0.0.1, checks the Host and Origin headers and needs
a random per-run token, so other websites or users can't talk to it.
"""

from __future__ import annotations

import asyncio
import json
import logging
import secrets as pysecrets
import shutil
import subprocess
import webbrowser
from importlib import resources
from typing import Any, Awaitable, Callable

from aiohttp import WSMsgType, web

log = logging.getLogger("rose.web")


class Window:
    def __init__(self, port: int, on_text: Callable[[str], Awaitable[Any]],
                 on_mute: Callable[[], None], on_forget: Callable[[], None]) -> None:
        self.port = port
        self.token = pysecrets.token_urlsafe(18)
        self.on_text = on_text
        self.on_mute = on_mute
        self.on_forget = on_forget
        self.clients: set[web.WebSocketResponse] = set()
        self.last_state: dict[str, Any] = {"type": "state", "state": "starting", "muted": False}
        self.recent: list[dict[str, Any]] = []
        self.runner: web.AppRunner | None = None
        self.tasks: set[asyncio.Task[Any]] = set()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/?t={self.token}"

    def allowed_hosts(self) -> set[str]:
        return {f"127.0.0.1:{self.port}", f"localhost:{self.port}"}

    @web.middleware
    async def guard(self, request: web.Request, handler):  # noqa: ANN001, ANN201
        if request.host not in self.allowed_hosts():
            raise web.HTTPForbidden(text="Wrong host.")
        origin = request.headers.get("Origin")
        if origin and origin not in {f"http://{h}" for h in self.allowed_hosts()}:
            raise web.HTTPForbidden(text="Wrong origin.")
        if not pysecrets.compare_digest(request.query.get("t", ""), self.token):
            raise web.HTTPForbidden(text="Open Rose's window from the link Rose prints.")
        return await handler(request)

    def app(self) -> web.Application:
        app = web.Application(middlewares=[self.guard])
        app.router.add_get("/", self.page)
        app.router.add_get("/ws", self.socket)
        return app

    async def page(self, _request: web.Request) -> web.Response:
        html = resources.files("rose").joinpath("web/index.html").read_text(encoding="utf-8")
        return web.Response(text=html, content_type="text/html",
                            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
                                     "Content-Security-Policy": "default-src 'self'; style-src 'unsafe-inline'; "
                                     "script-src 'unsafe-inline'; connect-src 'self' ws://127.0.0.1:* ws://localhost:*"})

    async def socket(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=20)
        await ws.prepare(request)
        self.clients.add(ws)
        await ws.send_str(json.dumps({"type": "history", "items": self.recent}))
        await ws.send_str(json.dumps(self.last_state))
        try:
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    continue
                try:
                    data = json.loads(msg.data)
                except ValueError:
                    continue
                kind = data.get("type")
                if kind == "say" and isinstance(data.get("text"), str) and data["text"].strip():
                    t = asyncio.get_running_loop().create_task(self.on_text(data["text"].strip()[:2000]))
                    self.tasks.add(t)
                    t.add_done_callback(self.tasks.discard)
                elif kind == "mute":
                    self.on_mute()
                elif kind == "forget":
                    self.on_forget()
        finally:
            self.clients.discard(ws)
        return ws

    def emit(self, event: dict[str, Any]) -> None:
        if event.get("type") == "state":
            self.last_state = event
        elif event.get("type") in ("you", "rose", "heard", "error"):
            self.recent = (self.recent + [event])[-40:]
        data = json.dumps(event)
        for ws in list(self.clients):
            if not ws.closed:
                t = asyncio.get_running_loop().create_task(ws.send_str(data))
                self.tasks.add(t)
                t.add_done_callback(self.tasks.discard)

    async def start(self) -> None:
        self.runner = web.AppRunner(self.app(), access_log=None)
        await self.runner.setup()
        await web.TCPSite(self.runner, "127.0.0.1", self.port).start()

    def open(self) -> None:
        """A small app-style window if a Chromium browser is there, else a normal tab."""
        for browser in ("chromium", "google-chrome-stable", "google-chrome", "brave", "brave-browser",
                        "microsoft-edge-stable", "vivaldi-stable"):
            if shutil.which(browser):
                subprocess.Popen([browser, f"--app={self.url}", "--window-size=440,680"],  # noqa: S603
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
                return
        webbrowser.open(self.url)

    async def stop(self) -> None:
        for ws in list(self.clients):
            await ws.close()
        if self.runner is not None:
            await self.runner.cleanup()

"""Rose's own pages: small web pages served from this laptop.

Skills register a page (HTML) and keep a ``state`` dict up to date; the page
polls ``/p/<name>/state.json`` and redraws. Used by the HUD, workbench, orbit
simulator, sky map, blueprint and idea board.

Everything is served on 127.0.0.1 only. The one exception is the phone HUD:
when the owner switch ``owner_only.phone_hud`` is on, a second, read-only
server on the home network serves just the pages marked ``phone_ok``, and only
to a link that carries a random key kept in Rose's data folder.
"""

from __future__ import annotations

import html
import json
import logging
import secrets
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from . import paths

if TYPE_CHECKING:
    from .context import Context

log = logging.getLogger("rose.pages")


@dataclass
class Page:
    name: str
    html: str
    title: str = ""
    phone_ok: bool = False
    state: dict[str, Any] = field(default_factory=dict)


class Pages:
    def __init__(self, port: int = 8770, phone_port: int = 8771) -> None:
        self.port = port
        self.phone_port = phone_port
        self.pages: dict[str, Page] = {}
        self.runners: list[Any] = []
        self.phone_on = False
        self._phone_runner: Any = None

    # -- registry ---------------------------------------------------------------
    def add(self, name: str, html: str, title: str = "", phone_ok: bool = False) -> Page:
        page = self.pages.get(name)
        if page:
            page.html, page.title, page.phone_ok = html, title or page.title, phone_ok
        else:
            page = self.pages[name] = Page(name, html, title or name.title(), phone_ok)
        return page

    def state(self, name: str) -> dict[str, Any]:
        """The live state dict of a page (create the page first)."""
        return self.pages[name].state

    def url(self, name: str) -> str:
        return f"http://127.0.0.1:{self.port}/p/{name}"

    def phone_key(self) -> str:
        path = paths.data_dir() / "phone_hud.key"
        if path.exists():
            return path.read_text(encoding="utf-8").strip()
        key = secrets.token_urlsafe(24)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(key, encoding="utf-8")
        try:
            path.chmod(0o600)
        except OSError:
            pass
        return key

    # -- serving ----------------------------------------------------------------
    def _app(self, phone: bool):  # noqa: ANN202
        from aiohttp import web

        key = self.phone_key() if phone else ""

        def find(request) -> Page:  # noqa: ANN001
            if phone and not secrets.compare_digest(request.query.get("key", ""), key):
                raise web.HTTPForbidden(text="Wrong or missing key.")
            page = self.pages.get(request.match_info["name"])
            if not page or (phone and not page.phone_ok):
                raise web.HTTPNotFound()
            return page

        async def index(request):  # noqa: ANN001, ANN202
            if phone and not secrets.compare_digest(request.query.get("key", ""), key):
                raise web.HTTPForbidden(text="Wrong or missing key.")
            items = "".join(
                f'<li><a href="/p/{html.escape(p.name)}{"?key=" + key if phone else ""}">{html.escape(p.title)}</a></li>'
                for p in self.pages.values()
                if (p.phone_ok or not phone) and not p.name.endswith("_model"))
            return web.Response(text=f"<h1>Rose</h1><ul>{items}</ul>", content_type="text/html")

        async def show(request):  # noqa: ANN001, ANN202
            return web.Response(text=find(request).html, content_type="text/html",
                                headers={"Cache-Control": "no-store"})

        async def state(request):  # noqa: ANN001, ANN202
            return web.Response(text=json.dumps(find(request).state, default=str),
                                content_type="application/json", headers={"Cache-Control": "no-store"})

        allowed_hosts = {f"127.0.0.1:{self.port}", f"localhost:{self.port}"}

        @web.middleware
        async def only_local_names(request, handler):  # noqa: ANN001, ANN202
            # Stops a web page from reading Rose's pages through DNS rebinding. The phone
            # server can't know its own address, so it relies on its secret key instead.
            if not phone and request.host not in allowed_hosts:
                raise web.HTTPForbidden(text="Wrong host.")
            return await handler(request)

        app = web.Application(middlewares=[only_local_names])
        app.router.add_get("/", index)
        app.router.add_get("/p/{name}", show)
        app.router.add_get("/p/{name}/state.json", state)
        return app

    async def start(self, phone: bool = False) -> None:
        from aiohttp import web

        runner = web.AppRunner(self._app(False))
        await runner.setup()
        try:
            await web.TCPSite(runner, "127.0.0.1", self.port).start()
        except OSError:
            await runner.cleanup()
            raise
        self.runners.append(runner)
        if phone:
            await self.start_phone()

    async def start_phone(self) -> None:
        from aiohttp import web

        if self.phone_on:
            return
        runner = web.AppRunner(self._app(True))
        await runner.setup()
        try:
            await web.TCPSite(runner, "0.0.0.0", self.phone_port).start()  # noqa: S104 - owner switch, keyed, read-only
        except OSError:
            await runner.cleanup()
            raise
        self.runners.append(runner)
        self._phone_runner = runner
        self.phone_on = True
        log.info("Phone HUD on port %s", self.phone_port)

    async def stop_phone(self) -> None:
        """Stop only the phone server (the owner turned phone HUD off); local pages keep running."""
        runner, self._phone_runner = self._phone_runner, None
        self.phone_on = False
        if runner is None:
            return
        if runner in self.runners:
            self.runners.remove(runner)
        await runner.cleanup()
        log.info("Phone HUD stopped")

    async def stop(self) -> None:
        for r in self.runners:
            await r.cleanup()
        self.runners.clear()
        self._phone_runner = None
        self.phone_on = False


def get_pages(ctx: "Context") -> Pages:
    """The shared Pages object (made on first use; app.py starts the servers)."""
    pages = ctx.extras.get("pages")
    if pages is None:
        pages = ctx.extras["pages"] = Pages(ctx.settings.get("pages", "port"), ctx.settings.get("pages", "phone_port"))
    return pages


POLL_SCRIPT = """
<script>
async function roseState(name){const r=await fetch('/p/'+name+'/state.json'+location.search);return r.json();}
function rosePoll(name,draw,ms){const go=async()=>{try{draw(await roseState(name));}catch(e){}};go();setInterval(go,ms||1000);}
</script>
"""

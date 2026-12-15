"""Ambient display: a calm full-screen page with the time, weather, your
next reminder, focus streak and NASA's space picture, at
http://127.0.0.1:<bridge_port>/ambient on this laptop (only this laptop can
open it).
It also opens by itself after you've been idle for a while, if you set
[ambient] idle_minutes.
"""

from __future__ import annotations

import asyncio
import time

from ..core.skills import Skill
from ..core.tools import tool
from ..desktop import extras

PAGE = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Rose</title><style>
body{margin:0;height:100vh;background:#0b0d12;color:#e8e6ef;font-family:system-ui,sans-serif;display:flex;
align-items:center;justify-content:center;overflow:hidden}
#bg{position:fixed;inset:0;background-size:cover;background-position:center;opacity:.28;filter:blur(2px)}
main{position:relative;text-align:center}#t{font-size:16vw;font-weight:200;letter-spacing:-.04em}
.row{font-size:2.2vw;opacity:.85;margin:.6em}.dim{opacity:.55;font-size:1.4vw}
</style></head><body><div id="bg"></div><main><div id="t">--:--</div><div class="row" id="w"></div>
<div class="row" id="n"></div><div class="row" id="s"></div><div class="dim" id="p"></div></main><script>
function tick(){const d=new Date();document.getElementById('t').textContent=
d.toLocaleTimeString([], {hour:'2-digit',minute:'2-digit'})}
async function load(){try{const r=await fetch('/ambient.json');const j=await r.json();
w.textContent=j.weather||'';n.textContent=j.next||'';s.textContent=j.streak||'';p.textContent=j.picture_title||'';
if(j.picture_url)bg.style.backgroundImage='url('+j.picture_url+')'}catch(e){}}
tick();load();setInterval(tick,1000);setInterval(load,60000);</script></body></html>"""


class Ambient(Skill):
    name = "ambient"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.cache: dict = {}
        self.cache_at = 0.0
        self.task: asyncio.Task | None = None
        self.opened_idle = False

    async def start(self) -> None:
        self.ctx.extras["ambient_page"] = PAGE
        self.ctx.extras["ambient_data"] = self.data
        self.task = self.ctx.task(self._idle_watch())

    async def stop(self) -> None:
        if self.task:
            self.task.cancel()

    async def data(self) -> dict:
        if time.time() - self.cache_at < 300:
            return self.cache
        out: dict = {}
        for key, tool_name in (("weather", "weather_now"), ("next", "list_reminders"), ("streak", "focus_streak")):
            if self.ctx.tools.get(tool_name):
                try:
                    out[key] = (await self.ctx.tools.call(tool_name, {}))[:140]
                except Exception:  # noqa: BLE001
                    pass
        pic = self.ctx.extras.get("space_picture")
        if isinstance(pic, dict):
            out["picture_url"], out["picture_title"] = pic.get("url", ""), pic.get("title", "")
        self.cache, self.cache_at = out, time.time()
        return out

    def url(self) -> str:
        port = self.ctx.settings.get("messaging", "bridge_port")
        return f"http://127.0.0.1:{port}/ambient"

    @tool("ambient_display", "Open the ambient display (clock, weather, reminders, space picture).")
    async def ambient_display(self) -> str:
        extras.open_path(self.url())
        return "Ambient display is open."

    async def _idle_watch(self) -> None:
        while True:
            await asyncio.sleep(60)
            minutes = int(self.ctx.settings.get("ambient", "idle_minutes"))
            if minutes <= 0:
                continue
            idle = await extras.idle_seconds()
            if idle is None:
                continue
            if idle >= minutes * 60 and not self.opened_idle:
                self.opened_idle = True
                extras.open_path(self.url())
            elif idle < 60:
                self.opened_idle = False


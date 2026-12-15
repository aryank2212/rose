"""Holographic HUD: a see-through, always-on-top panel with live rings for
CPU, GPU, battery, weather and time, plus Rose's running jobs and the
mission clock. "Rose, show the HUD" / "hide the HUD".

With the notch running it's a Tk overlay (right-click it to close). Without
one it opens as Rose's local page "hud", which the phone HUD can also show
when the owner has switched that on.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime
from typing import Any

from ..core.jobs import get_jobs
from ..core.pages import POLL_SCRIPT, get_pages
from ..core.skills import Skill
from ..core.tools import tool
from ._hud_core import CpuReader, GpuReader, WeatherCache, build_hud_state, lan_ip, phone_link, read_battery

log = logging.getLogger("rose.hud")

WIDTH, HEIGHT = 580, 330
BG = "#04070c"
CYAN = "#29e6ff"
DIM = "#0f3440"
DIM_TEXT = "#5fa8b8"
AMBER = "#ffb74d"
RED = "#ff6b6b"
MONO = "DejaVu Sans Mono"


def ring_color(ring: dict[str, Any]) -> str:
    v = ring.get("value")
    if v is None:
        return DIM
    if ring.get("key") in ("cpu", "gpu") and v >= 0.85:
        return AMBER
    if ring.get("key") == "battery" and v < 0.2 and "⚡" not in str(ring.get("text", "")):
        return RED
    return CYAN


def draw_hud(canvas: Any, state: dict[str, Any], width: int = WIDTH, height: int = HEIGHT) -> None:
    """Draw the HUD on a Tk Canvas (or anything with the same create_* methods)."""
    canvas.delete("all")
    rings = state.get("rings") or []
    n = max(1, len(rings))
    slot, r, cy = width / n, 36, 62
    for i, ring in enumerate(rings):
        cx = slot * i + slot / 2
        box = (cx - r, cy - r, cx + r, cy + r)
        canvas.create_oval(*box, outline=DIM, width=6)
        v = ring.get("value")
        if v:
            canvas.create_arc(*box, start=90, extent=-min(359.9, 360.0 * float(v)), style="arc",
                              outline=ring_color(ring), width=6)
        canvas.create_text(cx, cy, text=str(ring.get("text", ""))[:12], fill=CYAN, font=(MONO, 9, "bold"))
        canvas.create_text(cx, cy + r + 14, text=str(ring.get("label", "")), fill=DIM_TEXT, font=(MONO, 8))

    top = 132
    canvas.create_line(16, top, width - 16, top, fill=DIM)
    half = width / 2
    canvas.create_text(20, top + 16, text="JOBS", anchor="w", fill=DIM_TEXT, font=(MONO, 9, "bold"))
    canvas.create_text(half + 10, top + 16, text="MISSION CLOCK", anchor="w", fill=DIM_TEXT, font=(MONO, 9, "bold"))
    jobs = state.get("jobs") or []
    if not jobs:
        canvas.create_text(20, top + 40, text="no jobs running", anchor="w", fill=DIM_TEXT, font=(MONO, 9))
    for k, job in enumerate(jobs[:6]):
        y = top + 40 + k * 24
        running = job.get("status") == "running"
        canvas.create_text(20, y, text=str(job.get("title", ""))[:24], anchor="w",
                           fill=CYAN if running else DIM_TEXT, font=(MONO, 9))
        x0, x1 = half - 90, half - 20
        canvas.create_rectangle(x0, y - 4, x1, y + 4, outline=DIM)
        p = max(0.0, min(1.0, float(job.get("progress") or 0)))
        if p:
            canvas.create_rectangle(x0, y - 4, x0 + (x1 - x0) * p, y + 4, outline="",
                                    fill=CYAN if running else DIM_TEXT)
    missions = state.get("missions") or []
    if not missions:
        canvas.create_text(half + 10, top + 40, text="no missions", anchor="w", fill=DIM_TEXT, font=(MONO, 9))
    for k, m in enumerate(missions[:3]):
        y = top + 44 + k * 34
        canvas.create_text(half + 10, y, text=str(m.get("countdown", "")), anchor="w",
                           fill=AMBER if m.get("passed") else CYAN, font=(MONO, 15, "bold"))
        canvas.create_text(half + 10, y + 16, text=str(m.get("name", ""))[:30], anchor="w", fill=DIM_TEXT,
                           font=(MONO, 8))
    canvas.create_text(width - 16, height - 14, text=f"{state.get('date', '')}  {state.get('time', '')}",
                       anchor="e", fill=DIM_TEXT, font=(MONO, 8))
    canvas.create_text(16, height - 14, text="ROSE // HUD", anchor="w", fill=DIM, font=(MONO, 8, "bold"))


HUD_PAGE = """<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Rose HUD</title><style>
html,body{margin:0;background:#04070c;color:#29e6ff;font-family:'DejaVu Sans Mono',Menlo,monospace}
#wrap{max-width:900px;margin:0 auto;padding:12px}canvas{width:100%;display:block}
#off{display:none;text-align:center;padding:40px;color:#5fa8b8}
</style></head><body><div id="wrap"><canvas id="c" width="900" height="520"></canvas>
<div id="off">The HUD is off. Ask Rose to show it.</div></div>""" + POLL_SCRIPT + """<script>
const c=document.getElementById('c'),g=c.getContext('2d');
function col(r){if(r.value==null)return '#0f3440';if((r.key=='cpu'||r.key=='gpu')&&r.value>=.85)return '#ffb74d';
if(r.key=='battery'&&r.value<.2&&String(r.text).indexOf('⚡')<0)return '#ff6b6b';return '#29e6ff';}
function txt(s,x,y,size,color,align){g.font=(size||14)+'px DejaVu Sans Mono,monospace';g.fillStyle=color||'#29e6ff';
g.textAlign=align||'left';g.textBaseline='middle';g.fillText(s,x,y);}
function draw(s){const off=!s||!s.on;document.getElementById('off').style.display=off?'block':'none';
c.style.display=off?'none':'block';if(off)return;const W=c.width,H=c.height;g.clearRect(0,0,W,H);
const rings=s.rings||[],n=Math.max(1,rings.length),slot=W/n,r=Math.min(60,slot/2-12),cy=90;
rings.forEach((ring,i)=>{const cx=slot*i+slot/2;g.lineWidth=10;g.strokeStyle='#0f3440';g.beginPath();
g.arc(cx,cy,r,0,Math.PI*2);g.stroke();if(ring.value){g.strokeStyle=col(ring);g.shadowColor=col(ring);g.shadowBlur=12;
g.beginPath();g.arc(cx,cy,r,-Math.PI/2,-Math.PI/2+Math.PI*2*Math.min(.9999,ring.value));g.stroke();g.shadowBlur=0;}
txt(ring.text||'',cx,cy,15,'#29e6ff','center');txt(ring.label||'',cx,cy+r+22,13,'#5fa8b8','center');});
let top=210;g.strokeStyle='#0f3440';g.lineWidth=1;g.beginPath();g.moveTo(16,top);g.lineTo(W-16,top);g.stroke();
txt('JOBS',20,top+24,14,'#5fa8b8');txt('MISSION CLOCK',W/2+10,top+24,14,'#5fa8b8');
const jobs=s.jobs||[];if(!jobs.length)txt('no jobs running',20,top+58,14,'#5fa8b8');
jobs.slice(0,6).forEach((j,k)=>{const y=top+58+k*36,run=j.status=='running';txt((j.title||'').slice(0,26),20,y,14,
run?'#29e6ff':'#5fa8b8');const x0=W/2-150,x1=W/2-20;g.strokeStyle='#0f3440';g.strokeRect(x0,y-6,x1-x0,12);
g.fillStyle=run?'#29e6ff':'#5fa8b8';g.fillRect(x0,y-6,(x1-x0)*Math.max(0,Math.min(1,j.progress||0)),12);});
const ms=s.missions||[];if(!ms.length)txt('no missions',W/2+10,top+58,14,'#5fa8b8');
ms.slice(0,3).forEach((m,k)=>{const y=top+64+k*62;txt(m.countdown||'',W/2+10,y,28,m.passed?'#ffb74d':'#29e6ff');
txt((m.name||'').slice(0,32),W/2+10,y+26,13,'#5fa8b8');});
txt((s.date||'')+'  '+(s.time||''),W-16,H-16,13,'#5fa8b8','right');txt('ROSE // HUD',16,H-16,13,'#0f3440');}
rosePoll('hud',draw,2000);
</script></body></html>"""


class Hud(Skill):
    name = "hud"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.on = False  # the HUD (window or page) is showing
        self.window_on = False  # shown as a Tk overlay
        self.phone_feed = False  # keep the page state fresh for the phone link
        self.state: dict[str, Any] = {"on": False}
        self.cpu = CpuReader()
        self.gpu = GpuReader()
        self.weather = WeatherCache()
        self.feed_task: asyncio.Task | None = None
        self.switch_task: asyncio.Task | None = None
        self._last_page = 0.0
        self._loop: asyncio.AbstractEventLoop | None = None
        # Each show bumps the generation. A right-click close remembers the generation it
        # closed, so a late hide can't undo a newer show, and draws for the closed
        # generation don't reopen the window before the hide runs.
        self._gen = 0
        self._closed_gen = -1
        # Touched only in the Tk thread:
        self._win: Any = None
        self._canvas: Any = None

    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        pages = get_pages(self.ctx)
        pages.add("hud", HUD_PAGE, "Rose HUD", phone_ok=True)
        self._set_page({"on": False})
        self.ctx.extras["hud_state"] = lambda: dict(self.state)
        self.switch_task = self.ctx.task(self._watch_phone_switch())

    async def stop(self) -> None:
        self.on = self.phone_feed = False
        if self.feed_task:
            self.feed_task.cancel()
        if self.switch_task:
            self.switch_task.cancel()
        self._close_window()

    # -- the owner's phone HUD switch -------------------------------------------------
    async def check_phone_switch(self) -> None:
        """Stop the phone server as soon as the owner turns phone HUD off (settings
        reload in the background; there is no change event, so this is polled)."""
        if self.ctx.settings.get("owner_only", "phone_hud"):
            return
        self.phone_feed = False
        pages = self.ctx.extras.get("pages")
        if pages is not None and pages.phone_on:
            await pages.stop_phone()

    async def _watch_phone_switch(self, every: float = 3.0) -> None:
        while True:
            try:
                await self.check_phone_switch()
            except Exception:  # noqa: BLE001
                log.exception("Phone HUD switch check failed")
            await asyncio.sleep(every)

    # -- readings ---------------------------------------------------------------
    def _missions(self) -> list[dict[str, Any]]:
        fn = self.ctx.extras.get("missions")
        try:
            return list(fn()) if callable(fn) else []
        except Exception:  # noqa: BLE001
            return []

    async def snapshot(self) -> dict[str, Any]:
        if self.weather.due():
            lat = self.ctx.settings.get("space", "latitude")
            lon = self.ctx.settings.get("space", "longitude")
            self.ctx.task(self.weather.refresh(float(lat), float(lon)))
        return build_hud_state(
            datetime.now(),
            cpu=self.cpu.read(),
            gpu=await self.gpu.read(),
            battery=read_battery(),
            weather=self.weather.value,
            jobs=get_jobs(self.ctx).snapshot(),
            missions=self._missions(),
        )

    def _set_page(self, state: dict[str, Any]) -> None:
        try:
            page_state = get_pages(self.ctx).state("hud")
        except KeyError:
            return
        page_state.clear()
        page_state.update(state)  # same dict object, so the page server sees it at once

    async def refresh(self, force_page: bool = False) -> dict[str, Any]:
        await self.check_phone_switch()
        self.state = await self.snapshot()
        if self.window_on:
            call = self.ctx.extras.get("tk_call")
            if call:
                state, gen = dict(self.state), self._gen
                call(lambda root: self._draw(root, state, gen))
        every = float(self.ctx.settings.get("hud", "refresh_seconds") or 2.0)
        if force_page or time.monotonic() - self._last_page >= every:
            self._set_page(self.state)
            self._last_page = time.monotonic()
        return self.state

    async def _feed(self) -> None:
        while self.on or self.phone_feed:
            try:
                await self.refresh()
            except Exception:  # noqa: BLE001
                log.exception("HUD refresh failed")
            await asyncio.sleep(1.0 if self.window_on else 2.0)

    def _ensure_feed(self) -> None:
        if self.feed_task is None or self.feed_task.done():
            self.feed_task = self.ctx.task(self._feed())

    # -- the Tk overlay (these run in the Tk thread) --------------------------------------
    def _open_window(self, root: Any) -> None:
        if self._win is not None:
            return
        import tkinter as tk  # noqa: PLC0415

        win = tk.Toplevel(root)
        win.overrideredirect(True)
        win.configure(bg=BG)
        alpha = float(self.ctx.settings.get("hud", "alpha") or 0.85)
        for attr, value in (("-topmost", True), ("-alpha", max(0.3, min(1.0, alpha)))):
            try:
                win.attributes(attr, value)
            except tk.TclError:
                pass  # some window managers can't do see-through; it still works
        x = max(0, root.winfo_screenwidth() - WIDTH - 24)
        win.geometry(f"{WIDTH}x{HEIGHT}+{x}+64")
        canvas = tk.Canvas(win, width=WIDTH, height=HEIGHT, bg=BG, highlightthickness=1,
                           highlightbackground=DIM)
        canvas.pack()
        canvas.bind("<Button-3>", lambda _e: self._closed_by_click())
        self._win, self._canvas = win, canvas

    def _draw(self, root: Any, state: dict[str, Any], gen: int | None = None) -> None:
        if not self.window_on or self._closed_gen == self._gen:
            return
        if gen is not None and gen != self._gen:
            return
        if self._canvas is None:
            self._open_window(root)
        draw_hud(self._canvas, state)

    def _destroy_window(self, _root: Any = None) -> None:
        if self._win is not None:
            try:
                self._win.destroy()
            except Exception:  # noqa: BLE001, S110
                pass
        self._win = self._canvas = None

    def _close_window(self) -> None:
        call = self.ctx.extras.get("tk_call")
        if call:
            call(self._destroy_window)

    def _closed_by_click(self) -> None:
        gen = self._gen
        self._closed_gen = gen
        self._destroy_window()
        if self._loop:
            self._loop.call_soon_threadsafe(self._hide_now, gen)

    # -- show / hide ------------------------------------------------------------------
    def _hide_now(self, gen: int | None = None) -> None:
        if gen is not None and gen != self._gen:
            return  # a newer show happened after this close; leave it showing
        self.on = self.window_on = self.phone_feed = False
        self.state = {"on": False}
        self._set_page(self.state)

    async def show_hud(self) -> str:
        if self.on and self._closed_gen == self._gen:
            self._hide_now()  # closed by a right-click whose hide hasn't run yet
        if self.on:
            return "The HUD is already on."
        self._gen += 1
        call = self.ctx.extras.get("tk_call")
        if call:
            self.on = self.window_on = True
            await self.refresh(force_page=True)
            self._ensure_feed()
            return "HUD is on."
        pages = get_pages(self.ctx)
        if not pages.runners:
            return "I can't show the HUD: there's no screen window and Rose's pages aren't running."
        self.on = True
        await self.refresh(force_page=True)
        self._ensure_feed()
        try:
            from ..desktop.extras import open_path  # noqa: PLC0415

            open_path(pages.url("hud"))
        except Exception:  # noqa: BLE001
            return f"The HUD is ready at {pages.url('hud')}."
        return "The HUD is open in your browser."

    async def hide_hud(self) -> str:
        was_on = self.on or self.phone_feed
        if self.window_on:
            self._close_window()
        self._hide_now()
        return "HUD is off." if was_on else "The HUD wasn't on."

    @tool("hud_show", "Show the holographic HUD: live rings for CPU, GPU, battery, weather and time, "
                      "plus running jobs and mission countdowns.")
    async def hud_show(self) -> str:
        return await self.show_hud()

    @tool("hud_hide", "Hide the holographic HUD.")
    async def hud_hide(self) -> str:
        return await self.hide_hud()

    @tool("hud_toggle", "Show the HUD if it's hidden, hide it if it's showing.")
    async def hud_toggle(self) -> str:
        return await (self.hide_hud() if self.on else self.show_hud())

    @tool("phone_hud_link", "Put the link for the HUD on your phone (same Wi-Fi) on the screen. Only works when "
                            "the owner has switched the phone HUD on in Rose's settings.")
    async def phone_hud_link(self) -> str:
        if not self.ctx.settings.get("owner_only", "phone_hud"):
            return ("The phone HUD is an owner-only switch in Rose's settings. Turn on phone HUD there, "
                    "then restart Rose and ask me again.")
        pages = get_pages(self.ctx)
        if not pages.phone_on:
            return "The phone HUD switch is on, but its server isn't running yet. Restart Rose and ask me again."
        ip = lan_ip()
        if ip.startswith("127."):
            return "I couldn't find this laptop's address on your home network. Are you on Wi-Fi?"
        link = phone_link(ip, pages.phone_port, pages.phone_key())
        self.phone_feed = True
        await self.refresh(force_page=True)
        self._ensure_feed()
        self.ctx.show("phone_hud", f"Phone HUD (same Wi-Fi only): {link}")
        return "The link is on your screen. Open it on your phone while it's on the same Wi-Fi."

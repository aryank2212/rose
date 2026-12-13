"""Holo workbench: spin, zoom and take apart a 3D model by voice.

"Rose, open the gear model on the workbench", "spin it slowly", "zoom in",
"take it apart", "put it back together", "reset the view".

The model (STL, OBJ, GLB or GLTF, found by name under your home folder) is
shown on a local page with three.js in a dark scene with cyan edges. The file
is read once, base64 encoded, and served from a companion page, so the state
the page polls stays tiny.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
from pathlib import Path
from typing import Any

from ..core.pages import get_pages
from ..core.skills import Skill
from ..core.tools import tool
from . import _page_open
from ._workbench_html import WORKBENCH_HTML
from ._workbench_logic import (
    find_models,
    inline_gltf,
    is_sample_request,
    model_format,
    next_zoom,
    obj_parts,
    parse_amount,
    parse_speed,
    pick_model,
    wants_sample,
)

PAGE = "workbench"
MODEL_PAGE = "workbench_model"


class Workbench(Skill):
    name = "workbench"
    description = "Show a 3D model on a hologram-style page and spin, zoom or explode it by voice."

    async def start(self) -> None:
        self._state()

    def _state(self) -> dict[str, Any]:
        pages = get_pages(self.ctx)
        if PAGE not in pages.pages:
            pages.add(PAGE, WORKBENCH_HTML, "Holo workbench")
            pages.state(PAGE).update({"model": "", "name": "", "format": "", "rev": 0, "spin": 0.0, "zoom": 1.0,
                                      "explode": 0.0, "reset": 0, "wireframe": False})
        return pages.state(PAGE)

    def _max_bytes(self) -> int:
        return max(1, int(self.ctx.settings.get("workbench", "max_mb"))) * 1_000_000

    async def _find(self, name: str) -> Path | None:
        raw = name.strip().strip('"').strip("'")
        p = Path(os.path.expanduser(raw))
        if p.is_file() and model_format(p):
            return p
        if os.sep in raw or "/" in raw:
            return None
        roots = list(self.ctx.settings.get("workbench", "search_roots")) or ["~"]
        depth = int(self.ctx.settings.get("workbench", "max_depth"))
        found = await asyncio.to_thread(find_models, roots, depth)
        return pick_model(raw, found)

    def _show(self) -> str:
        return "" if _page_open.open_page(self.ctx, PAGE) else f" It's at {get_pages(self.ctx).url(PAGE)}."

    def _fresh(self, st: dict[str, Any]) -> None:
        st.update(rev=st.get("rev", 0) + 1, reset=st.get("reset", 0) + 1, spin=0.0, zoom=1.0, explode=0.0)

    async def _ensure_open(self) -> tuple[dict[str, Any], str]:
        st = self._state()
        if st.get("model"):
            return st, ""
        await self.workbench_open("sample")
        return st, "I opened the sample model first. "

    @tool("workbench_open",
          "Open the holo workbench with a 3D model file the owner names (STL, OBJ, GLB or GLTF, found by name "
          "or path in the home folder), or the built-in sample arc reactor when he says sample or names nothing.",
          {"model": {"type": "string", "description": "Model file name or path, or 'sample'."}})
    async def workbench_open(self, model: str = "sample") -> str:
        st = self._state()
        # A file of his that matches ("gear", "test") wins over the sample; only "sample",
        # "demo" or nothing skips the search.
        path = None if is_sample_request(model) else await self._find(model)
        if path is None and wants_sample(model):
            st.update(model="sample", name="Arc reactor sample", format="")
            self._fresh(st)
            return ("The workbench is open with the sample arc reactor. Say spin it, zoom in, or take it apart."
                    + self._show())
        if path is None:
            return (f"I couldn't find a 3D model called {model}. I look for STL, OBJ, GLB and GLTF files in "
                    "your home folder.")
        fmt = model_format(path) or ""
        limit = self._max_bytes()
        try:
            size = path.stat().st_size
        except OSError:
            return f"I can't read {path.name}."
        if size > limit:
            return f"{path.name} is {size / 1e6:.0f} megabytes, and my limit is {limit // 1_000_000}."
        try:
            data = await asyncio.to_thread(path.read_bytes)
            if fmt == "gltf":
                data = await asyncio.to_thread(inline_gltf, data, path.parent, None, limit)
        except ValueError:
            return f"{path.name} with its texture and buffer files is over my {limit // 1_000_000} megabyte limit."
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return f"I couldn't read {path.name}."
        get_pages(self.ctx).add(MODEL_PAGE, base64.b64encode(data).decode("ascii"), "Workbench model data")
        st.update(model="file", name=path.stem, format=fmt)
        self._fresh(st)
        self.ctx.activity.record("workbench", f"Opened {path.name} on the workbench")
        note = ""
        if fmt == "stl":
            note = " It's one solid piece, so it won't come apart."
        elif fmt == "obj" and obj_parts(data.decode("utf-8", errors="ignore")) <= 1:
            note = " It looks like a single piece, so taking it apart won't do much."
        return f"{path.stem} is on the workbench.{note}" + self._show()

    @tool("workbench_spin", "Spin the workbench model. Speed in degrees per second, or words like slow, fast, "
          "faster, reverse, stop.", {"speed": {"type": "string", "description": "e.g. '45', 'slow', 'stop'."}})
    async def workbench_spin(self, speed: str = "") -> str:
        st, pre = await self._ensure_open()
        st["spin"] = parse_speed(speed, float(st.get("spin") or 0.0))
        if not st["spin"]:
            return pre + "Stopped spinning."
        way = "the other way" if st["spin"] < 0 else ""
        return pre + f"Spinning at {abs(st['spin']):.0f} degrees a second {way}".strip() + "."

    @tool("workbench_zoom", "Zoom the workbench view: 'in', 'out', a level like 2, a percent, or 'fit'.",
          {"how": {"type": "string", "description": "in, out, a lot closer, 2, 150 percent, fit."}})
    async def workbench_zoom(self, how: str = "in") -> str:
        st, pre = await self._ensure_open()
        st["zoom"] = next_zoom(float(st.get("zoom") or 1.0), how)
        return pre + ("Showing the whole model." if st["zoom"] == 1.0 else f"Zoom {st['zoom']:g} times.")

    @tool("workbench_explode", "Take the workbench model apart (exploded view). Amount from 0 (together) to 1 "
          "(fully apart), or words like half, a bit, apart, together.",
          {"amount": {"type": "string", "description": "e.g. 'apart', 'half', '0.3', 'together'."}})
    async def workbench_explode(self, amount: str = "apart") -> str:
        st, pre = await self._ensure_open()
        value = parse_amount(amount)
        if value is None:
            return "Say how far apart, like a bit, half, or all the way."
        st["explode"] = value
        if value == 0:
            return pre + "Putting it back together."
        if st.get("format") == "stl":
            return pre + "This model is one solid piece, so there's nothing to take apart."
        return pre + ("Taking it all the way apart." if value >= 1 else f"Opening it up {value * 100:.0f} percent.")

    @tool("workbench_reset", "Reset the workbench: stop spinning, put the model together, fit it in view.")
    async def workbench_reset(self) -> str:
        st = self._state()
        if not st.get("model"):
            return "The workbench isn't open. Say open the workbench."
        st.update(reset=st.get("reset", 0) + 1, spin=0.0, zoom=1.0, explode=0.0)
        return "View reset."

    @tool("workbench_wireframe", "Switch the workbench model between wireframe and solid hologram look.",
          {"on": {"type": "boolean", "description": "true for wireframe, false for solid."}})
    async def workbench_wireframe(self, on: bool = True) -> str:
        st, pre = await self._ensure_open()
        st["wireframe"] = bool(on)
        return pre + ("Wireframe on." if on else "Solid view.")

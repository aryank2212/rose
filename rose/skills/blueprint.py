"""Blueprint mode: Rose draws a flowchart while you talk.

"Rose, start a blueprint called login flow", then just describe it: "the app
talks to the API", "the API reads from the database". Each sentence updates a
Mermaid flowchart on a blueprint-blue page. "Undo that" steps back, "save the
blueprint" writes a .mmd file and a Markdown copy.

With a brain, the sentence and the current diagram go to the brain as data
and only a checked Mermaid flowchart comes back. Without one, a simple rule
understands sentences like "A connects to B".
"""

from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path
from typing import Any

from ..core.guard import Action
from ..core.pages import POLL_SCRIPT, get_pages
from ..core.paths import data_dir
from ..core.skills import Skill
from ..core.textio import JsonFile
from ..core.tools import tool
from . import _page_open
from ._blueprint_logic import SYSTEM, apply_rule, clean_mermaid, count_nodes, empty_source, label_text, markdown

PAGE = "blueprint"
MAX_HISTORY = 50

_HTML = r"""<!doctype html>
<html><head><meta charset="utf-8"><title>Rose blueprint</title>
<style>
html,body{margin:0;min-height:100%;}
body{background-color:#0d3f73;color:#eaf5ff;font-family:'Courier New',monospace;min-height:100vh;
 background-image:linear-gradient(rgba(255,255,255,.18) 1px,transparent 1px),
  linear-gradient(90deg,rgba(255,255,255,.18) 1px,transparent 1px),
  linear-gradient(rgba(255,255,255,.07) 1px,transparent 1px),
  linear-gradient(90deg,rgba(255,255,255,.07) 1px,transparent 1px);
 background-size:100px 100px,100px 100px,20px 20px,20px 20px;}
header{padding:18px 28px 0;display:flex;justify-content:space-between;align-items:baseline}
h1{font-weight:normal;font-size:18px;letter-spacing:.25em;text-transform:uppercase;margin:0;
 border-bottom:2px solid rgba(255,255,255,.7);padding-bottom:4px}
#meta{font-size:12px;opacity:.75;letter-spacing:.1em}
#d{padding:30px;display:flex;justify-content:center}
#d svg{max-width:94vw;height:auto}
#hint{opacity:.7;font-size:15px;margin-top:20vh;text-align:center}
#err{position:fixed;bottom:12px;left:28px;font-size:12px;color:#ffd27f}
</style></head><body>
<header><h1 id="t">Blueprint</h1><div id="meta"></div></header>
<div id="d"><div id="hint">Describe it out loud: "the app talks to the API".</div></div><div id="err"></div>
__POLL__
<script type="module">
import mermaid from 'https://cdn.jsdelivr.net/npm/mermaid@10.9.1/dist/mermaid.esm.min.mjs';
mermaid.initialize({startOnLoad:false, securityLevel:'strict', theme:'base', flowchart:{curve:'linear', htmlLabels:false},
  themeVariables:{background:'transparent', primaryColor:'#0d3f73', primaryTextColor:'#ffffff',
  primaryBorderColor:'#ffffff', lineColor:'#ffffff', secondaryColor:'#0d3f73', tertiaryColor:'#0d3f73',
  fontFamily:'Courier New, monospace', edgeLabelBackground:'#0d3f73', clusterBkg:'#0d3f73'}});
const d = document.getElementById('d'), err = document.getElementById('err');
let rev = null, n = 0;
rosePoll('blueprint', async s => {
  document.getElementById('t').textContent = s.title || 'Blueprint';
  document.getElementById('meta').textContent = (s.nodes || 0) + ' boxes  rev ' + (s.rev || 0);
  if (s.rev === rev) return; rev = s.rev;
  const lines = (s.source || '').trim().split('\n');
  if (lines.length < 2){ d.innerHTML = '<div id="hint">Describe it out loud: "the app talks to the API".</div>'; return; }
  try { const out = await mermaid.render('bp' + (n++), s.source); d.innerHTML = out.svg; err.textContent = ''; }
  catch(e){ err.textContent = "I couldn't draw this version."; }
}, 800);
</script></body></html>
"""
HTML = _HTML.replace("__POLL__", POLL_SCRIPT)


class Blueprint(Skill):
    name = "blueprint"
    description = "Draw a flowchart as the owner describes it out loud."

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.file = JsonFile(data_dir() / "blueprint.json", {"title": "", "source": "", "history": []})
        self.data: dict[str, Any] = {}

    async def start(self) -> None:
        self.data = self.file.load()
        self._publish()

    def _publish(self) -> None:
        pages = get_pages(self.ctx)
        if PAGE not in pages.pages:
            pages.add(PAGE, HTML, "Blueprint")
        st = pages.state(PAGE)
        src = self.data.get("source", "")
        st.update(title=self.data.get("title", "") or "Blueprint", source=src, nodes=count_nodes(src),
                  rev=st.get("rev", 0) + 1)

    def _save_state(self) -> None:
        self.data["history"] = self.data.get("history", [])[-MAX_HISTORY:]
        self.file.save(self.data)
        self._publish()

    def _push(self) -> None:
        self.data.setdefault("history", []).append({"title": self.data.get("title", ""),
                                                    "source": self.data.get("source", "")})

    def _direction(self) -> str:
        return str(self.ctx.settings.get("blueprint", "direction"))

    @tool("blueprint_start", "Start a new blueprint (a flowchart Rose draws while the owner talks) and show it.",
          {"title": {"type": "string", "description": "Name of the diagram."}})
    async def blueprint_start(self, title: str = "") -> str:
        if not self.data:
            self.data = self.file.load()
        if self.data.get("source", "").strip().count("\n") >= 1:
            self._push()
        self.data["title"] = label_text(title) or "Untitled blueprint"
        self.data["source"] = empty_source(self._direction())
        self._save_state()
        opened = _page_open.open_page(self.ctx, PAGE)
        where = "" if opened else f" It's at {get_pages(self.ctx).url(PAGE)}."
        return f"Blueprint {self.data['title']} is ready. Describe it and I'll draw it.{where}"

    @tool("blueprint_add", "Add what the owner just said to the blueprint diagram, e.g. 'the app talks to the API'.",
          {"text": {"type": "string", "description": "The spoken sentence, as said."}}, ["text"])
    async def blueprint_add(self, text: str) -> str:
        if not self.data or not self.data.get("source"):
            await self.blueprint_start("")
        cur = self.data.get("source") or empty_source(self._direction())
        new = None
        brain = self.ctx.brain
        if brain is not None:
            try:
                reply = await asyncio.wait_for(brain.complete(
                    f"Current diagram (data):\n{cur}\n\nSpoken sentence (data): {text.strip()[:500]}",
                    system=SYSTEM), 40)
                new = clean_mermaid(reply)
            except Exception:  # noqa: BLE001 - fall back to the simple rule
                new = None
        if new is None:
            new = apply_rule(cur, text)
        if new is None:
            return ("I couldn't turn that into the diagram, so I kept it as it was. Try something like: "
                    "the app connects to the database.")
        if new.strip() == cur.strip():
            return "That's already on the blueprint."
        self._push()
        self.data["source"] = new
        self._save_state()
        return f"Added. The blueprint has {count_nodes(new)} boxes."

    @tool("blueprint_undo", "Undo the last change to the blueprint diagram.")
    async def blueprint_undo(self) -> str:
        hist = self.data.get("history", [])
        if not hist:
            return "There's nothing to undo on the blueprint."
        last = hist.pop()
        self.data["title"], self.data["source"] = last.get("title", ""), last.get("source", "")
        self._save_state()
        return "Undone."

    @tool("blueprint_save", "Save the blueprint diagram as a Mermaid file and a Markdown file.")
    async def blueprint_save(self) -> str:
        src = self.data.get("source", "")
        if src.strip().count("\n") < 1:
            return "The blueprint is empty, so there's nothing to save yet."
        folder = Path(os.path.expanduser(str(self.ctx.settings.get("blueprint", "folder")))).resolve()
        title = self.data.get("title") or "Blueprint"
        stem = f"{_page_open.slug(title)}-{time.strftime('%Y%m%d-%H%M')}"

        async def write() -> Path:
            folder.mkdir(parents=True, exist_ok=True)
            (folder / f"{stem}.mmd").write_text(src, encoding="utf-8")
            (folder / f"{stem}.md").write_text(markdown(title, src, time.strftime("%d %B %Y at %H:%M")),
                                               encoding="utf-8")
            return folder

        if _page_open.inside_home(folder):
            await write()
        else:
            ran, _ = await self.ctx.guard.run(
                Action("write_file_outside_home", f"Save the blueprint to {folder}", {"folder": str(folder)}), write)
            if not ran:
                return "Okay, I didn't save it."
        self.ctx.activity.record("blueprint", f"Saved blueprint {title}")
        return f"Saved {title} to {folder.name} as {stem}."

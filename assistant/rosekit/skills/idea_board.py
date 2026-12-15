"""Idea board: a live mind map you build by voice.

"Rose, add an idea: offline speech model, under Rose", "link offline speech
with the redaction pipeline", "remove the old logo idea", "show my idea
board". The board is a radial mind map on a local page; ideas live in
ideas.json in Rose's data folder. Clearing the board keeps a backup.
"""

from __future__ import annotations

import time
from typing import Any

from ..core.pages import POLL_SCRIPT, get_pages
from ..core.paths import data_dir
from ..core.skills import Skill
from ..core.textio import JsonFile
from ..core.tools import tool
from . import _idea_tree as T
from . import _page_open

PAGE = "ideas"

_HTML = r"""<!doctype html>
<html><head><meta charset="utf-8"><title>Rose idea board</title>
<style>
html,body{margin:0;height:100%;background:#0c0f17;color:#e9edf5;font-family:system-ui,sans-serif;overflow:hidden}
#top{position:fixed;left:18px;top:12px;font-size:13px;letter-spacing:.15em;text-transform:uppercase;opacity:.8}
svg{width:100vw;height:100vh;display:block}
.lbl{font-size:13px;fill:#e9edf5;paint-order:stroke;stroke:#0c0f17;stroke-width:4px}
.root{font-size:17px;font-weight:600}
</style></head><body>
<div id="top">Idea board <span id="count"></span></div>
<svg id="s" xmlns="http://www.w3.org/2000/svg"></svg>
__POLL__
<script>
const NS = 'http://www.w3.org/2000/svg', svg = document.getElementById('s');
const HUES = [195, 330, 45, 140, 265, 15, 95, 220, 300, 170];
let rev = null;
function el(tag, attrs, parent){ const e = document.createElementNS(NS, tag);
  for (const k in attrs) e.setAttribute(k, attrs[k]); (parent || svg).appendChild(e); return e; }
function color(n, light){ if (n.branch < 0) return '#ffffff';
  return 'hsl(' + HUES[n.branch % HUES.length] + ',80%,' + (light ? 70 : 58) + '%)'; }
function draw(s){
  if (s.rev === rev) return; rev = s.rev;
  const L = s.layout || {nodes:[], edges:[], links:[]};
  document.getElementById('count').textContent = '  ' + Math.max(0, L.nodes.length - 1) + ' ideas';
  while (svg.firstChild) svg.removeChild(svg.firstChild);
  const pos = {}; let minX = -200, maxX = 200, minY = -150, maxY = 150;
  for (const n of L.nodes){ pos[n.id] = n; minX = Math.min(minX, n.x - 120); maxX = Math.max(maxX, n.x + 120);
    minY = Math.min(minY, n.y - 50); maxY = Math.max(maxY, n.y + 50); }
  svg.setAttribute('viewBox', [minX, minY, maxX - minX, maxY - minY].join(' '));
  for (const [a, b] of L.edges){ const p = pos[a], c = pos[b]; if (!p || !c) continue;
    const mx = (p.x + c.x) / 2 * 0.9, my = (p.y + c.y) / 2 * 0.9;
    el('path', {d:'M' + p.x + ',' + p.y + ' Q' + mx + ',' + my + ' ' + c.x + ',' + c.y, fill:'none',
      stroke:color(c), 'stroke-width': Math.max(1.2, 4 - c.depth), 'stroke-opacity':0.75}); }
  for (const [a, b] of L.links){ const p = pos[a], c = pos[b]; if (!p || !c) continue;
    el('line', {x1:p.x, y1:p.y, x2:c.x, y2:c.y, stroke:'#ffd166', 'stroke-width':1.5, 'stroke-dasharray':'6 5',
      'stroke-opacity':0.85}); }
  for (const n of L.nodes){
    const r = n.depth === 0 ? 30 : Math.max(6, 14 - n.depth * 3);
    el('circle', {cx:n.x, cy:n.y, r:r, fill: n.depth === 0 ? '#1d2433' : color(n), stroke:color(n, true),
      'stroke-width':2});
    const t = el('text', {x:n.x, y: n.depth === 0 ? n.y + 50 : n.y + r + 16, 'text-anchor':'middle',
      class: n.depth === 0 ? 'lbl root' : 'lbl'});
    t.textContent = n.text.length > 40 ? n.text.slice(0, 38) + '...' : n.text;
  }
}
rosePoll('ideas', draw, 1000);
</script></body></html>
"""
HTML = _HTML.replace("__POLL__", POLL_SCRIPT)


def ideas_file() -> JsonFile:
    return JsonFile(data_dir() / "ideas.json", T.new_tree())


def load_tree() -> T.Tree:
    tree = ideas_file().load()
    return tree if T.valid(tree) else T.new_tree()


class IdeaBoard(Skill):
    name = "idea_board"
    description = "A live mind map of the owner's ideas, built by voice."

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.file = ideas_file()
        self.tree: T.Tree = T.new_tree()
        self.shown = False

    async def start(self) -> None:
        self.tree = load_tree()
        self._publish()

    def _publish(self) -> None:
        pages = get_pages(self.ctx)
        if PAGE not in pages.pages:
            pages.add(PAGE, HTML, "Idea board")
        st: dict[str, Any] = pages.state(PAGE)
        st.update(layout=T.radial_layout(self.tree), rev=st.get("rev", 0) + 1)

    def _save(self) -> None:
        self.file.save(self.tree)
        self._publish()
        self.ctx.bus.emit_soon("ideas.changed", source=self.name)

    def _backup(self) -> None:
        """Keep a copy of the board as it is now (before a clear or a removal)."""
        stamp = time.strftime("%Y%m%d-%H%M%S")
        backup, n = data_dir() / f"ideas.backup-{stamp}.json", 1
        while backup.exists():
            n += 1
            backup = data_dir() / f"ideas.backup-{stamp}-{n}.json"
        JsonFile(backup, {}).save(self.tree)

    def _show_once(self) -> str:
        if self.shown:
            return ""
        self.shown = _page_open.open_page(self.ctx, PAGE)
        return ""

    @tool("idea_add", "Add an idea to the owner's idea board (mind map), optionally under an existing idea or "
          "topic.", {"idea": {"type": "string"},
                     "under": {"type": "string", "description": "Optional parent idea or topic it belongs under."}},
          ["idea"])
    async def idea_add(self, idea: str, under: str = "") -> str:
        try:
            res = T.add(self.tree, idea, under)
        except ValueError:
            return "What's the idea?"
        if res["duplicate"]:
            return "That idea is already on the board."
        self._save()
        self._show_once()
        text = self.tree["nodes"][res["id"]]["text"]
        if res["parent"] == T.ROOT:
            return f"Added {text} to the board."
        if res["new_parent"]:
            return f"Added {text} under a new branch, {res['parent_text']}."
        return f"Added {text} under {res['parent_text']}."

    @tool("idea_remove", "Remove an idea (and the ideas under it) from the idea board. Needs the idea's exact "
          "name; it can be undone.", {"idea": {"type": "string"}}, ["idea"])
    async def idea_remove(self, idea: str) -> str:
        target = T.removal_target(self.tree, idea)
        if target is None:
            near = T.find(self.tree, idea, include_root=False)
            if near is not None:
                return (f"I didn't remove anything. Did you mean {self.tree['nodes'][near]['text']}? "
                        "Say its exact name to remove it.")
            return f"I couldn't find an idea called {idea} on the board."
        nid, exact = target
        node_text = self.tree["nodes"][nid]["text"]
        under = len(T.subtree(self.tree, nid)) - 1
        if not exact and under:
            return (f"The closest idea is {node_text}, with {under} idea{'s' if under != 1 else ''} under it. "
                    "Say its exact name if you want it removed.")
        self._backup()
        text, count, removed = T.remove_id(self.tree, nid)
        self._save()

        async def revert() -> str:
            T.restore(self.tree, removed)
            self._save()
            return f"Put {text} back on the board."

        self.ctx.undo.push(f"removing {text} from the idea board", revert)
        return f"Removed {text}." if count == 1 else f"Removed {text} and the {count - 1} ideas under it."

    @tool("idea_link", "Link two ideas on the idea board that are related across branches.",
          {"a": {"type": "string"}, "b": {"type": "string"}}, ["a", "b"])
    async def idea_link(self, a: str, b: str) -> str:
        res = T.link(self.tree, a, b)
        if res is None:
            return "I couldn't find both of those ideas on the board."
        self._save()
        return f"Linked {res[0]} with {res[1]}."

    @tool("idea_board_show", "Show the idea board (mind map) on screen.")
    async def idea_board_show(self) -> str:
        self._publish()
        self.shown = _page_open.open_page(self.ctx, PAGE)
        n = T.size(self.tree)
        where = "" if self.shown else f" It's at {get_pages(self.ctx).url(PAGE)}."
        if not n:
            return "Your idea board is empty. Say add an idea." + where
        return f"Here's your idea board, {n} idea{'s' if n != 1 else ''}." + where

    @tool("idea_board_clear", "Clear the whole idea board. A backup copy is kept in Rose's data folder.")
    async def idea_board_clear(self) -> str:
        n = T.size(self.tree)
        if not n:
            return "The idea board is already empty."
        self._backup()
        self.tree = T.new_tree(self.tree["nodes"][T.ROOT].get("text", "Ideas"))
        self._save()
        return f"Cleared {n} ideas. I kept a backup copy."

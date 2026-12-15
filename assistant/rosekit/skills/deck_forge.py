"""Deck forge: "make a pitch deck: we help students find hackathon teams...".

The spoken outline becomes slides. With the AI brain, the outline is turned
into JSON slides (title, bullets, speaker notes) and checked by a pure
validator; without it, each sentence becomes a slide. The deck is written as
PowerPoint when python-pptx is installed, otherwise as one self-contained
HTML file you move through with the arrow keys. Saved in
~/Documents/Rose/decks and opened.
"""

from __future__ import annotations

import asyncio
import html
import json
import re
from pathlib import Path
from typing import Any

from ..core.guard import Action
from ..core.skills import Skill
from ..core.tools import tool
from ._l_files import dated_path, expand, inside_home, open_file, slugify

MAX_SLIDES = 30
MAX_BULLETS = 8

SYSTEM = (
    "You turn a spoken outline into presentation slides. Reply with JSON only: a list of objects "
    '{"title": str, "bullets": [str], "notes": str}. Short titles (under 8 words), 2 to 5 crisp bullets '
    "per slide (under 15 words each), and one or two sentences of speaker notes. English only. "
    "Do not add a separate title slide; it is added for you. Use only what the outline says, plus "
    "obvious structure (problem, solution, how it works, market, team, ask) when it is a pitch."
)


# -- pure parts ---------------------------------------------------------------------------------
def _clean(text: Any, limit: int) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()[:limit]


def parse_slides(raw: str) -> list[dict[str, Any]] | None:
    """Validate the brain's JSON slides. None when it isn't usable."""
    if not raw:
        return None
    text = raw.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE)
    start, end = text.find("["), text.rfind("]")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return None
    if not isinstance(data, list):
        return None
    slides = []
    for item in data:
        if not isinstance(item, dict):
            continue
        title = _clean(item.get("title"), 120)
        bullets_raw = item.get("bullets") or []
        if isinstance(bullets_raw, str):
            bullets_raw = [bullets_raw]
        if not isinstance(bullets_raw, list):
            bullets_raw = []
        bullets = [b for b in (_clean(x, 200) for x in bullets_raw if isinstance(x, (str, int, float))) if b]
        notes = _clean(item.get("notes"), 1200)
        if not title and not bullets:
            continue
        slides.append({"title": title or bullets[0][:60], "bullets": bullets[:MAX_BULLETS], "notes": notes})
        if len(slides) >= MAX_SLIDES:
            break
    return slides or None


def _split_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+|\n+|;\s+", text)
    return [p.strip(" .-*\t") for p in parts if p and p.strip(" .-*\t")]


def outline_to_slides(outline: str) -> list[dict[str, Any]]:
    """No brain: each sentence (or line) of the outline becomes one slide."""
    slides = []
    for sentence in _split_sentences(outline):
        if ":" in sentence and sentence.index(":") < 60:
            head, rest = sentence.split(":", 1)
            title = head.strip()
            bullets = [b.strip() for b in re.split(r",\s*|\s+and\s+", rest) if b.strip()]
        else:
            words = sentence.split()
            title = " ".join(words[:6]) + ("..." if len(words) > 6 else "")
            clauses = [c.strip() for c in re.split(r",\s*", sentence) if c.strip()]
            bullets = clauses if len(clauses) > 1 else [sentence]
        title = title[:1].upper() + title[1:]
        slides.append({"title": _clean(title, 120), "bullets": [_clean(b, 200) for b in bullets[:MAX_BULLETS]],
                       "notes": _clean(sentence, 1200)})
        if len(slides) >= MAX_SLIDES:
            break
    return slides


def guess_title(outline: str) -> str:
    first = _split_sentences(outline)[:1]
    if not first:
        return "Untitled deck"
    words = first[0].split()
    return " ".join(words[:6]).strip(",:;") or "Untitled deck"


def deck_html(title: str, slides: list[dict[str, Any]], subtitle: str = "") -> str:
    """A self-contained dark HTML slide deck. Arrow keys (or click) move; N shows notes."""
    e = html.escape
    sections = [f'<section class="slide title-slide"><h1>{e(title)}</h1>'
                f'<p class="sub">{e(subtitle)}</p><aside class="notes"></aside></section>']
    for s in slides:
        items = "".join(f"<li>{e(b)}</li>" for b in s.get("bullets", []))
        sections.append(f'<section class="slide"><h2>{e(s.get("title", ""))}</h2><ul>{items}</ul>'
                        f'<aside class="notes">{e(s.get("notes", ""))}</aside></section>')
    body = "\n".join(sections)
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(title)}</title>
<style>
html,body{{margin:0;height:100%;background:#0e1016;color:#e8eaf0;font-family:system-ui,-apple-system,"Segoe UI",sans-serif}}
.slide{{display:none;box-sizing:border-box;height:100vh;padding:8vh 9vw;flex-direction:column;justify-content:center}}
.slide.on{{display:flex}}
h1{{font-size:6vh;margin:0 0 2vh;color:#ff6b8a}}h2{{font-size:5vh;margin:0 0 4vh;color:#ff6b8a}}
.sub{{font-size:2.6vh;color:#9aa0b4}}ul{{font-size:3.2vh;line-height:1.6;margin:0;padding-left:1.2em}}
li{{margin-bottom:1.2vh}}.notes{{display:none;position:fixed;left:0;right:0;bottom:0;padding:2vh 9vw;
background:#1a1d27;color:#c7cbe0;font-size:2.2vh}}body.shownotes .slide.on .notes{{display:block}}
#count{{position:fixed;right:2vw;bottom:2vh;color:#5d6378;font-size:1.8vh}}
</style></head><body>
{body}
<div id="count"></div>
<script>
(function(){{var s=document.querySelectorAll('.slide'),i=0,c=document.getElementById('count');
function show(n){{i=Math.max(0,Math.min(s.length-1,n));for(var k=0;k<s.length;k++)s[k].classList.toggle('on',k===i);
c.textContent=(i+1)+' / '+s.length;}}
document.addEventListener('keydown',function(ev){{
if(ev.key==='ArrowRight'||ev.key==='PageDown'||ev.key===' ')show(i+1);
else if(ev.key==='ArrowLeft'||ev.key==='PageUp')show(i-1);
else if(ev.key==='Home')show(0);else if(ev.key==='End')show(s.length-1);
else if(ev.key==='n'||ev.key==='N')document.body.classList.toggle('shownotes');}});
document.addEventListener('click',function(){{show(i+1);}});show(0);}})();
</script></body></html>
"""


def write_pptx(path: Path, title: str, slides: list[dict[str, Any]], subtitle: str = "") -> None:
    """Write a dark PowerPoint deck. Raises ImportError without python-pptx."""
    from pptx import Presentation  # noqa: PLC0415
    from pptx.dml.color import RGBColor  # noqa: PLC0415
    from pptx.util import Inches, Pt  # noqa: PLC0415

    bg, fg, accent = RGBColor(0x0E, 0x10, 0x16), RGBColor(0xE8, 0xEA, 0xF0), RGBColor(0xFF, 0x6B, 0x8A)
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)

    def paint(slide, notes: str) -> None:  # noqa: ANN001
        fill = slide.background.fill
        fill.solid()
        fill.fore_color.rgb = bg
        for shape in slide.shapes:
            if not shape.has_text_frame:
                continue
            for para in shape.text_frame.paragraphs:
                for run in para.runs:
                    run.font.color.rgb = fg
        if notes:
            slide.notes_slide.notes_text_frame.text = notes

    first = prs.slides.add_slide(prs.slide_layouts[0])
    first.shapes.title.text = title
    if len(first.placeholders) > 1:
        first.placeholders[1].text = subtitle
    paint(first, "")
    for run in first.shapes.title.text_frame.paragraphs[0].runs:
        run.font.color.rgb = accent
    for s in slides:
        slide = prs.slides.add_slide(prs.slide_layouts[1])
        slide.shapes.title.text = s.get("title", "")
        body = slide.placeholders[1].text_frame
        body.clear()
        for n, bullet in enumerate(s.get("bullets", [])):
            para = body.paragraphs[0] if n == 0 else body.add_paragraph()
            para.text = bullet
            para.font.size = Pt(24)
        paint(slide, s.get("notes", ""))
        for run in slide.shapes.title.text_frame.paragraphs[0].runs:
            run.font.color.rgb = accent
    prs.save(str(path))


# -- the skill ----------------------------------------------------------------------------------
class DeckForge(Skill):
    name = "deck_forge"

    async def _slides(self, outline: str) -> tuple[list[dict[str, Any]], bool]:
        brain = self.ctx.brain
        if brain is not None:
            try:
                raw = await brain.complete(f"Outline:\n{outline}", system=SYSTEM)
                slides = parse_slides(raw)
                if slides:
                    return slides, True
            except Exception:  # noqa: BLE001 - fall back to the plain split
                pass
        return outline_to_slides(outline), False

    @tool("make_deck", "Turn a spoken outline into a slide deck file (PowerPoint or HTML) and open it.",
          {"outline": {"type": "string", "description": "What the deck should say, in the owner's words."},
           "title": {"type": "string", "description": "Deck title (optional)."}}, ["outline"])
    async def make_deck(self, outline: str, title: str = "") -> str:
        outline = (outline or "").strip()
        if not outline:
            return "Tell me what the deck should say and I'll build it."
        title = (title or "").strip() or guess_title(outline)
        slides, _ = await self._slides(outline)
        if not slides:
            return "I couldn't find anything to put on slides in that."
        folder = expand(self.ctx.settings.get("decks", "folder"))
        fmt = str(self.ctx.settings.get("decks", "format") or "auto").lower()
        owner = self.ctx.owner
        note = ""
        path = None

        async def write() -> Path:
            nonlocal note, path
            folder.mkdir(parents=True, exist_ok=True)
            if fmt in ("auto", "pptx"):
                target = dated_path(folder, slugify(title, "deck"), "pptx")
                try:
                    await asyncio.to_thread(write_pptx, target, title, slides, owner)
                    path = target
                    return target
                except ImportError:
                    if fmt == "pptx":
                        note = " I made an HTML deck because python-pptx isn't installed: pip install python-pptx."
            target = dated_path(folder, slugify(title, "deck"), "html")
            target.write_text(deck_html(title, slides, owner), encoding="utf-8")
            path = target
            return target

        if inside_home(folder):
            await write()
        else:
            ran, _ = await self.ctx.guard.run(
                Action("write_file_outside_home", f"Save a slide deck in {folder}", {"folder": str(folder)}), write)
            if not ran:
                return "Not done: you didn't allow saving outside your home folder."
        assert path is not None
        self.ctx.activity.record("deck", f"Made a {len(slides) + 1} slide deck: {path}")
        opened = self.ctx.settings.get("decks", "open_after") and open_file(path)
        kind = "PowerPoint" if path.suffix == ".pptx" else "HTML"
        where = "It's open now." if opened else f"It's saved as {path.name}."
        extra = " Use the arrow keys to move between slides." if path.suffix == ".html" and opened else ""
        return f"Your {kind} deck has {len(slides) + 1} slides, including the title. {where}{extra}{note}"

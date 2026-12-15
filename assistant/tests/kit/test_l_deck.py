"""Deck forge: slide validation, the no-brain split, the HTML deck and the tool."""

from __future__ import annotations

import json
import sys

import pytest

from rosekit.core.context import Context
from rosekit.core.settings import Settings
from rosekit.skills import deck_forge
from rosekit.skills._l_files import dated_path, inside_home, slugify
from rosekit.skills.deck_forge import (
    DeckForge,
    deck_html,
    guess_title,
    outline_to_slides,
    parse_slides,
)
from conftest import FakeBrain


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    opened = []
    monkeypatch.setattr(deck_forge, "open_file", lambda p: opened.append(p) or True)
    return h, opened


def test_parse_slides_accepts_fenced_json_and_cleans():
    raw = "```json\n" + json.dumps([
        {"title": "Problem", "bullets": ["Teams are hard to find", "  spaces   squashed "], "notes": "Say it."},
        {"title": "", "bullets": []},
        "junk",
        {"title": "Ask", "bullets": "One bullet as text", "notes": None},
    ]) + "\n```"
    slides = parse_slides(raw)
    assert [s["title"] for s in slides] == ["Problem", "Ask"]
    assert slides[0]["bullets"][1] == "spaces squashed"
    assert slides[1]["bullets"] == ["One bullet as text"]
    assert slides[1]["notes"] == ""


@pytest.mark.parametrize("raw", ["", "not json", "{\"title\": \"x\"}", "[]", "[1, 2]"])
def test_parse_slides_rejects_bad(raw):
    assert parse_slides(raw) is None


def test_parse_slides_caps_counts():
    raw = json.dumps([{"title": f"S{i}", "bullets": [str(b) for b in range(20)]} for i in range(50)])
    slides = parse_slides(raw)
    assert len(slides) == deck_forge.MAX_SLIDES
    assert len(slides[0]["bullets"]) == deck_forge.MAX_BULLETS


def test_outline_split_without_brain():
    slides = outline_to_slides("Problem: students can't find teammates, deadlines slip. "
                               "We match people by skills and time zones. Ask: 10 pilot colleges.")
    assert len(slides) == 3
    assert slides[0]["title"] == "Problem"
    assert slides[0]["bullets"] == ["students can't find teammates", "deadlines slip"]
    assert slides[2]["bullets"] == ["10 pilot colleges"]
    assert guess_title("Rose deck for judges. More.") == "Rose deck for judges"


def test_html_deck_escapes_and_navigates():
    page = deck_html("A <b>deck</b>", [{"title": "<script>x</script>", "bullets": ["a & b"], "notes": "n"}])
    assert "<script>x</script>" not in page
    assert "&lt;script&gt;" in page and "a &amp; b" in page
    assert "ArrowRight" in page and "ArrowLeft" in page
    assert page.count('class="slide') == 2
    assert "http" not in page  # fully self-contained


def test_file_helpers(tmp_path):
    assert slugify("My Big Pitch!! 2027") == "my-big-pitch-2027"
    assert slugify("!!!") == "untitled"
    p1 = dated_path(tmp_path, "x", "html")
    p1.write_text("1")
    assert dated_path(tmp_path, "x", "html").name.endswith("-2.html")
    assert inside_home(tmp_path / "a", home=tmp_path)
    assert not inside_home(tmp_path.parent, home=tmp_path)


async def test_make_deck_with_brain_writes_html(home, monkeypatch):
    h, opened = home
    monkeypatch.setitem(sys.modules, "pptx", None)  # python-pptx not installed
    ctx = Context(settings=Settings.load())
    ctx.brain = FakeBrain(reply=json.dumps([{"title": "Why", "bullets": ["a"], "notes": "x"},
                                            {"title": "How", "bullets": ["b"], "notes": "y"}]))
    reply = await DeckForge(ctx).make_deck("why and how", "Rose pitch")
    assert "3 slides" in reply and "HTML" in reply
    files = list((h / "Documents" / "Rose" / "decks").glob("rose-pitch-*.html"))
    assert len(files) == 1 and opened == files
    assert "Why" in files[0].read_text()
    assert ctx.brain.prompts and "why and how" in ctx.brain.prompts[0]


async def test_make_deck_without_brain_and_pptx_asked(home, monkeypatch):
    monkeypatch.setitem(sys.modules, "pptx", None)
    ctx = Context(settings=Settings.load())
    ctx.settings.values["decks"]["format"] = "pptx"
    reply = await DeckForge(ctx).make_deck("One thing. Another thing.")
    assert "3 slides" in reply
    assert "pip install python-pptx" in reply


async def test_make_deck_empty():
    ctx = Context(settings=Settings.load())
    assert "Tell me" in await DeckForge(ctx).make_deck("   ")

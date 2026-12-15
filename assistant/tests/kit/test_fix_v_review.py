"""Fixer V: regressions for the 0.3.1 review, round 3 (per-call raw turn, OCR prefer_vision,
'tonight at 8', 'previous week' / 'last 2 months')."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from conftest import FakeBrain, FakeDesktop

from rosekit.brain.base import Brain, Conversation, RawTurn, TextChunk, ToolCall
from rosekit.core.activity import ActivityLog
from rosekit.core.context import Context
from rosekit.core.guard import Guard
from rosekit.core.settings import Settings
from rosekit.core.tools import Tool, ToolBox
from rosekit.skills import _metrics as m
from rosekit.skills import _ocr
from rosekit.skills.calendar_voice import parse_start, split_day
from rosekit.skills.translator_lens import TranslatorLens


# 1. The raw model turn is per call, not a shared attribute ----------------------------------
class RawBrain(Brain):
    """Ends each turn with a RawTurn, and also sets a shared last_raw like the old code did."""

    name = "raw"

    def __init__(self) -> None:
        self.n = 0
        self.last_raw = None

    async def stream(self, system, history, tools):  # noqa: ANN001, ANN201
        self.n += 1
        label = f"turn{self.n}"
        self.last_raw = None
        if tools and self.n == 1:
            yield TextChunk("Opening it now. ")
            yield ToolCall("open_app", {"name": "Spotify"}, id="c1")
            raw = {"label": label, "parts": ["text", "function_call"]}
        else:
            yield TextChunk("Done.")
            raw = {"label": label, "parts": ["text"]}
        await asyncio.sleep(0)
        self.last_raw = raw
        yield RawTurn(raw)


async def test_raw_turn_survives_complete_during_speech():
    brain = RawBrain()
    box = ToolBox(Guard(ActivityLog()))

    async def open_app(name):
        return f"Opened {name}."

    box.add(Tool("open_app", "Open an app", open_app,
                 {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}))

    async def speak(sentence):
        # SpeechOut.say -> ensure_english -> translate -> brain.complete, mid-turn.
        await brain.complete("translate: " + sentence)

    conv = Conversation(brain, box, "sys")
    await conv.ask("open spotify", speak)
    assistants = [msg for msg in conv.history if msg.role == "assistant"]
    assert assistants[0].tool_calls and assistants[0].raw["parts"] == ["text", "function_call"]
    assert assistants[0].raw["label"] == "turn1"
    assert all("function_call" not in (a.raw or {}).get("parts", []) for a in assistants[1:])


async def test_brain_without_raw_turn_still_works():
    brain = FakeBrain(turns=[["Hi there."]])
    conv = Conversation(brain, ToolBox(Guard(ActivityLog())), "sys")
    assert await conv.ask("hello") == "Hi there."
    assert conv.history[-1].raw is None


async def test_complete_ignores_raw_turn():
    assert await RawBrain().complete("hi") == "Done."


# 2. OCR honours prefer_vision ------------------------------------------------------------------
def _ocr_setup(monkeypatch, tess, vision):
    sent = []

    async def fake_vision(ctx, path):
        sent.append(path)
        return vision

    monkeypatch.setattr(_ocr, "_vision", fake_vision)
    monkeypatch.setattr(_ocr, "_tesseract", lambda path, lang="eng": tess)
    return sent


async def test_ocr_prefer_vision_goes_to_vision_first(monkeypatch, tmp_path):
    img = tmp_path / "s.png"
    img.write_bytes(b"x")
    sent = _ocr_setup(monkeypatch, "garbled eng", "東京駅はこちら")
    assert await _ocr.read_text(None, img, prefer_vision=True) == ("東京駅はこちら", "vision")
    assert len(sent) == 1
    # Vision can't answer or finds nothing: local Tesseract is the fallback.
    _ocr_setup(monkeypatch, "local words", None)
    assert await _ocr.read_text(None, img, prefer_vision=True) == ("local words", "tesseract")
    _ocr_setup(monkeypatch, "local words", "NO_TEXT")
    assert await _ocr.read_text(None, img, prefer_vision=True) == ("local words", "tesseract")
    _ocr_setup(monkeypatch, None, None)
    with pytest.raises(_ocr.OcrError):
        await _ocr.read_text(None, img, prefer_vision=True)


async def test_ocr_screen_reading_stays_local(monkeypatch, tmp_path):
    img = tmp_path / "s.png"
    img.write_bytes(b"x")
    sent = _ocr_setup(monkeypatch, "hello world", "cloud")
    assert await _ocr.read_text(None, img) == ("hello world", "tesseract")
    sent = _ocr_setup(monkeypatch, "  \n", "cloud")
    assert await _ocr.read_text(None, img) == ("", "tesseract")
    assert sent == []
    # Empty Tesseract result goes on to vision only when the caller allows it.
    assert await _ocr.read_text(None, img, allow_vision=True) == ("cloud", "vision")
    assert len(sent) == 1
    sent = _ocr_setup(monkeypatch, "hello", "cloud")
    assert await _ocr.read_text(None, img, allow_vision=True) == ("hello", "tesseract")
    assert sent == []


async def test_translator_reads_japanese_with_vision_when_tesseract_installed(monkeypatch):
    ctx = Context(settings=Settings.load(), desktop=FakeDesktop(), brain=FakeBrain(reply="Tokyo Station is here."))

    async def see(prompt, image, mime="image/png", system=""):
        return "東京駅はこちら"

    ctx.brain.see = see
    monkeypatch.setattr(_ocr, "_tesseract", lambda path, lang="eng": "")  # eng-only tesseract sees nothing

    async def shot(path: Path) -> Path:
        path.write_bytes(b"png")
        return path

    ctx.desktop.screenshot = shot
    ctx.extras["tk_call"] = lambda build: None
    assert ctx.settings.get("translator", "use_vision") is True
    reply = await TranslatorLens(ctx).translate_screen("full")
    assert "didn't find any text" not in reply
    assert "東京駅はこちら" in ctx.brain.prompts[-1]


# 3. 'tonight at 8' is 8 PM -----------------------------------------------------------------------
SUN = date(2026, 12, 13)


@pytest.mark.parametrize("words,when", [
    ("tonight at 8", datetime(2026, 12, 13, 20, 0)),
    ("this evening at 7:30", datetime(2026, 12, 13, 19, 30)),
    ("evening at 9", datetime(2026, 12, 13, 21, 0)),
    ("this afternoon at 3", datetime(2026, 12, 13, 15, 0)),
    ("tomorrow evening at 8", datetime(2026, 12, 14, 20, 0)),
    ("friday afternoon at 2", datetime(2026, 12, 18, 14, 0)),
    ("tonight at 9pm", datetime(2026, 12, 13, 21, 0)),
    ("tonight at 8am", datetime(2026, 12, 13, 8, 0)),  # said am: keep it
    ("tomorrow at 8", datetime(2026, 12, 14, 8, 0)),   # no evening word: unchanged
    ("friday at 6pm", datetime(2026, 12, 18, 18, 0)),
])
def test_evening_words_make_bare_hours_pm(words, when):
    assert parse_start(words, SUN) == when


def test_split_day_flag():
    assert split_day("tonight at 8", SUN) == (SUN, "at 8", True)
    assert split_day("friday at 6pm", SUN) == (date(2026, 12, 18), "at 6pm", False)


# 4. 'previous week' and 'last 2 months' ----------------------------------------------------------
NOW = datetime(2026, 12, 17, 15, 0)  # a Thursday


@pytest.mark.parametrize("phrase,start,label", [
    ("previous week", NOW - timedelta(weeks=1), "the last week"),
    ("previous month", NOW - timedelta(days=30), "the last month"),
    ("previous day", NOW - timedelta(days=1), "the last day"),
    ("last 2 months", NOW - timedelta(days=60), "the last 2 months"),
    ("past three months", NOW - timedelta(days=90), "the last 3 months"),
    ("last month", NOW - timedelta(days=30), "the last month"),
    ("this month", datetime(2026, 12, 1), "this month"),
])
def test_parse_period_previous_and_months(phrase, start, label):
    s, e, lab = m.parse_period(phrase, NOW)
    assert (s, e, lab) == (start, NOW, label)

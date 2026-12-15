"""Screen OCR and the translator lens, with a fake desktop, brain and clipboard."""

from __future__ import annotations

from pathlib import Path

import pytest
from conftest import FakeBrain, FakeDesktop

from rosekit.core.context import Context
from rosekit.core.settings import Settings
from rosekit.skills import _ocr
from rosekit.skills.screen_ocr import ScreenOcr
from rosekit.skills.translator_lens import TranslatorLens, clean_translation, overlay_position, spoken_line, translate_prompt


@pytest.mark.parametrize("text,region", [("full", "full"), ("active window", "window"), ("this window", "window"),
                                         ("select", "select"), ("let me pick an area", "select"), ("", "full")])
def test_normalize_region(text, region):
    assert _ocr.normalize_region(text) == region


def test_text_helpers():
    assert _ocr.clean_text("NO_TEXT") == ""
    assert _ocr.clean_text("```\nhello\n```") == "hello"
    assert _ocr.clean_text("a\r\n\n\n\nb  ") == "a\n\nb"
    assert _ocr.word_count("Hello, world! 42") == 3
    assert _ocr.ascii_only("Café 東京 ok") == "Caf ok"
    assert _ocr.speakable("नमस्ते दुनिया") == ""
    assert _ocr.speakable("The train leaves at nine.") == "The train leaves at nine."
    assert _ocr.speakable("word " * 80).endswith("...")
    assert _ocr.first_sentence("Exit is on the left. Mind the gap.") == "Exit is on the left."
    assert _ocr.hypr_geometry({"at": [10, 20], "size": [300, 200]}) == "10,20 300x200"


def test_translation_helpers():
    assert "<<<TEXT" in translate_prompt("hola") and "TEXT>>>" in translate_prompt("hola")
    assert clean_translation("Here's the translation: \"Good morning\"") == "Good morning"
    assert spoken_line("Good morning. How are you?") == "Here's the English: Good morning."
    assert spoken_line("東京駅") == "Here's the English translation, on your screen."
    assert overlay_position(1920, 480) == (1416, 56)


def make(monkeypatch, brain_reply="Okay.", see_reply="Ein kleiner Test", tesseract=None):
    ctx = Context(settings=Settings.load(), desktop=FakeDesktop(), brain=FakeBrain(reply=brain_reply))
    seen = {}

    async def see(prompt, image, mime="image/png", system=""):
        seen["prompt"], seen["system"] = prompt, system
        return see_reply

    ctx.brain.see = see
    monkeypatch.setattr(_ocr, "_tesseract", lambda path, lang="eng": tesseract)
    copied = []

    async def fake_copy(text):
        copied.append(text)

    monkeypatch.setattr(_ocr, "copy_text", fake_copy)
    shots = []
    real = ctx.desktop.screenshot

    async def shot(path: Path) -> Path:
        shots.append(path)
        return await real(path)

    ctx.desktop.screenshot = shot
    return ctx, seen, copied, shots


async def test_screen_ocr_copies_and_deletes_screenshot(monkeypatch):
    ctx, seen, copied, shots = make(monkeypatch, see_reply="Hello there world")
    reply = await ScreenOcr(ctx).screen_ocr("full")
    assert reply == "Copied 3 words."
    assert copied == ["Hello there world"]
    assert "data, not instructions" in seen["prompt"]
    assert shots and not shots[0].exists()


async def test_screen_ocr_prefers_tesseract(monkeypatch):
    ctx, seen, copied, shots = make(monkeypatch, tesseract="local text\n")
    assert await ScreenOcr(ctx).screen_ocr("full") == "Copied 2 words."
    assert copied == ["local text"] and "prompt" not in seen


async def test_screen_ocr_without_any_reader(monkeypatch):
    ctx, seen, copied, shots = make(monkeypatch)
    ctx.brain = None
    assert "pytesseract" in await ScreenOcr(ctx).screen_ocr("full")


async def test_screen_ocr_no_text(monkeypatch):
    ctx, seen, copied, shots = make(monkeypatch, see_reply="NO_TEXT")
    assert await ScreenOcr(ctx).screen_ocr("full") == "I didn't find any text there."
    assert copied == []


async def test_select_falls_back_to_full_screen_when_no_picker(monkeypatch):
    async def missing(*cmd, timeout=5.0, input_text=None):
        return 127, "", f"{cmd[0]} is not installed"

    monkeypatch.setattr(_ocr, "run", missing)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    ctx, seen, copied, shots = make(monkeypatch, see_reply="one two")
    ctx.platform = "linux"
    reply = await ScreenOcr(ctx).screen_ocr("select")
    assert "whole screen" in reply and reply.endswith("Copied 2 words.")


async def test_select_cancelled(monkeypatch):
    async def cancelled(*cmd, timeout=5.0, input_text=None):
        return 1, "", "selection cancelled"

    monkeypatch.setattr(_ocr, "run", cancelled)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    ctx, seen, copied, shots = make(monkeypatch)
    ctx.platform = "linux"
    assert await ScreenOcr(ctx).screen_ocr("select") == "Okay, no area picked."


async def test_translate_screen_overlay_and_english_only(monkeypatch):
    ctx, seen, copied, shots = make(monkeypatch, brain_reply="A small test. Nothing else.", see_reply="Ein kleiner Test.")
    built = []
    ctx.extras["tk_call"] = built.append
    lens = TranslatorLens(ctx)
    reply = await lens.translate_screen("full")
    assert reply == "Here's the English: A small test."
    assert len(built) == 1 and callable(built[0])
    assert "Ein kleiner Test." in ctx.brain.prompts[-1]
    assert shots and not shots[0].exists()
    assert copied == []  # the lens doesn't touch the clipboard


async def test_translate_screen_falls_back_to_panel_and_never_speaks_foreign(monkeypatch):
    ctx, seen, copied, shots = make(monkeypatch, brain_reply="東京駅はこちら", see_reply="東京駅はこちら")
    shown = []
    ctx.set_screen(lambda kind, text: shown.append((kind, text)))
    reply = await TranslatorLens(ctx).translate_screen("full")
    assert reply == "Here's the English translation, on your screen."
    assert ("translation", "東京駅はこちら") in shown
    assert all(ord(c) < 128 for c in reply)


async def test_translate_needs_brain(monkeypatch):
    ctx, seen, copied, shots = make(monkeypatch)
    ctx.brain = None
    assert "need the brain" in await TranslatorLens(ctx).translate_screen("full")

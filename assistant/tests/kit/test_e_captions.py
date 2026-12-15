"""Live captions: the pure helpers and the pipeline with fakes (no real audio or Whisper)."""

from __future__ import annotations

import asyncio

import numpy as np

from rosekit.core.context import Context
from rosekit.core.settings import Settings
from rosekit.skills import captions as cap
from rosekit.skills.captions import (
    CaptionOverlay,
    Captions,
    Chunker,
    LinuxMonitorSource,
    caption_text,
    chunk_seconds,
    is_quiet,
    monitor_source,
    parec_command,
    s16le_to_float,
    translate_model_name,
    whisper_options,
    wrap_caption,
)


def test_monitor_and_command():
    assert monitor_source("alsa_output.pci-0000.analog-stereo\n") == "alsa_output.pci-0000.analog-stereo.monitor"
    assert monitor_source("x.monitor") == "x.monitor"
    assert monitor_source("  ") == ""
    assert parec_command("s.monitor") == ["parec", "--device=s.monitor", "--format=s16le", "--rate=16000",
                                         "--channels=1"]


def test_s16le_conversion_keeps_odd_byte():
    raw = np.array([0, 16384, -32768], dtype="<i2").tobytes()
    samples, carry = s16le_to_float(raw[:5])
    assert carry == raw[4:5]
    assert np.allclose(samples, [0.0, 0.5])
    more, carry = s16le_to_float(raw[5:], carry)
    assert carry == b"" and np.allclose(more, [-1.0])


def test_chunker_and_seconds():
    ch = Chunker(seconds=3)
    assert ch.feed(np.zeros(20000, np.float32)) == []
    out = ch.feed(np.ones(30000, np.float32))
    assert len(out) == 1 and out[0].size == 48000
    assert ch.feed(np.zeros(0, np.float32)) == []
    assert chunk_seconds(10) == 5.0 and chunk_seconds(1) == 3.0 and chunk_seconds("x") == 4.0
    assert is_quiet(np.zeros(100, np.float32)) and not is_quiet(np.full(100, 0.1, np.float32))


def test_caption_text_filters():
    assert caption_text(" Thank you. ") == ""
    assert caption_text("...") == ""
    assert caption_text("We ship on   Friday.") == "We ship on Friday."
    assert caption_text("नमस्ते दोस्तों") == ""  # never shows non-English text
    assert caption_text("kya haal hai bhai, sab theek") == ""
    long = caption_text("word " * 100)
    assert long.startswith("...") and len(long) <= 165
    assert wrap_caption("a " * 100, width=20).count("\n") == 1


def test_whisper_options_and_model():
    assert whisper_options(True)["task"] == "translate" and "language" not in whisper_options(True)
    opts = whisper_options(False)
    assert opts["task"] == "transcribe" and opts["language"] == "en"
    assert translate_model_name("small.en") == "small"
    assert translate_model_name("distil-medium.en") == "medium"
    assert translate_model_name("") == "base"


async def test_linux_source_reports_missing_parec(monkeypatch):
    monkeypatch.setattr(cap.shutil, "which", lambda name: None)
    src = LinuxMonitorSource()
    try:
        await src.open()
    except cap.CaptionError as exc:
        assert "parec" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("expected CaptionError")


async def test_linux_source_finds_default_sink(monkeypatch):
    monkeypatch.setattr(cap.shutil, "which", lambda name: "/usr/bin/" + name)
    seen = {}

    async def fake_run(*cmd, timeout=5):  # noqa: ANN001, ANN202
        seen["run"] = cmd
        return 0, "my_sink\n", ""

    class FakeProc:
        returncode = None
        stdout = None

        def terminate(self):  # noqa: ANN201
            seen["terminated"] = True
            self.returncode = 0

        async def wait(self):  # noqa: ANN201
            return 0

    async def fake_exec(*cmd, **kw):  # noqa: ANN001, ANN202
        seen["exec"] = cmd
        return FakeProc()

    import rosekit.desktop.base as base

    monkeypatch.setattr(base, "run", fake_run)
    monkeypatch.setattr(cap.asyncio, "create_subprocess_exec", fake_exec)
    src = LinuxMonitorSource()
    await src.open()
    assert seen["run"] == ("pactl", "get-default-sink")
    assert "--device=my_sink.monitor" in seen["exec"]
    await src.close()
    assert seen["terminated"]


def test_overlay_falls_back_to_panel():
    ctx = Context(settings=Settings.load())
    shown = []
    ctx.set_screen(lambda kind, text: shown.append((kind, text)))
    ov = CaptionOverlay(ctx)
    assert not ov.uses_tk
    ov.open()
    ov.show("Hello there.")
    ov.close()
    assert shown == [("captions", "Hello there."), ("captions", "")]


def test_overlay_uses_tk_call():
    ctx = Context(settings=Settings.load())
    calls = []
    ctx.extras["tk_call"] = calls.append
    ov = CaptionOverlay(ctx)
    ov.open()
    ov.show("Hi.")
    ov.close()
    assert len(calls) == 3 and all(callable(c) for c in calls)
    calls[1](None)  # label not built yet: must not crash
    calls[2](None)


class FakeSource:
    def __init__(self, chunks: list[np.ndarray], hold: bool = True) -> None:
        self.chunks = list(chunks)
        self.hold = hold
        self.closed = False

    async def open(self) -> None:
        pass

    async def read(self):  # noqa: ANN201
        if self.chunks:
            await asyncio.sleep(0)
            return self.chunks.pop(0)
        if self.hold:
            await asyncio.sleep(3600)
        return None

    async def close(self) -> None:
        self.closed = True


class FakeSTT:
    def __init__(self, texts: list[str]) -> None:
        self.texts = list(texts)
        self.calls = 0

    async def transcribe(self, audio: np.ndarray) -> str:
        self.calls += 1
        return self.texts.pop(0) if self.texts else ""


async def test_pipeline_shows_captions_and_stops_cleanly(monkeypatch):
    ctx = Context(settings=Settings.load())
    ctx.settings.set("captions", "chunk_seconds", 3)
    shown, spoken = [], []
    ctx.set_screen(lambda kind, text: shown.append((kind, text)))

    async def speak(text: str) -> None:
        spoken.append(text)

    ctx.set_voice(speak)
    loud = np.full(48000, 0.1, np.float32)
    source = FakeSource([loud[:20000], loud[20000:], np.zeros(48000, np.float32), loud])
    stt = FakeSTT(["Hello everyone.", "Thank you."])
    skill = Captions(ctx)
    skill.make_source = lambda: source
    skill.make_stt = lambda: stt
    monkeypatch.setattr(cap.importlib.util, "find_spec", lambda name: object())
    reply = await skill.captions_on()
    assert "Captions are on" in reply and "panel" in reply
    for _ in range(50):
        await asyncio.sleep(0.01)
        if stt.calls >= 2:
            break
    assert ("captions", "Hello everyone.") in shown
    assert all(t != "Thank you." for _, t in shown)  # silence hallucination dropped
    assert await skill.captions_on() == "Captions are already on."
    assert await skill.captions_off() == "Captions are off."
    assert source.closed and not skill.running
    assert spoken == []  # captions are never spoken
    assert await skill.captions_off() == "Captions are already off."


async def test_pipeline_ends_when_capture_ends(monkeypatch):
    ctx = Context(settings=Settings.load())
    shown = []
    ctx.set_screen(lambda kind, text: shown.append((kind, text)))
    source = FakeSource([], hold=False)
    skill = Captions(ctx)
    skill.make_source = lambda: source
    skill.make_stt = lambda: FakeSTT([])
    monkeypatch.setattr(cap.importlib.util, "find_spec", lambda name: object())
    await skill.captions_on()
    await asyncio.sleep(0.05)
    assert not skill.running and source.closed
    assert any("capture ended" in t for _, t in shown)


async def test_missing_whisper_and_source_errors(monkeypatch):
    ctx = Context(settings=Settings.load())
    skill = Captions(ctx)
    monkeypatch.setattr(cap.importlib.util, "find_spec", lambda name: None)
    assert "pip install faster-whisper" in await skill.captions_on()

    class Broken(FakeSource):
        async def open(self) -> None:
            raise cap.CaptionError("I need parec for captions.")

    monkeypatch.setattr(cap.importlib.util, "find_spec", lambda name: object())
    skill.make_source = lambda: Broken([])
    assert await skill.captions_on() == "I need parec for captions."
    assert not skill.running


async def test_windows_source_without_soundcard(monkeypatch):
    import builtins

    real = builtins.__import__

    def no_soundcard(name, *a, **k):  # noqa: ANN001, ANN202
        if name == "soundcard":
            raise ImportError("no")
        return real(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", no_soundcard)
    try:
        await cap.WindowsLoopbackSource().open()
    except cap.CaptionError as exc:
        assert "pip install soundcard" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("expected CaptionError")


def test_stt_choice_follows_translate_setting():
    ctx = Context(settings=Settings.load())
    skill = Captions(ctx)
    assert isinstance(skill.make_stt(), cap.TranslatingWhisper)
    ctx.settings.set("captions", "translate", False)
    from rosekit.voice.stt import WhisperTranscriber

    stt = skill.make_stt()
    assert isinstance(stt, WhisperTranscriber) and stt.model_name.endswith(".en")
    shared = WhisperTranscriber("base.en")
    ctx.extras["voice_loop"] = type("L", (), {"stt": shared})()
    assert skill.make_stt() is shared  # reuses the loaded voice model

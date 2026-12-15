"""Fakes for the outside world, so Rose's logic can be tested anywhere."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from rosekit.brain.base import Brain, TextChunk, ToolCall
from rosekit.desktop.base import Desktop, Window


@pytest.fixture(autouse=True)
def private_dirs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("ROSE_KIT_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("ROSE_KIT_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    for k in ("GEMINI_API_KEY", "TELEGRAM_BOT_TOKEN", "INSTAGRAM_ACCESS_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    from rosekit.core import paths

    paths.ensure_dirs()
    return tmp_path


class FakeBrain(Brain):
    """Plays back scripted turns. Each turn is a list of str (spoken text) or
    ("tool", name, args) tuples."""

    name = "fake"

    def __init__(self, turns: list[list[Any]] | None = None, reply: str = "Okay.") -> None:
        self.turns = list(turns or [])
        self.reply = reply
        self.seen: list[Any] = []
        self.prompts: list[str] = []

    async def stream(self, system, history, tools):  # noqa: ANN001, ANN201
        self.seen.append([m.text for m in history])
        turn = self.turns.pop(0) if self.turns else [self.reply]
        for piece in turn:
            await asyncio.sleep(0)
            if isinstance(piece, tuple):
                yield ToolCall(piece[1], piece[2])
            else:
                yield TextChunk(piece)

    async def complete(self, prompt: str, system: str = "") -> str:
        self.prompts.append(prompt)
        return self.reply

    async def see(self, prompt: str, image: bytes, mime: str = "image/png", system: str = "") -> str:
        self.prompts.append(prompt)
        return "I see a terminal with an error."


class FakeDesktop(Desktop):
    def __init__(self) -> None:
        self.done: list[tuple[str, Any]] = []
        self.typed: list[str] = []
        self.front = Window(id="1", title="main.py - VS Code", app="code", pid=1)

    async def open_app(self, name: str) -> str:
        self.done.append(("open", name))
        return f"Opened {name}."

    async def close_window(self, name: str) -> str:
        self.done.append(("close", name))
        return f"Closed {name}."

    async def focus(self, name: str) -> str:
        self.done.append(("focus", name))
        return f"Switched to {name}."

    async def windows(self) -> list[Window]:
        return [self.front]

    async def active_window(self) -> Window | None:
        return self.front

    async def set_volume(self, level: int | None = None, change: int | None = None) -> str:
        if level is None and change is None:
            return await self.volume_now()  # a plain read, like the real desktops
        self.done.append(("volume", level, change))
        if level is not None:
            self.level = level
        return f"Volume {level}%."

    async def volume_now(self) -> str:
        return f"Volume {getattr(self, 'level', 50)}%."

    async def toggle_mute(self) -> str:
        return "Muted."

    async def set_brightness(self, level: int | None = None, change: int | None = None) -> str:
        if level is None and change is None:
            return "Brightness 70%."
        self.done.append(("brightness", level, change))
        return f"Brightness {level}."

    async def media(self, action: str) -> str:
        self.done.append(("media", action))
        return "Okay."

    async def screenshot(self, path: Path) -> Path:
        path.write_bytes(b"\x89PNG fake")
        return path

    async def type_text(self, text: str) -> str:
        self.typed.append(text)
        return "Typed."


class FakeSTT:
    """Returns queued transcripts, one per utterance."""

    def __init__(self) -> None:
        self.queue: list[str] = []
        self.calls = 0

    async def transcribe(self, audio: np.ndarray) -> str:
        self.calls += 1
        return self.queue.pop(0) if self.queue else ""


class FakeSpeech:
    def __init__(self) -> None:
        self.said: list[str] = []
        self.speaking = False
        self._queue: asyncio.Queue = asyncio.Queue()
        self.stopped = 0

    async def say(self, text: str, wait: bool = True) -> bool:
        self.said.append(text)
        return True

    def stop(self) -> None:
        self.stopped += 1

    def start(self) -> None:
        pass


AUDIO = np.zeros(16000, dtype=np.float32)

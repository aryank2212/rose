"""English-only speech to text, on the laptop.

Rose uses Whisper's English-only models (names ending in ``.en``). These
models have no Hindi in them at all, so what you say is always written down
as English. Any other model name is refused and ``base.en`` is used instead.
"""

from __future__ import annotations

import asyncio
import logging
import re
import threading
from typing import Protocol

import numpy as np

log = logging.getLogger("rose.stt")

ENGLISH_MODELS = ("tiny.en", "base.en", "small.en", "medium.en", "distil-small.en", "distil-medium.en")


def english_model(name: str) -> str:
    if name in ENGLISH_MODELS or name.endswith(".en"):
        return name
    log.warning("Speech model %s is not English-only; using base.en instead.", name)
    return "base.en"


class Transcriber(Protocol):
    async def transcribe(self, audio: np.ndarray) -> str: ...


class WhisperTranscriber:
    def __init__(self, model: str = "base.en", device: str = "auto") -> None:
        self.model_name = english_model(model)
        self.device = device
        self._model = None
        self._lock = threading.Lock()

    def load(self) -> None:
        with self._lock:
            if self._model is None:
                from faster_whisper import WhisperModel

                compute = "int8"
                self._model = WhisperModel(self.model_name, device=self.device, compute_type=compute)

    def _run(self, audio: np.ndarray) -> str:
        self.load()
        segments, _info = self._model.transcribe(  # type: ignore[union-attr]
            audio.astype(np.float32),
            language="en",
            beam_size=1,
            vad_filter=False,
            condition_on_previous_text=False,
            without_timestamps=True,
        )
        return clean(" ".join(s.text for s in segments))

    async def transcribe(self, audio: np.ndarray) -> str:
        return await asyncio.get_running_loop().run_in_executor(None, self._run, audio)


_NOISE = re.compile(r"^\W*(thank you\.?|thanks for watching\.?|you|\.+)\W*$", re.IGNORECASE)


def clean(text: str) -> str:
    """Drop Whisper's typical hallucinations on silence."""
    text = re.sub(r"\s+", " ", text).strip()
    if _NOISE.match(text):
        return ""
    return text


def normalize(text: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", "", text.lower()).strip()


# Words Whisper writes when it hears "Rose".
WAKE_VARIANTS = {"rose": ("rose", "roz", "rows", "roses", "rosé", "ros", "rhodes", "roe", "rosa", "rouse")}


def split_wake(text: str, wake_word: str = "rose") -> tuple[bool, str]:
    """``("Rose, open Firefox")`` -> ``(True, "open Firefox")``.

    The wake word must be the first word (after "hey"/"ok"), so Rose is not
    woken by someone simply mentioning a rose.
    """
    variants = WAKE_VARIANTS.get(wake_word.lower(), (wake_word.lower(),))
    words = text.strip().split()
    i = 0
    while i < len(words) and normalize(words[i]) in ("hey", "hi", "ok", "okay", "hello", "oh"):
        i += 1
    if i < len(words) and normalize(words[i]) in variants:
        rest = " ".join(words[i + 1:]).lstrip(" ,.!?")
        return True, rest
    return False, ""


def has_phrase(text: str, phrase: str) -> bool:
    return normalize(phrase) in normalize(text)

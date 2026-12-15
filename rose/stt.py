"""English-only speech to text with Whisper, on the laptop.

The model loads once at start-up (and runs one tiny warm-up), so the first
thing you say isn't slow. It runs on the CPU by default; ``cuda`` is used only
if you ask for it, and Rose falls back to the CPU if the GPU's libraries are
missing.
"""

from __future__ import annotations

import asyncio
import logging
import re
import threading
import time

import numpy as np

log = logging.getLogger("rose.stt")

_GPU_TROUBLE = re.compile(r"cuda|cublas|cudnn|libcu|nvrtc|gpu|out of memory", re.IGNORECASE)
_NOISE = re.compile(r"^\W*(thank you\.?|thanks for watching\.?|you|bye\.?|\.+|\[.*\]|\(.*\))\W*$", re.IGNORECASE)


def english_model(name: str) -> str:
    return name if name.endswith(".en") else "base.en"


def gpu_trouble(exc: BaseException) -> bool:
    return bool(_GPU_TROUBLE.search(f"{type(exc).__name__} {exc}"))


def clean(text: str) -> str:
    """Tidy spacing and drop Whisper's usual inventions on near-silence."""
    text = re.sub(r"\s+", " ", text).strip()
    return "" if _NOISE.match(text) else text


class Whisper:
    def __init__(self, model: str = "base.en", device: str = "cpu", wake_word: str = "rose") -> None:
        self.model_name = english_model(model)
        self.device = device if device in ("cpu", "cuda", "auto") else "cpu"
        self.hint = wake_word.capitalize()
        self._model = None
        self._lock = threading.Lock()
        self.last_seconds = 0.0

    def _build(self, device: str):  # noqa: ANN202
        from faster_whisper import WhisperModel

        return WhisperModel(self.model_name, device=device, compute_type="int8")

    def load(self) -> None:
        with self._lock:
            if self._model is not None:
                return
            try:
                self._model = self._build(self.device)
            except Exception as exc:  # noqa: BLE001
                if self.device == "cpu" or not gpu_trouble(exc):
                    raise
                self._to_cpu(exc)
        self._run(np.zeros(8000, dtype=np.float32))  # warm-up

    def _to_cpu(self, exc: BaseException) -> None:
        log.warning("Speech recognition can't use the GPU (%s); using the CPU.", str(exc).splitlines()[0][:160])
        self.device = "cpu"
        self._model = self._build("cpu")

    def _decode(self, audio: np.ndarray) -> str:
        kwargs = dict(language="en", beam_size=1, vad_filter=False, condition_on_previous_text=False,
                      without_timestamps=True)
        try:
            segments, _ = self._model.transcribe(audio, hotwords=self.hint, **kwargs)  # type: ignore[union-attr]
        except TypeError:  # older faster-whisper without hotwords
            segments, _ = self._model.transcribe(audio, **kwargs)  # type: ignore[union-attr]
        return clean(" ".join(s.text for s in segments))

    def _run(self, audio: np.ndarray) -> str:
        if self._model is None:
            self.load()
        started = time.perf_counter()
        try:
            text = self._decode(audio.astype(np.float32))
        except Exception as exc:  # noqa: BLE001 - a GPU model can fail only on first use
            if self.device == "cpu" or not gpu_trouble(exc):
                raise
            with self._lock:
                self._to_cpu(exc)
            text = self._decode(audio.astype(np.float32))
        self.last_seconds = time.perf_counter() - started
        return text

    async def transcribe(self, audio: np.ndarray) -> str:
        return await asyncio.get_running_loop().run_in_executor(None, self._run, audio)


# -- the wake word ---------------------------------------------------------------------
WAKE_SOUNDS = {"rose": {"rose", "roses", "rows", "roz", "ros", "rosa", "rosie", "rosé", "roe", "rhodes", "rouse",
                        "ruse", "rose's"}}
GREETINGS = {"hey", "hi", "hello", "ok", "okay", "oh", "yo", "um", "uh", "so"}


def words_of(text: str) -> list[str]:
    return [w for w in re.split(r"[^a-z0-9'é]+", text.lower()) if w]


def split_wake(text: str, wake_word: str = "rose") -> tuple[bool, str]:
    """('Hey Rose, open Firefox') -> (True, 'open Firefox'). The name must come first (after a greeting)."""
    sounds = WAKE_SOUNDS.get(wake_word.lower(), {wake_word.lower()})
    raw = text.strip().split()
    i = 0
    while i < len(raw) and i < 2 and (w := words_of(raw[i])) and w[0] in GREETINGS:
        i += 1
    if i < len(raw) and (w := words_of(raw[i])) and w[0] in sounds:
        return True, " ".join(raw[i + 1:]).lstrip(" ,.!?;:-")
    return False, ""

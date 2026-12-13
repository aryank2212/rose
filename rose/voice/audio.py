"""Microphone and speaker, the same way on Windows and Linux.

Uses ``sounddevice`` (PortAudio): WASAPI on Windows, PipeWire/PulseAudio/ALSA
on Linux. The microphone delivers 30 ms frames of 16 kHz mono audio into an
asyncio queue. The player can be stopped mid-word, which is what lets you
talk over Rose.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from typing import Protocol

import numpy as np

log = logging.getLogger("rose.audio")

RATE = 16000
FRAME_MS = 30
FRAME = RATE * FRAME_MS // 1000  # 480 samples


def _device(value: str | int) -> str | int | None:
    if value == "" or value is None:
        return None
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return value


class Microphone:
    """Pushes 30 ms float32 frames into ``frames``."""

    def __init__(self, device: str | int = "", rate: int = RATE) -> None:
        self.device = _device(device)
        self.rate = rate
        self.frames: asyncio.Queue[np.ndarray] = asyncio.Queue(maxsize=400)
        self._stream = None
        self._loop: asyncio.AbstractEventLoop | None = None

    def _callback(self, indata, frames, time_info, status) -> None:  # noqa: ANN001
        if status:
            log.debug("mic status: %s", status)
        chunk = indata[:, 0].copy()
        if self._loop is None:
            return

        def put() -> None:
            if self.frames.full():
                try:
                    self.frames.get_nowait()  # drop the oldest frame rather than lag behind
                except asyncio.QueueEmpty:
                    pass
            self.frames.put_nowait(chunk)

        self._loop.call_soon_threadsafe(put)

    def start(self) -> None:
        import sounddevice as sd

        self._loop = asyncio.get_running_loop()
        self._stream = sd.InputStream(
            samplerate=self.rate, channels=1, dtype="float32", blocksize=FRAME,
            device=self.device, callback=self._callback,
        )
        self._stream.start()

    def stop(self) -> None:
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
            self._stream = None

    @staticmethod
    def level(frame: np.ndarray) -> float:
        return float(np.sqrt(np.mean(np.square(frame)))) if frame.size else 0.0


class Player(Protocol):
    async def play(self, audio: np.ndarray, rate: int) -> bool: ...
    def stop(self) -> None: ...
    @property
    def playing(self) -> bool: ...


class SoundPlayer:
    """Plays audio and can be cut off at any moment."""

    def __init__(self, device: str | int = "") -> None:
        self.device = _device(device)
        self._stop = threading.Event()
        self._playing = False
        self.started = asyncio.Event()

    @property
    def playing(self) -> bool:
        return self._playing

    def stop(self) -> None:
        self._stop.set()

    async def play(self, audio: np.ndarray, rate: int) -> bool:
        """Play to the end, or until ``stop``. Returns True if it finished."""
        import sounddevice as sd

        self._stop.clear()
        audio = np.asarray(audio, dtype=np.float32).reshape(-1, 1)
        pos = 0
        done = threading.Event()
        loop = asyncio.get_running_loop()

        def callback(outdata, frames, time_info, status) -> None:  # noqa: ANN001
            nonlocal pos
            if self._stop.is_set():
                outdata.fill(0)
                raise sd.CallbackStop
            chunk = audio[pos:pos + frames]
            outdata[: len(chunk)] = chunk
            if len(chunk) < frames:
                outdata[len(chunk):] = 0
                raise sd.CallbackStop
            pos += frames

        self._playing = True
        try:
            with sd.OutputStream(
                samplerate=rate, channels=1, dtype="float32", device=self.device,
                callback=callback, finished_callback=done.set,
            ):
                loop.call_soon_threadsafe(self.started.set)
                await loop.run_in_executor(None, done.wait)
        finally:
            self._playing = False
        return not self._stop.is_set()

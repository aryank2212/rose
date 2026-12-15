"""Microphone input and speech detection.

The microphone is read in 30 ms frames. ``Segmenter`` learns the room's
background noise and cuts out each stretch of speech, so Whisper only ever
sees what you said. It needs no extra model and costs almost nothing.
"""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from typing import Callable

import numpy as np

log = logging.getLogger("rose.audio")

RATE = 16_000
FRAME = 480  # 30 ms


def rms(frame: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(frame, dtype=np.float64)))) if frame.size else 0.0


class Segmenter:
    """Feed 30 ms frames; get back one array per utterance."""

    def __init__(self, sensitivity: float = 1.0, start_frames: int = 3, end_ms: int = 700,
                 preroll_ms: int = 300, min_ms: int = 250, max_s: float = 15.0) -> None:
        self.sensitivity = max(0.2, sensitivity)
        self.start_frames = start_frames
        self.end_frames = end_ms // 30
        self.min_frames = min_ms // 30
        self.max_frames = int(max_s * 1000 / 30)
        self.pre: deque[np.ndarray] = deque(maxlen=preroll_ms // 30)
        self.floor = 0.004       # background level, learned as we go
        self.loud_run = 0
        self.quiet_run = 0
        self.speech: list[np.ndarray] = []
        self.active = False
        self.level = 0.0         # 0..1 for the on-screen meter
        self.calibrate = 17      # first ~0.5 s: just listen to the room
        self.energies: list[float] = []

    def threshold(self) -> float:
        return max(0.006, self.floor * 3.0) / self.sensitivity

    def feed(self, frame: np.ndarray) -> np.ndarray | None:
        e = rms(frame)
        if self.calibrate > 0:
            # learn the room quickly before listening for speech
            n = 18 - self.calibrate
            self.floor = e if n == 1 else self.floor + (e - self.floor) / n
            self.calibrate -= 1
            self.pre.append(frame)
            self.level = 0.0
            return None
        t = self.threshold()
        self.level = min(1.0, e / (t * 4))
        loud = e > t
        if not self.active:
            if not loud:
                # learn the room slowly, only from quiet frames
                self.floor = 0.97 * self.floor + 0.03 * e
            self.pre.append(frame)
            self.loud_run = self.loud_run + 1 if loud else 0
            if self.loud_run >= self.start_frames:
                self.active = True
                self.speech = list(self.pre)
                self.quiet_run = 0
            return None
        self.speech.append(frame)
        self.energies.append(e)
        self.quiet_run = 0 if loud else self.quiet_run + 1
        if self.quiet_run >= self.end_frames:
            return self._finish()
        if len(self.speech) >= self.max_frames:
            # a "sentence" this long is often a fan or music: lift the floor
            self.floor = max(self.floor, float(np.median(self.energies)) / 2.0)
            return self._finish()
        return None

    def _finish(self) -> np.ndarray | None:
        frames, self.speech = self.speech, []
        self.energies = []
        self.active = False
        self.loud_run = 0
        self.pre.clear()
        spoken = len(frames) - self.quiet_run
        self.quiet_run = 0
        if spoken < self.min_frames:
            return None
        return np.concatenate(frames).astype(np.float32)

    def reset(self) -> None:
        self.speech, self.active, self.loud_run, self.quiet_run = [], False, 0, 0
        self.energies = []
        self.pre.clear()


def resample(x: np.ndarray, src: int, dst: int = RATE) -> np.ndarray:
    if src == dst or x.size == 0:
        return x.astype(np.float32)
    n = max(1, int(round(x.size * dst / src)))
    return np.interp(np.linspace(0, x.size - 1, n), np.arange(x.size), x).astype(np.float32)


def pick_device(name: str):  # noqa: ANN201
    """'' -> default; a number -> that index; text -> first input device whose name contains it."""
    if not name:
        return None
    if name.isdigit():
        return int(name)
    import sounddevice as sd

    for i, d in enumerate(sd.query_devices()):
        if d["max_input_channels"] > 0 and name.lower() in d["name"].lower():
            return i
    log.warning("No microphone matching %r; using the default one.", name)
    return None


class Microphone:
    """Pushes 16 kHz mono 30 ms frames to ``on_frame`` on the asyncio loop."""

    def __init__(self, device: str = "", on_frame: Callable[[np.ndarray], None] | None = None) -> None:
        self.device = device
        self.on_frame = on_frame
        self.stream = None
        self.rate = RATE
        self._buf = np.zeros(0, dtype=np.float32)
        self.paused = False

    def start(self, loop: asyncio.AbstractEventLoop) -> str:
        import sounddevice as sd

        dev = pick_device(self.device)

        def callback(indata, _frames, _time, status) -> None:  # noqa: ANN001
            if status:
                log.debug("mic: %s", status)
            mono = indata[:, 0].copy() if indata.ndim > 1 else indata.copy()
            loop.call_soon_threadsafe(self._push, mono)

        try:
            self.stream = sd.InputStream(samplerate=RATE, channels=1, dtype="float32", blocksize=FRAME,
                                         device=dev, callback=callback)
            self.rate = RATE
        except Exception:  # noqa: BLE001 - this mic can't do 16 kHz; record at its own rate and convert
            info = sd.query_devices(dev, "input")
            self.rate = int(info["default_samplerate"])
            self.stream = sd.InputStream(samplerate=self.rate, channels=1, dtype="float32",
                                         blocksize=int(self.rate * 0.03), device=dev, callback=callback)
        self.stream.start()
        name = sd.query_devices(self.stream.device, "input")["name"]
        log.info("Microphone: %s at %d Hz", name, self.rate)
        return name

    def _push(self, chunk: np.ndarray) -> None:
        if self.paused or self.on_frame is None:
            self._buf = np.zeros(0, dtype=np.float32)
            return
        self._buf = np.concatenate([self._buf, resample(chunk, self.rate)])
        while self._buf.size >= FRAME:
            frame, self._buf = self._buf[:FRAME], self._buf[FRAME:]
            self.on_frame(frame)

    def stop(self) -> None:
        if self.stream is not None:
            self.stream.stop()
            self.stream.close()
            self.stream = None

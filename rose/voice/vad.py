"""Finds where speech starts and stops.

An energy detector with an adaptive noise floor: it learns how loud the room
is and treats anything clearly above that as speech. It needs no model and
costs almost nothing, so it can run all the time.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .audio import FRAME_MS


def rms(frame: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(frame)))) if frame.size else 0.0


def normalise(audio: np.ndarray, target_peak: float = 0.9, max_gain: float = 8.0) -> np.ndarray:
    """Bring quiet, far-away speech up to a steady level before transcribing."""
    if not audio.size:
        return audio
    peak = float(np.max(np.abs(audio)))
    if peak <= 0:
        return audio
    gain = min(max_gain, target_peak / peak)
    return audio if gain <= 1.05 else np.clip(audio * gain, -1.0, 1.0)


@dataclass
class Segmenter:
    """Feed frames; get whole utterances back."""

    start_ratio: float = 3.0       # speech is this many times louder than the room
    min_level: float = 0.006       # never call anything quieter than this speech
    start_frames: int = 4          # 120 ms of speech to start
    end_silence_ms: int = 700      # this much quiet ends an utterance
    max_ms: int = 15000            # cut very long utterances
    pre_roll_frames: int = 10      # keep 300 ms before the start so first sounds aren't lost
    noise: float = 0.003
    _buf: list[np.ndarray] = field(default_factory=list)
    _pre: list[np.ndarray] = field(default_factory=list)
    _loud: int = 0
    _quiet: int = 0
    _active: bool = False

    @property
    def active(self) -> bool:
        return self._active

    def threshold(self) -> float:
        return max(self.min_level, self.noise * self.start_ratio)

    def is_speech(self, frame: np.ndarray) -> bool:
        return rms(frame) >= self.threshold()

    def reset(self) -> None:
        self._buf.clear()
        self._pre.clear()
        self._loud = self._quiet = 0
        self._active = False

    def feed(self, frame: np.ndarray) -> np.ndarray | None:
        level = rms(frame)
        loud = level >= self.threshold()
        if not self._active:
            # Learn the room only while nobody is speaking.
            if not loud:
                self.noise = 0.95 * self.noise + 0.05 * level
            self._pre.append(frame)
            if len(self._pre) > self.pre_roll_frames:
                self._pre.pop(0)
            self._loud = self._loud + 1 if loud else 0
            if self._loud >= self.start_frames:
                self._active = True
                self._buf = list(self._pre)
                self._pre = []
                self._quiet = 0
            return None
        self._buf.append(frame)
        self._quiet = 0 if loud else self._quiet + 1
        too_long = len(self._buf) * FRAME_MS >= self.max_ms
        if self._quiet * FRAME_MS >= self.end_silence_ms or too_long:
            audio = np.concatenate(self._buf)
            self.reset()
            return audio
        return None

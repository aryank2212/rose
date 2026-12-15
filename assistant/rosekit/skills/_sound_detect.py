"""Pure sound detectors for sound sense and clap wake.

Both classes take raw 16 kHz mono float32 frames of any length and keep only
a few seconds of numbers about them (levels, peak pitch). They never store
or send the sound itself. Time is counted in samples, so tests with
synthetic numpy signals are exact.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

import numpy as np

RATE = 16000


# ---------------------------------------------------------------------------
# Sound sense: cooker whistle, alarm beeps, doorbell
# ---------------------------------------------------------------------------

@dataclass
class BlockInfo:
    t: float          # start time of the block, seconds
    rms: float
    freq: float       # frequency of the strongest peak (300 Hz to 5 kHz)
    ptm: float        # peak-to-mean ratio of the magnitude spectrum in that band
    conc: float       # share of the band's energy right around the peak


@dataclass
class Note:
    start: float
    freq: float
    blocks: int = 1
    confirmed: bool = False


class SoundDetector:
    """Feed frames; ``feed`` returns the kinds heard ("whistle", "alarm", "doorbell").

    Works on 64 ms blocks (1024 samples, Hann window). Keeps about 4 seconds
    of per-block numbers to judge patterns:

    * whistle: a narrow, strong peak between 1.5 and 4 kHz held for over 1.5 s;
    * alarm: three or more short tonal beeps at 2.5 to 3.5 kHz, evenly spaced;
    * doorbell: two different tonal notes between 400 and 1200 Hz starting
      0.15 to 1 s apart (ding, dong).
    """

    BLOCK = 1024
    BAND = (300.0, 5000.0)

    def __init__(self, rate: int = RATE, min_level: float = 0.003) -> None:
        self.rate = rate
        self.min_level = min_level
        self._buf = np.zeros(0, dtype=np.float32)
        self._samples = 0
        self._window = np.hanning(self.BLOCK).astype(np.float32)
        freqs = np.fft.rfftfreq(self.BLOCK, 1.0 / rate)
        self._freqs = freqs
        self._band = (freqs >= self.BAND[0]) & (freqs <= self.BAND[1])
        self.history: list[BlockInfo] = []
        # whistle
        self._whistle_start: float | None = None
        self._whistle_freq = 0.0
        self._whistle_fired = False
        self._whistle_gap = 0
        # alarm
        self._beep_start: float | None = None
        self._beep_gap = 0
        self._beeps: list[tuple[float, float]] = []
        # doorbell
        self._notes: list[Note] = []
        self._note: Note | None = None
        self._ding_dong_at: float | None = None
        self._tune_until = -1.0

    @property
    def block_seconds(self) -> float:
        return self.BLOCK / self.rate

    def reset(self) -> None:
        self.__init__(self.rate, self.min_level)  # type: ignore[misc]

    # -- feeding ------------------------------------------------------------
    def feed(self, frame: np.ndarray) -> list[str]:
        frame = np.asarray(frame, dtype=np.float32).reshape(-1)
        self._buf = np.concatenate([self._buf, frame]) if self._buf.size else frame.copy()
        found: list[str] = []
        while self._buf.size >= self.BLOCK:
            block, self._buf = self._buf[: self.BLOCK], self._buf[self.BLOCK:]
            info = self.analyse(block, self._samples / self.rate)
            self._samples += self.BLOCK
            self.history.append(info)
            if len(self.history) > 64:  # about 4 seconds
                del self.history[0]
            for kind in (self._whistle(info), self._alarm(info), self._doorbell(info)):
                if kind:
                    found.append(kind)
        return found

    def analyse(self, block: np.ndarray, t: float) -> BlockInfo:
        rms = float(np.sqrt(np.mean(block.astype(np.float64) ** 2))) if block.size else 0.0
        mag = np.abs(np.fft.rfft(block * self._window))
        band = mag[self._band]
        if rms < self.min_level or band.size == 0 or not np.any(band):
            return BlockInfo(t, rms, 0.0, 0.0, 0.0)
        i = int(np.argmax(band))
        peak = float(band[i])
        mean = float(np.mean(band)) or 1e-12
        energy = band.astype(np.float64) ** 2
        lo, hi = max(0, i - 2), min(band.size, i + 3)
        conc = float(energy[lo:hi].sum() / (energy.sum() or 1e-12))
        freq = float(self._freqs[self._band][i])
        return BlockInfo(t, rms, freq, peak / mean, conc)

    # -- whistle --------------------------------------------------------------
    @staticmethod
    def _is_whistle_block(b: BlockInfo) -> bool:
        return 1500.0 <= b.freq <= 4000.0 and b.ptm >= 12.0 and b.conc >= 0.3

    def _whistle(self, b: BlockInfo) -> str:
        tonal = self._is_whistle_block(b)
        same = self._whistle_start is not None and abs(b.freq - self._whistle_freq) <= 0.25 * self._whistle_freq
        if tonal and (self._whistle_start is None or same):
            if self._whistle_start is None:
                self._whistle_start, self._whistle_fired = b.t, False
            self._whistle_freq = b.freq if not self._whistle_freq else 0.8 * self._whistle_freq + 0.2 * b.freq
            self._whistle_gap = 0
            held = b.t + self.block_seconds - self._whistle_start
            if held > 1.5 and not self._whistle_fired:
                self._whistle_fired = True
                return "whistle"
            return ""
        # Allow a couple of dropped blocks inside one whistle.
        self._whistle_gap += 1
        if self._whistle_gap > 3:
            self._whistle_start, self._whistle_freq, self._whistle_fired = None, 0.0, False
        return ""

    # -- alarm beeps ------------------------------------------------------------
    @staticmethod
    def _is_beep_block(b: BlockInfo) -> bool:
        return 2500.0 <= b.freq <= 3500.0 and b.ptm >= 12.0 and b.conc >= 0.4

    def _alarm(self, b: BlockInfo) -> str:
        if self._is_beep_block(b):
            if self._beep_start is None:
                self._beep_start = b.t
            self._beep_gap = 0
            return ""
        if self._beep_start is None:
            return ""
        self._beep_gap += 1
        if self._beep_gap < 2:  # one quiet block may be a dropout
            return ""
        end = b.t - (self._beep_gap - 1) * self.block_seconds
        length = end - self._beep_start
        self._beep_start = None
        if not 0.05 <= length <= 1.2:
            return ""  # a long tone is not a beep
        self._beeps = [x for x in self._beeps if end - x[0] <= 6.0]
        self._beeps.append((end - length, length))
        if beeps_look_like_alarm(self._beeps):
            self._beeps.clear()
            return "alarm"
        return ""

    # -- doorbell ---------------------------------------------------------------
    @staticmethod
    def _is_chime_block(b: BlockInfo) -> bool:
        return 400.0 <= b.freq <= 1200.0 and b.ptm >= 15.0 and b.conc >= 0.45

    def _doorbell(self, b: BlockInfo) -> str:
        """Two notes, then no third note for 0.8 s (so a tune doesn't count)."""
        note = self._chime_note(b)
        if note is not None:
            if self._ding_dong_at is not None or note.start < self._tune_until:
                # A third note: a tune is playing, not a doorbell. Wait for a
                # second without notes before listening for a chime again.
                self._ding_dong_at = None
                self._notes.clear()
                self._tune_until = note.start + 1.0
                return ""
            self._notes = [n for n in self._notes if note.start - n.start <= 1.0]
            for n in self._notes:
                gap = note.start - n.start
                if 0.15 <= gap <= 1.0 and abs(n.freq - note.freq) > 0.05 * n.freq:
                    self._ding_dong_at = note.start
                    break
            self._notes.append(note)
        if self._ding_dong_at is not None and b.t - self._ding_dong_at >= 0.8:
            self._ding_dong_at = None
            self._notes.clear()
            return "doorbell"
        return ""

    def _chime_note(self, b: BlockInfo) -> Note | None:
        """Returns a note when one has just been confirmed (held for two blocks)."""
        prev = self.history[-2] if len(self.history) >= 2 else None
        if not self._is_chime_block(b):
            self._note = None
            return None
        cur = self._note
        new_pitch = cur is None or abs(b.freq - cur.freq) > 0.04 * cur.freq
        louder = prev is not None and prev.rms > 0 and b.rms > 1.8 * prev.rms
        if cur is None or new_pitch or louder:
            self._note = Note(b.t, b.freq)
            return None
        cur.blocks += 1
        if cur.blocks >= 2 and not cur.confirmed:
            cur.confirmed = True
            return cur
        return None


def beeps_look_like_alarm(beeps: list[tuple[float, float]], need: int = 3) -> bool:
    """(start, length) beeps -> True when the last ``need`` or more are evenly spaced."""
    if len(beeps) < need:
        return False
    starts = [s for s, _ in beeps[-max(need, len(beeps)):]]
    gaps = np.diff(starts)
    if gaps.size < need - 1 or np.any(gaps < 0.15) or np.any(gaps > 2.5):
        return False
    return float(np.std(gaps) / (np.mean(gaps) or 1e-9)) < 0.35


class Cooldown:
    """At most one announcement per kind every ``seconds``."""

    def __init__(self, seconds: float, clock: Callable[[], float]) -> None:
        self.seconds = seconds
        self.clock = clock
        self._last: dict[str, float] = {}

    def ready(self, kind: str) -> bool:
        now = self.clock()
        last = self._last.get(kind)
        if last is not None and now - last < self.seconds:
            return False
        self._last[kind] = now
        return True


# ---------------------------------------------------------------------------
# Clap wake: two sharp, broadband claps 150 to 700 ms apart, then quiet
# ---------------------------------------------------------------------------

@dataclass
class _Clap:
    t: float
    peak: float


@dataclass
class ClapDetector:
    """Feed frames; ``feed`` returns True once per double clap.

    Works on 10 ms sub-blocks. A clap is a sudden jump far above the rolling
    noise floor, that dies away within 80 ms and has plenty of energy above
    1.5 kHz (broadband). Two claps 0.15 to 0.7 s apart, with quiet between
    and 0.4 s of quiet after, count as a double clap. Speech has no such
    gaps and its energy sits low, so it doesn't trigger.
    """

    sensitivity: int = 5
    rate: int = RATE
    SUB: int = 160
    _buf: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    _n: int = 0
    floor: float = 0.0
    _recent: list[float] = field(default_factory=list)          # rms of the last sub-blocks
    _recent_audio: list[np.ndarray] = field(default_factory=list)
    _cand: dict | None = None
    _claps: list[_Clap] = field(default_factory=list)
    _loud_between: int = 0
    _quiet_after: int = 0

    @property
    def k(self) -> float:
        s = max(1, min(10, int(self.sensitivity)))
        return 3.0 + (10 - s) * 1.5

    @property
    def min_level(self) -> float:
        s = max(1, min(10, int(self.sensitivity)))
        return 0.004 * (11 - s) / 2.0

    def feed(self, frame: np.ndarray) -> bool:
        frame = np.asarray(frame, dtype=np.float32).reshape(-1)
        self._buf = np.concatenate([self._buf, frame]) if self._buf.size else frame.copy()
        fired = False
        while self._buf.size >= self.SUB:
            sub, self._buf = self._buf[: self.SUB], self._buf[self.SUB:]
            if self._step(sub):
                fired = True
        return fired

    def _step(self, sub: np.ndarray) -> bool:
        t = self._n / self.rate
        self._n += self.SUB
        r = float(np.sqrt(np.mean(sub.astype(np.float64) ** 2)))
        prev = self._recent[-1] if self._recent else 0.0
        self._recent_audio.append(sub)
        if len(self._recent_audio) > 4:
            del self._recent_audio[0]
        self._recent.append(r)
        if len(self._recent) > 100:
            del self._recent[0]
        if self.floor <= 0.0:
            self.floor = max(r, 1e-4)
            return False
        fired = False

        if self._cand is not None:
            c = self._cand
            c["age"] += 1
            if r <= 0.25 * c["peak"] or r <= 3.0 * self.floor:
                self._cand = None
                if c["broad"]:
                    fired = self._clap(_Clap(c["t"], c["peak"]))
                elif self._claps:
                    self._reset_pair()  # a sharp sound that isn't a clap breaks the pattern
            elif r > c["peak"]:
                c["peak"] = r
            if self._cand is not None and c["age"] > 8:  # didn't die away in 80 ms: not a clap
                self._cand = None
                self._reset_pair()
            if self._cand is not None:
                return fired
        else:
            jump = r > self.k * self.floor and r > self.min_level and r > 3.0 * max(prev, 1e-6)
            if jump:
                self._cand = {"t": t, "peak": r, "age": 0, "broad": self._broadband()}
                if self._claps:
                    self._quiet_after = 0
                return False

        # Not inside a clap: watch the gaps and keep the floor up to date.
        if self._claps:
            last = self._claps[-1]
            # Louder than the room and than the echo of the last clap, and not
            # simply that echo still dying away.
            loud = r > max(4.0 * self.floor, 0.08 * last.peak, self.min_level / 2) and r >= 0.9 * prev
            if len(self._claps) == 1:
                if loud:
                    self._loud_between += 1
                    if self._loud_between > 3:
                        self._reset_pair()
                elif t - last.t > 0.7:
                    self._reset_pair()
            elif len(self._claps) == 2:
                if loud:
                    self._loud_between += 1
                    if self._loud_between > 2:
                        self._reset_pair()  # more sound right after: not a clean double clap
                else:
                    self._quiet_after += 1
                    if self._quiet_after >= 40:  # 0.4 s of quiet
                        self._reset_pair()
                        fired = True
        alpha = 0.3 if r < self.floor else 0.02
        self.floor = max(1e-4, (1 - alpha) * self.floor + alpha * r)
        return fired

    def _broadband(self) -> bool:
        audio = np.concatenate(self._recent_audio[-2:])
        spec = np.abs(np.fft.rfft(audio * np.hanning(audio.size))) ** 2
        freqs = np.fft.rfftfreq(audio.size, 1.0 / self.rate)
        total = float(spec[freqs >= 100].sum()) or 1e-12
        high = float(spec[freqs >= 1500].sum())
        return high / total >= 0.3

    def _clap(self, clap: _Clap) -> bool:
        if not self._claps:
            self._claps = [clap]
            self._loud_between = 0
            return False
        gap = clap.t - self._claps[-1].t
        if len(self._claps) == 1 and 0.15 <= gap <= 0.7:
            self._claps.append(clap)
            self._quiet_after = 0
            self._loud_between = 0
            return False
        # Too close, too far, or a third clap: start over from this one.
        self._claps = [clap]
        self._loud_between = 0
        return False

    def _reset_pair(self) -> None:
        self._claps = []
        self._loud_between = 0
        self._quiet_after = 0

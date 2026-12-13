"""Knows your voice.

You record about 20 seconds once (``rose enroll``). After that, only speech
that sounds like you can wake Rose or give her orders; the TV, music and
other people in the room are ignored. Everything stays on the laptop: Rose
keeps a short list of numbers that describe your voice, not the recording.

Uses the small Resemblyzer model when it is installed. Without it, or before
you enrol, every voice is accepted and the self-check says so.
"""

from __future__ import annotations

import logging
from pathlib import Path

import numpy as np

from ..core import paths

log = logging.getLogger("rose.speaker")


class VoiceID:
    """Your voiceprint, plus optional named voices of people you live with.

    Named voices (``rose enroll --name Riya``) never get your powers: they
    are only recognised so guest mode can greet them by name.
    """

    def __init__(self, threshold: float = 0.72, path: Path | None = None) -> None:
        self.threshold = threshold
        self.path = path or paths.data_dir() / "voiceprint.npy"
        self.others_dir = self.path.parent / "voiceprints"
        self._encoder = None
        self.print: np.ndarray | None = np.load(self.path) if self.path.exists() else None
        self.others: dict[str, np.ndarray] = {}
        if self.others_dir.is_dir():
            for f in self.others_dir.glob("*.npy"):
                try:
                    self.others[f.stem] = np.load(f)
                except (OSError, ValueError):
                    log.warning("Couldn't read voiceprint %s", f.name)

    @property
    def enrolled(self) -> bool:
        return self.print is not None

    def _embed(self, audio: np.ndarray, rate: int = 16000) -> np.ndarray:
        if self._encoder is None:
            from resemblyzer import VoiceEncoder, preprocess_wav

            self._encoder = VoiceEncoder("cpu", verbose=False)
            self._pre = preprocess_wav
        wav = self._pre(audio.astype(np.float32), source_sr=rate)
        return self._encoder.embed_utterance(wav)

    def _average(self, clips: list[np.ndarray]) -> np.ndarray:
        embeds = [self._embed(c) for c in clips if len(c) > 16000]
        if not embeds:
            raise ValueError("The recordings were too short. Speak for a few seconds each time.")
        mean = np.mean(embeds, axis=0)
        return mean / np.linalg.norm(mean)

    def enroll(self, clips: list[np.ndarray], name: str = "") -> None:
        vec = self._average(clips)
        if name:
            safe = "".join(ch for ch in name.strip().lower() if ch.isalnum() or ch in "-_")[:30] or "guest"
            self.others_dir.mkdir(parents=True, exist_ok=True)
            np.save(self.others_dir / f"{safe}.npy", vec)
            self.others[safe] = vec
            return
        self.print = vec
        self.path.parent.mkdir(parents=True, exist_ok=True)
        np.save(self.path, self.print)

    def forget(self, name: str) -> bool:
        safe = name.strip().lower()
        f = self.others_dir / f"{safe}.npy"
        self.others.pop(safe, None)
        if f.exists():
            f.unlink()
            return True
        return False

    def identify(self, audio: np.ndarray) -> str:
        """The enrolled guest this sounds most like, or "" for a stranger."""
        if not self.others or len(audio) < 8000:
            return ""
        try:
            e = self._embed(audio)
        except Exception:  # noqa: BLE001
            return ""
        e = e / np.linalg.norm(e)
        best, score = "", 0.0
        for name, vec in self.others.items():
            s = float(np.dot(e, vec))
            if s > score:
                best, score = name, s
        return best if score >= self.threshold else ""

    def score(self, audio: np.ndarray) -> float:
        if self.print is None:
            return 1.0
        e = self._embed(audio)
        return float(np.dot(e, self.print) / (np.linalg.norm(e) * np.linalg.norm(self.print)))

    def is_owner(self, audio: np.ndarray) -> bool:
        if self.print is None or len(audio) < 8000:  # too short to judge: accept
            return True
        try:
            return self.score(audio) >= self.threshold
        except Exception:  # noqa: BLE001 - never lock you out because the model broke
            log.exception("Voice check failed; accepting this time")
            return True

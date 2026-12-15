"""Voice notes he receives on WhatsApp, written out: the file Rose Notch's WhatsApp link saved is decoded (ffmpeg)
and transcribed on this PC (faster-whisper, the turn-taking model when it's loaded, else a small one on the CPU).
Hindi, English or both. The text then goes through notifications like any message, so it's announced and shown on
Rose Notch. Nothing is uploaded. At most MAX_S of a note is read.
"""
import logging
import os
import subprocess
import threading

import numpy as np

log = logging.getLogger("rose.voicenotes")
RATE = 16000
MAX_S = 180
_own = {"model": None}
_lock = threading.Lock()


def decode(path: str) -> bytes:
    """Any audio file -> 16 kHz mono 16-bit PCM (at most MAX_S)."""
    if not path.startswith(("http://", "https://")) and not os.path.isfile(path):
        raise FileNotFoundError(path)
    r = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-t", str(MAX_S), "-i", path, "-f", "s16le", "-ac", "1",
                        "-ar", str(RATE), "-"], capture_output=True, timeout=60)
    if r.returncode != 0 or not r.stdout:
        raise ValueError(r.stderr.decode(errors="ignore")[:200] or "couldn't decode")
    return r.stdout


def _model():
    try:
        from turn_taking import Recogniser
        if Recogniser._shared is not None and Recogniser._shared.model is not None:
            return Recogniser._shared.model
    except Exception:                                                # noqa: BLE001
        pass
    with _lock:
        if _own["model"] is None:
            from faster_whisper import WhisperModel
            _own["model"] = WhisperModel("base", device="cpu", compute_type="int8", cpu_threads=4)
        return _own["model"]


def transcribe(path: str) -> str:
    """The words of a voice note, or "" if there were none (or it couldn't be read)."""
    try:
        pcm = decode(path)
    except (OSError, ValueError, subprocess.TimeoutExpired) as e:
        log.info("voice note not readable: %s", str(e)[:120])
        return ""
    x = np.frombuffer(pcm, np.int16).astype(np.float32) / 32768
    if len(x) < RATE // 2:
        return ""
    try:
        segs, _ = _model().transcribe(x, beam_size=2, vad_filter=True, without_timestamps=True,
                                      condition_on_previous_text=False)
        return " ".join(s.text.strip() for s in segs if s.text.strip())[:1500]
    except Exception as e:                                           # noqa: BLE001
        log.warning("voice note transcription failed: %s", str(e)[:120])
        return ""

"""Rose's voice, in English only.

Rose speaks with a Piper neural voice that runs on this laptop (natural
sounding, nothing leaves the computer). Until that voice is downloaded, or if
Piper isn't installed, she falls back to espeak-ng, spd-say, Windows' built-in
voice or macOS ``say``, whichever is there. Text goes to those programs on
stdin or in an environment variable, never as shell code.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any

from . import voices

log = logging.getLogger("rose.tts")


def speakable(text: str) -> str:
    """Strip markdown and links so they aren't read out."""
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"https?://\S+", "the link", text)
    text = re.sub(r"[*_`#>|]+", "", text)
    return re.sub(r"\s+", " ", text).strip()[:1200]


def player(rate: int) -> list[str] | None:
    """A command that plays raw 16-bit mono audio from stdin."""
    for cmd in (["pw-play", "--rate", str(rate), "--format", "s16", "--channels", "1", "-"],
                ["paplay", "--raw", f"--rate={rate}", "--format=s16le", "--channels=1"],
                ["aplay", "-q", "-r", str(rate), "-f", "S16_LE", "-c", "1", "-t", "raw", "-"]):
        if shutil.which(cmd[0]):
            return cmd
    return None


class Voice:
    def __init__(self, piper_voice: str = "", voice: str = voices.DEFAULT_VOICE, rate: float = 1.0) -> None:
        self.settings = {"piper_voice": piper_voice, "voice": voice}
        self.rate = rate if 0.5 <= rate <= 2.0 else 1.0
        self.proc: asyncio.subprocess.Process | None = None
        self.model: Any = None          # a loaded PiperVoice
        self.model_path: Path | None = None
        self._stop = False
        self.backend = self._pick()

    @classmethod
    def from_settings(cls, s: dict[str, Any]) -> "Voice":
        return cls(s.get("piper_voice", ""), s.get("voice") or voices.DEFAULT_VOICE, s.get("speech_rate", 1.0))

    def _pick(self) -> str:
        path = voices.resolve(self.settings)
        if path is not None and voices.piper() is not None:
            self.model_path = path
            return "piper"
        self.model_path = None
        for name in ("espeak-ng", "espeak", "spd-say"):
            if shutil.which(name):
                return name
        if sys.platform == "win32":
            return "sapi"
        if sys.platform == "darwin" and shutil.which("say"):
            return "say"
        return "none"

    def reload(self) -> str:
        """Look again for the voice (after a download). Returns the backend now in use."""
        self.model = None
        self.backend = self._pick()
        return self.backend

    @property
    def natural(self) -> bool:
        return self.backend == "piper"

    def describe(self) -> str:
        if self.backend == "piper" and self.model_path is not None:
            return f"natural voice {self.model_path.stem} (Piper, on this laptop)"
        return f"{self.backend} (robotic; run `rose voice` for a natural one)" if self.backend != "none" else "none"

    # -- Piper -----------------------------------------------------------------------------------

    def _load(self) -> Any:
        if self.model is None:
            mod = voices.piper()
            self.model = mod.PiperVoice.load(self.model_path)  # type: ignore[union-attr]
        return self.model

    def warm_up(self) -> None:
        """Load the voice now (about a second) so the first answer isn't slower than the rest."""
        if self.backend == "piper":
            try:
                self._load()
            except Exception as exc:  # noqa: BLE001
                log.warning("Couldn't load the Piper voice (%s); using %s instead.", exc, self._fallback())

    def _fallback(self) -> str:
        self.model = None
        self.settings = {"piper_voice": "", "voice": "none"}
        self.backend = self._pick()
        return self.backend

    def synth(self, text: str) -> tuple[bytes, int]:
        """Text to raw 16-bit mono audio and its sample rate. Runs in a worker thread."""
        model = self._load()
        mod = voices.piper()
        cfg = None
        if self.rate != 1.0 and hasattr(mod, "SynthesisConfig"):
            cfg = mod.SynthesisConfig(length_scale=1.0 / self.rate)
        chunks: list[bytes] = []
        rate = 22050
        for chunk in model.synthesize(text, syn_config=cfg):
            if self._stop:
                break
            chunks.append(chunk.audio_int16_bytes)
            rate = chunk.sample_rate
        return b"".join(chunks), rate

    async def _play(self, audio: bytes, rate: int) -> None:
        cmd = player(rate)
        if cmd is not None:
            await self._run(cmd, stdin=audio)
            return
        import numpy as np
        import sounddevice as sd

        sd.play(np.frombuffer(audio, dtype=np.int16), rate)
        await asyncio.get_running_loop().run_in_executor(None, sd.wait)

    # -- common ----------------------------------------------------------------------------------

    async def _run(self, cmd: list[str], stdin: bytes | None = None, env: dict | None = None) -> None:
        self.proc = await asyncio.create_subprocess_exec(
            *cmd, stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL, env=env)
        await self.proc.communicate(stdin)
        self.proc = None

    async def say(self, text: str) -> None:
        text = speakable(text)
        if not text or self.backend == "none":
            return
        self._stop = False
        try:
            if self.backend == "piper":
                try:
                    audio, rate = await asyncio.get_running_loop().run_in_executor(None, self.synth, text)
                except Exception as exc:  # noqa: BLE001 - a broken voice must not silence Rose
                    log.warning("Piper couldn't speak (%s); using %s instead.", exc, self._fallback())
                    await self.say(text)
                    return
                if audio and not self._stop:
                    await self._play(audio, rate)
            elif self.backend in ("espeak-ng", "espeak"):
                speed = str(int(165 * self.rate))
                await self._run([self.backend, "-v", "en-us+f3", "-s", speed, "--stdin"], stdin=text.encode())
            elif self.backend == "spd-say":
                await self._run(["spd-say", "-w", "-l", "en", "--", text])
            elif self.backend == "say":
                await self._run(["say", "-f", "-"], stdin=text.encode())
            elif self.backend == "sapi":
                env = dict(os.environ, ROSE_SAY=text)
                await self._run(["powershell", "-NoProfile", "-Command",
                                 "Add-Type -AssemblyName System.Speech; "
                                 "(New-Object System.Speech.Synthesis.SpeechSynthesizer).Speak($env:ROSE_SAY)"],
                                env=env)
        except (OSError, ValueError) as exc:
            log.warning("Couldn't speak with %s: %s", self.backend, exc)

    def stop(self) -> None:
        self._stop = True
        if self.proc and self.proc.returncode is None:
            self.proc.kill()
        elif self.backend == "piper":
            try:
                import sounddevice as sd

                sd.stop()
            except Exception:  # noqa: BLE001
                pass

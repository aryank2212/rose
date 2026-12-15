"""Rose's voice, in English only.

Uses a Piper voice if you set one (natural sounding), otherwise espeak-ng,
spd-say, Windows' built-in voice or macOS ``say``, whichever is there. Text is
handed over on stdin or in an environment variable, never as shell code.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import sys

log = logging.getLogger("rose.tts")


def speakable(text: str) -> str:
    """Strip markdown and links so they aren't read out."""
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"https?://\S+", "the link", text)
    text = re.sub(r"[*_`#>|]+", "", text)
    return re.sub(r"\s+", " ", text).strip()[:1200]


class Voice:
    def __init__(self, piper_voice: str = "") -> None:
        self.piper_voice = piper_voice
        self.proc: asyncio.subprocess.Process | None = None
        self.backend = self._pick()

    def _pick(self) -> str:
        if self.piper_voice and os.path.exists(self.piper_voice) and shutil.which("piper") and self._player():
            return "piper"
        for name in ("espeak-ng", "espeak", "spd-say"):
            if shutil.which(name):
                return name
        if sys.platform == "win32":
            return "sapi"
        if sys.platform == "darwin" and shutil.which("say"):
            return "say"
        return "none"

    @staticmethod
    def _player() -> list[str] | None:
        for cmd in (["pw-play", "--rate", "22050", "--format", "s16", "--channels", "1", "-"],
                    ["paplay", "--raw", "--rate=22050", "--format=s16le", "--channels=1"],
                    ["aplay", "-q", "-r", "22050", "-f", "S16_LE", "-t", "raw", "-"]):
            if shutil.which(cmd[0]):
                return cmd
        return None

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
        try:
            if self.backend == "piper":
                raw = await asyncio.create_subprocess_exec(
                    "piper", "--model", self.piper_voice, "--output-raw", stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
                audio, _ = await raw.communicate(text.encode())
                await self._run(self._player() or [], stdin=audio)
            elif self.backend in ("espeak-ng", "espeak"):
                await self._run([self.backend, "-v", "en-us", "-s", "175", "--stdin"], stdin=text.encode())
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
        if self.proc and self.proc.returncode is None:
            self.proc.kill()

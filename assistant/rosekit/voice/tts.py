"""English-only speech, on the laptop, that is never silently lost.

Main voice: a Piper English voice (only ``en_`` voices are accepted).
Backup voice: the system's own English speech (Windows speech, or
espeak-ng / speech-dispatcher on Linux).

``SpeechOut`` speaks sentence by sentence: while one plays, the next is being
made, so long answers start quickly. If a reply was ready but no sound
started within ``fallback_after`` seconds, the backup voice reads it and Rose
says which part broke. Every sentence passes the English check first.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import subprocess
import sys
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, Callable, Protocol

import numpy as np

from ..core import paths
from ..core.english import ensure_english

log = logging.getLogger("rose.tts")

VOICE_BASE = "https://huggingface.co/rhasspy/piper-voices/resolve/main"
# The Windows backup voice reads its text from this variable, never from the
# command line (PowerShell treats several Unicode quote marks as quotes).
SAY_VAR = "ROSE_SAY_TEXT"


class Synth(Protocol):
    rate: int

    async def synth(self, text: str) -> np.ndarray: ...


def english_voice(name: str) -> str:
    if not name.startswith("en_"):
        log.warning("Voice %s is not English; using en_US-amy-medium.", name)
        return "en_US-amy-medium"
    return name


def voice_files(name: str) -> tuple[Path, Path]:
    folder = paths.data_dir() / "voices"
    return folder / f"{name}.onnx", folder / f"{name}.onnx.json"


def download_voice(name: str) -> Path:
    """Fetch a Piper voice once (about 60 MB) into Rose's data folder."""
    name = english_voice(name)
    model, cfg = voice_files(name)
    if model.exists() and cfg.exists():
        return model
    lang_region, speaker, quality = name.split("-", 2)
    lang = lang_region.split("_")[0]
    url = f"{VOICE_BASE}/{lang}/{lang_region}/{speaker}/{quality}/{name}"
    model.parent.mkdir(parents=True, exist_ok=True)
    for src, dst in ((url + ".onnx.json", cfg), (url + ".onnx", model)):
        tmp = dst.with_suffix(dst.suffix + ".part")
        urllib.request.urlretrieve(src, tmp)  # noqa: S310 - fixed https host
        tmp.replace(dst)
    return model


class PiperSynth:
    def __init__(self, voice: str = "en_US-amy-medium") -> None:
        self.voice_name = english_voice(voice)
        self._voice = None
        self.rate = 22050

    def load(self) -> None:
        if self._voice is not None:
            return
        try:
            from piper_tts import PiperVoice  # piper-tts 1.4 and newer
        except ImportError:
            from piper import PiperVoice

        model = download_voice(self.voice_name)
        self._voice = PiperVoice.load(str(model))
        self.rate = int(self._voice.config.sample_rate)

    def _run(self, text: str) -> np.ndarray:
        self.load()
        voice = self._voice
        pieces: list[np.ndarray] = []
        if hasattr(voice, "synthesize") and not hasattr(voice, "synthesize_stream_raw"):
            for chunk in voice.synthesize(text):  # piper-tts >= 1.3
                audio = getattr(chunk, "audio_float_array", None)
                if audio is None:
                    audio = np.asarray(chunk.audio_int16_array, dtype=np.float32) / 32768.0
                pieces.append(np.asarray(audio, dtype=np.float32))
        else:  # piper-tts 1.2
            for raw in voice.synthesize_stream_raw(text):
                pieces.append(np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0)
        return np.concatenate(pieces) if pieces else np.zeros(1, dtype=np.float32)

    async def synth(self, text: str) -> np.ndarray:
        return await asyncio.get_running_loop().run_in_executor(None, self._run, text)


class SystemVoice:
    """The backup voice: the operating system's own English speech."""

    def __init__(self) -> None:
        self._proc: subprocess.Popen[bytes] | None = None

    @staticmethod
    def available() -> str:
        if sys.platform.startswith("win"):
            return "windows-speech"
        for cmd in ("espeak-ng", "espeak", "spd-say"):
            if shutil.which(cmd):
                return cmd
        return ""

    def command(self, text: str) -> list[str] | None:
        """The backup voice's command. The text is never part of a script, and
        after ``--`` it can't be taken for an option; on Windows it goes in
        through the environment (see ``environment``)."""
        engine = self.available()
        if engine == "windows-speech":
            script = (
                "Add-Type -AssemblyName System.Speech;"
                "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
                "$v=$s.GetInstalledVoices()|Where-Object{$_.VoiceInfo.Culture.Name -like 'en-*'}|Select-Object -First 1;"
                "if($v){$s.SelectVoice($v.VoiceInfo.Name)};"
                f"$s.Speak([string]$env:{SAY_VAR})"
            )
            return ["powershell", "-NoProfile", "-NonInteractive", "-Command", script]
        if engine in ("espeak-ng", "espeak"):
            return [engine, "-v", "en-us", "-s", "170", "--", text]
        if engine == "spd-say":
            return ["spd-say", "-w", "-l", "en", "--", text]
        return None

    def environment(self, text: str) -> dict[str, str] | None:
        if self.available() == "windows-speech":
            return {**os.environ, SAY_VAR: text}
        return None

    async def speak(self, text: str) -> bool:
        text = text.replace("\x00", "")  # a NUL can't go in an argument or a variable
        cmd = self.command(text)
        if not cmd:
            return False
        self._proc = subprocess.Popen(cmd, env=self.environment(text),  # noqa: S603
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        code = await asyncio.get_running_loop().run_in_executor(None, self._proc.wait)
        self._proc = None
        return code == 0

    def stop(self) -> None:
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()


Translate = Callable[[str], Awaitable[str]]
Notify = Callable[[str, str], Awaitable[None]]


@dataclass
class _Item:
    text: str
    done: asyncio.Future[bool]
    audio: asyncio.Future[np.ndarray]


class SpeechOut:
    def __init__(
        self,
        synth: Synth,
        player,  # noqa: ANN001 - audio.Player
        backup: SystemVoice | None = None,
        fallback_after: float = 2.0,
        translate: Translate | None = None,
        on_problem: Notify | None = None,
        allowed: Callable[[], bool] = lambda: True,
    ) -> None:
        self.synth = synth
        self.player = player
        self.backup = backup or SystemVoice()
        self.fallback_after = fallback_after
        self.translate = translate
        self.on_problem = on_problem
        self.allowed = allowed
        self._queue: asyncio.Queue[_Item] = asyncio.Queue()
        self._worker: asyncio.Task[None] | None = None
        self._cut = False
        self.speaking = False
        self.cache: dict[str, np.ndarray] = {}

    def start(self) -> None:
        if self._worker is None:
            self._worker = asyncio.get_running_loop().create_task(self._run())

    async def close(self) -> None:
        if self._worker:
            self._worker.cancel()

    async def say(self, text: str, wait: bool = True) -> bool:
        """Queue a sentence. Returns True if it was heard in full."""
        self.start()
        text = text.strip()
        if not text or not self.allowed():
            return False
        safe, _changed = await ensure_english(text, self.translate)
        fut: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
        self._cut = False
        # Start making the audio now, so it is ready by the time the sentence
        # before it has finished playing.
        audio = asyncio.ensure_future(self._make(safe))
        await self._queue.put(_Item(safe, fut, audio))
        return await fut if wait else True

    def stop(self) -> None:
        """Stop talking now and drop anything queued (you talked over her)."""
        self._cut = True
        self.player.stop()
        self.backup.stop()
        while not self._queue.empty():
            item = self._queue.get_nowait()
            item.audio.cancel()
            if not item.done.done():
                item.done.set_result(False)

    async def preload(self, *phrases: str) -> None:
        for p in phrases:
            try:
                self.cache[p] = await self.synth.synth(p)
            except Exception:  # noqa: BLE001
                log.exception("Could not prepare phrase %r", p)

    async def _make(self, text: str) -> np.ndarray:
        if text in self.cache:
            return self.cache[text]
        return await self.synth.synth(text)

    async def _run(self) -> None:
        while True:
            item = await self._queue.get()
            if self._cut or not self.allowed():
                item.audio.cancel()
                if not item.done.done():
                    item.done.set_result(False)
                continue
            self.speaking = True
            try:
                heard = await self._speak_one(item.text, item.audio)
            finally:
                self.speaking = not self._queue.empty()
            if not item.done.done():
                item.done.set_result(heard)

    async def _speak_one(self, text: str, audio_task: asyncio.Future[np.ndarray]) -> bool:
        problem = ""
        try:
            audio = await asyncio.wait_for(asyncio.shield(audio_task), self.fallback_after)
        except asyncio.TimeoutError:
            problem = "My main voice was too slow, so I used the backup voice."
            audio_task.cancel()
            audio = None
        except Exception as exc:  # noqa: BLE001
            problem = f"My main voice failed ({type(exc).__name__}), so I used the backup voice."
            audio = None
        if audio is not None:
            started = getattr(self.player, "started", None)
            if started is not None:
                started.clear()
            play = asyncio.ensure_future(self.player.play(audio, self.synth.rate))
            if started is not None:
                try:
                    await asyncio.wait_for(asyncio.shield(started.wait()), self.fallback_after)
                except asyncio.TimeoutError:
                    self.player.stop()
                    play.cancel()
                    problem = "The speaker didn't start, so I used the backup voice."
            if not problem:
                try:
                    return bool(await play)
                except Exception as exc:  # noqa: BLE001
                    problem = f"The speaker failed ({type(exc).__name__}), so I used the backup voice."
        if self._cut:
            return False
        ok = await self.backup.speak(text)
        if self.on_problem:
            await self.on_problem("voice", problem if ok else problem + " The backup voice failed too.")
        return ok

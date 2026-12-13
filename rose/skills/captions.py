"""Live captions: English captions over any video or call.

Rose listens to what your computer is playing (not the microphone) and
shows English captions in a band at the bottom of the screen. Speech in
other languages is translated to English by Whisper when captions.translate
is on. Captions are never spoken aloud and never saved: the sound is held
for a few seconds in memory, turned into text, shown, and dropped.

Capture: Linux uses ``parec`` on the default output's monitor (PulseAudio or
PipeWire); Windows uses the ``soundcard`` package's loopback recording.
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib.util
import logging
import shutil
import textwrap
import threading
from typing import Any, Protocol

import numpy as np

from ..core.english import is_english
from ..core.skills import Skill
from ..core.tools import tool

log = logging.getLogger("rose.captions")

RATE = 16000


class CaptionError(RuntimeError):
    """A problem to say aloud, in plain English."""


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------

def monitor_source(sink: str) -> str:
    sink = (sink or "").strip().splitlines()[0].strip() if (sink or "").strip() else ""
    if not sink:
        return ""
    return sink if sink.endswith(".monitor") else f"{sink}.monitor"


def parec_command(source: str) -> list[str]:
    return ["parec", f"--device={source}", "--format=s16le", f"--rate={RATE}", "--channels=1"]


def s16le_to_float(data: bytes, carry: bytes = b"") -> tuple[np.ndarray, bytes]:
    """Raw 16-bit little-endian bytes -> float32 samples, keeping an odd byte for next time."""
    data = carry + data
    usable = len(data) - (len(data) % 2)
    samples = np.frombuffer(data[:usable], dtype="<i2").astype(np.float32) / 32768.0
    return samples, data[usable:]


class Chunker:
    """Collects samples and hands out fixed-length chunks."""

    def __init__(self, seconds: float, rate: int = RATE) -> None:
        self.size = max(1, int(seconds * rate))
        self._parts: list[np.ndarray] = []
        self._have = 0

    def feed(self, samples: np.ndarray) -> list[np.ndarray]:
        samples = np.asarray(samples, dtype=np.float32).reshape(-1)
        if samples.size:
            self._parts.append(samples)
            self._have += samples.size
        out = []
        while self._have >= self.size:
            joined = np.concatenate(self._parts)
            out.append(joined[: self.size])
            rest = joined[self.size:]
            self._parts = [rest] if rest.size else []
            self._have = rest.size
        return out


def chunk_seconds(value: object) -> float:
    try:
        return float(max(3, min(5, int(value))))  # type: ignore[call-overload]
    except (TypeError, ValueError):
        return 4.0


def is_quiet(chunk: np.ndarray, level: float = 0.004) -> bool:
    if chunk.size == 0:
        return True
    return float(np.sqrt(np.mean(chunk.astype(np.float64) ** 2))) < level


_HALLUCINATIONS = ("thank you", "thanks for watching", "you", "subtitles by", "please subscribe", "bye")


def caption_text(raw: str, max_chars: int = 160) -> str:
    """Whisper text -> a caption, or "" if it's empty, a silence hallucination or not English."""
    text = " ".join(str(raw or "").split()).strip()
    bare = text.lower().strip(" .!?,'\"")
    if not bare or bare in _HALLUCINATIONS or set(bare) <= set(". "):
        return ""
    if not is_english(text):
        return ""  # captions are English only
    if len(text) > max_chars:
        text = "..." + text[-max_chars:].split(" ", 1)[-1]
    return text


def wrap_caption(text: str, width: int = 70, max_lines: int = 2) -> str:
    lines = textwrap.wrap(text, width=width) or [""]
    return "\n".join(lines[-max_lines:])


def whisper_options(translate: bool) -> dict[str, Any]:
    """Translate: Whisper hears any language and writes English. Otherwise English speech only."""
    base: dict[str, Any] = {"beam_size": 1, "vad_filter": False, "condition_on_previous_text": False,
                            "without_timestamps": True}
    if translate:
        return {**base, "task": "translate"}  # source language detected; output is English
    return {**base, "task": "transcribe", "language": "en"}


def translate_model_name(name: str) -> str:
    """Translation needs a multilingual model, so "small.en" becomes "small"."""
    name = (name or "base").strip()
    if name.endswith(".en"):
        name = name[:-3]
    if name.startswith("distil-"):
        name = name[len("distil-"):]
    return name or "base"


# ---------------------------------------------------------------------------
# Speech to text
# ---------------------------------------------------------------------------

class CaptionSTT(Protocol):
    async def transcribe(self, audio: np.ndarray) -> str: ...


class TranslatingWhisper:
    """A multilingual Whisper model, loaded on first use, that writes English."""

    def __init__(self, model: str = "base") -> None:
        self.model_name = translate_model_name(model)
        self._model = None
        self._lock = threading.Lock()

    def _load(self) -> None:
        with self._lock:
            if self._model is None:
                from faster_whisper import WhisperModel

                self._model = WhisperModel(self.model_name, device="auto", compute_type="int8")

    def _run(self, audio: np.ndarray) -> str:
        self._load()
        segments, _info = self._model.transcribe(audio.astype(np.float32), **whisper_options(True))  # type: ignore[union-attr]
        return " ".join(s.text for s in segments)

    async def transcribe(self, audio: np.ndarray) -> str:
        return await asyncio.get_running_loop().run_in_executor(None, self._run, audio)


def english_stt(ctx) -> CaptionSTT:  # noqa: ANN001
    """Reuse the voice loop's English-only Whisper if it's running, else load one the same way."""
    from ..voice.stt import WhisperTranscriber

    loop = ctx.extras.get("voice_loop")
    stt = getattr(loop, "stt", None)
    if isinstance(stt, WhisperTranscriber):
        return stt
    return WhisperTranscriber(ctx.settings.get("voice", "stt_model"))


# ---------------------------------------------------------------------------
# Capturing what the computer plays
# ---------------------------------------------------------------------------

class SoundSource(Protocol):
    async def open(self) -> None: ...
    async def read(self) -> np.ndarray | None: ...
    async def close(self) -> None: ...


class LinuxMonitorSource:
    """The default output's monitor, through parec (PulseAudio or PipeWire)."""

    def __init__(self) -> None:
        self.proc: asyncio.subprocess.Process | None = None
        self._carry = b""

    async def open(self) -> None:
        from ..desktop.base import run

        if not shutil.which("parec"):
            raise CaptionError("I need parec for captions. Install pulseaudio-utils, or pipewire-pulse.")
        code, out, _err = await run("pactl", "get-default-sink", timeout=5)
        source = monitor_source(out) if code == 0 else ""
        if not source:
            raise CaptionError("I couldn't find your sound output. I need pactl from PulseAudio or PipeWire.")
        self.proc = await asyncio.create_subprocess_exec(
            *parec_command(source), stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        )

    async def read(self) -> np.ndarray | None:
        if self.proc is None or self.proc.stdout is None:
            return None
        data = await self.proc.stdout.read(3200)  # about 100 ms
        if not data:
            return None
        samples, self._carry = s16le_to_float(data, self._carry)
        return samples

    async def close(self) -> None:
        proc, self.proc = self.proc, None
        if proc is None or proc.returncode is not None:
            return
        with contextlib.suppress(ProcessLookupError):
            proc.terminate()
        try:
            await asyncio.wait_for(proc.wait(), 2)
        except asyncio.TimeoutError:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()


class WindowsLoopbackSource:
    """The default speaker's loopback, through the soundcard package."""

    def __init__(self) -> None:
        self.queue: asyncio.Queue[np.ndarray | None] = asyncio.Queue(maxsize=100)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    async def open(self) -> None:
        try:
            import soundcard as sc  # type: ignore[import-not-found]
        except Exception:  # noqa: BLE001
            raise CaptionError("I need the soundcard package for captions on Windows: pip install soundcard.") from None
        try:
            speaker = sc.default_speaker()
            mic = sc.get_microphone(id=str(speaker.name), include_loopback=True)
        except Exception:  # noqa: BLE001
            raise CaptionError("I couldn't open your speaker's sound for captions.") from None
        self._loop = asyncio.get_running_loop()
        self._thread = threading.Thread(target=self._record, args=(mic,), daemon=True)
        self._thread.start()

    def _push(self, item: np.ndarray | None) -> None:
        if self.queue.full():
            with contextlib.suppress(asyncio.QueueEmpty):
                self.queue.get_nowait()
        self.queue.put_nowait(item)

    def _record(self, mic) -> None:  # noqa: ANN001
        try:
            with mic.recorder(samplerate=RATE, channels=1) as rec:
                while not self._stop.is_set():
                    data = rec.record(numframes=RATE // 10)
                    mono = np.asarray(data, dtype=np.float32).reshape(len(data), -1).mean(axis=1)
                    if self._loop:
                        self._loop.call_soon_threadsafe(self._push, mono)
        except Exception:  # noqa: BLE001
            log.exception("Loopback capture stopped")
        finally:
            if self._loop and not self._loop.is_closed():
                with contextlib.suppress(RuntimeError):
                    self._loop.call_soon_threadsafe(self._push, None)

    async def read(self) -> np.ndarray | None:
        return await self.queue.get()

    async def close(self) -> None:
        self._stop.set()
        if self._thread is not None:
            await asyncio.to_thread(self._thread.join, 2)
            self._thread = None


# ---------------------------------------------------------------------------
# Showing captions
# ---------------------------------------------------------------------------

class CaptionOverlay:
    """A black, see-through band at the bottom of the screen with big white text.

    Uses the notch's Tk thread when there is one; otherwise captions go to
    the notch panel as text."""

    def __init__(self, ctx, font_size: int = 26) -> None:  # noqa: ANN001
        self.ctx = ctx
        self.font_size = max(12, min(64, int(font_size)))
        self.tk_call = ctx.extras.get("tk_call")
        self.win: Any = None
        self.label: Any = None

    @property
    def uses_tk(self) -> bool:
        return callable(self.tk_call)

    def open(self) -> None:
        if self.uses_tk:
            self.tk_call(self._build)

    def _build(self, root) -> None:  # noqa: ANN001
        import tkinter as tk

        win = tk.Toplevel(root)
        win.overrideredirect(True)
        win.configure(bg="black")
        with contextlib.suppress(Exception):
            win.attributes("-topmost", True)
        with contextlib.suppress(Exception):
            win.attributes("-alpha", 0.78)
        sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
        height = self.font_size * 4
        win.geometry(f"{sw}x{height}+0+{max(0, sh - height - 70)}")
        label = tk.Label(win, text="", fg="white", bg="black", font=("Sans", self.font_size, "bold"),
                         wraplength=max(200, sw - 120), justify="center")
        label.pack(expand=True, fill="both", padx=40)
        self.win, self.label = win, label

    def show(self, text: str) -> None:
        if self.uses_tk:
            def update(_root) -> None:  # noqa: ANN001
                if self.label is not None:
                    self.label.config(text=text)

            self.tk_call(update)
        else:
            self.ctx.show("captions", text)

    def close(self) -> None:
        if self.uses_tk:
            def destroy(_root) -> None:  # noqa: ANN001
                win, self.win, self.label = self.win, None, None
                if win is not None:
                    win.destroy()

            self.tk_call(destroy)
        else:
            self.ctx.show("captions", "")


# ---------------------------------------------------------------------------
# The skill
# ---------------------------------------------------------------------------

class Captions(Skill):
    name = "captions"
    description = "English captions for whatever the computer is playing."
    platforms = ("linux", "windows")

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.task: asyncio.Task | None = None
        self.overlay: CaptionOverlay | None = None
        self.source: SoundSource | None = None
        self.stt: CaptionSTT | None = None
        self.last = ""

    def _setting(self, key: str, default):  # noqa: ANN001, ANN205
        try:
            return self.ctx.settings.get("captions", key)
        except Exception:  # noqa: BLE001
            return default

    @property
    def running(self) -> bool:
        return self.task is not None and not self.task.done()

    def make_source(self) -> SoundSource:
        return WindowsLoopbackSource() if self.ctx.platform == "windows" else LinuxMonitorSource()

    def make_stt(self) -> CaptionSTT:
        if bool(self._setting("translate", True)):
            return TranslatingWhisper(str(self._setting("model", "base")))
        return english_stt(self.ctx)

    async def stop(self) -> None:
        await self._halt()

    # -- the pipeline -----------------------------------------------------------
    async def _run(self, source: SoundSource, stt: CaptionSTT, overlay: CaptionOverlay) -> None:
        chunker = Chunker(chunk_seconds(self._setting("chunk_seconds", 4)))
        latest: asyncio.Queue[np.ndarray] = asyncio.Queue(maxsize=1)

        async def capture() -> None:
            while True:
                samples = await source.read()
                if samples is None:
                    return
                for chunk in chunker.feed(samples):
                    if latest.full():  # captions fell behind: skip to the newest sound
                        with contextlib.suppress(asyncio.QueueEmpty):
                            latest.get_nowait()
                    latest.put_nowait(chunk)

        async def caption() -> None:
            quiet = 0
            while True:
                chunk = await latest.get()
                if is_quiet(chunk):
                    quiet += 1
                    if quiet == 2 and self.last:
                        self.last = ""
                        overlay.show("")
                    continue
                quiet = 0
                try:
                    text = caption_text(await stt.transcribe(chunk))
                except Exception:  # noqa: BLE001
                    log.exception("Caption transcription failed")
                    continue
                if text:
                    self.last = text
                    overlay.show(wrap_caption(text))

        cap = asyncio.ensure_future(capture())
        sub = asyncio.ensure_future(caption())
        try:
            await cap  # ends when the sound capture stops
            self.ctx.show("captions", "Captions stopped: the sound capture ended.")
        finally:
            sub.cancel()
            cap.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await asyncio.gather(cap, sub, return_exceptions=True)
            with contextlib.suppress(Exception):
                await source.close()
            with contextlib.suppress(Exception):
                overlay.close()

    async def _halt(self) -> None:
        task, self.task = self.task, None
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        self.last = ""

    # -- tools ----------------------------------------------------------------
    @tool("captions_on", "Show live English captions for whatever the computer is playing (videos, calls). "
                         "Captions are only shown on screen, never read aloud or saved.")
    async def captions_on(self) -> str:
        if self.running:
            return "Captions are already on."
        if self.ctx.platform not in ("linux", "windows"):
            return "Live captions work on Linux and Windows only."
        if importlib.util.find_spec("faster_whisper") is None:
            return "I need the faster-whisper package for captions: pip install faster-whisper."
        source = self.make_source()
        try:
            await source.open()
        except CaptionError as exc:
            return str(exc)
        except Exception:  # noqa: BLE001
            log.exception("Caption capture failed to start")
            return "I couldn't start listening to your computer's sound for captions."
        overlay = CaptionOverlay(self.ctx, int(self._setting("font_size", 26)))
        overlay.open()
        self.overlay, self.source, self.stt = overlay, source, self.make_stt()
        self.task = self.ctx.task(self._run(source, self.stt, overlay))
        self.ctx.activity.record("captions", "Live captions on")
        where = "at the bottom of the screen" if overlay.uses_tk else "in my panel"
        lang = " Other languages are translated to English." if self._setting("translate", True) else ""
        return f"Captions are on, {where}.{lang} The first line takes a few seconds."

    @tool("captions_off", "Turn off live captions.")
    async def captions_off(self) -> str:
        if not self.running:
            self.task = None
            return "Captions are already off."
        await self._halt()
        self.ctx.activity.record("captions", "Live captions off")
        return "Captions are off."

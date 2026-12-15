"""Start Rose: load the speech model, open the mic and the window, and listen."""

from __future__ import annotations

import asyncio
import logging
import signal
import sys
from logging.handlers import RotatingFileHandler
from typing import Any

from . import tools as toolmod
from . import voices
from .assistant import Rose
from .audio import Microphone, Segmenter
from .brain import Gemini
from .config import data_dir
from .secrets import RedactingFormatter, find_key
from .stt import Whisper
from .tts import Voice

log = logging.getLogger("rose")


def setup_logging(secret: str, verbose: bool = False) -> None:
    data_dir().mkdir(parents=True, exist_ok=True)
    fmt = "%(asctime)s %(levelname)s %(name)s: %(message)s"
    root = logging.getLogger()
    root.handlers.clear()
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    fh = RotatingFileHandler(data_dir() / "rose.log", maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    fh.setFormatter(RedactingFormatter(fmt, secret))
    sh = logging.StreamHandler(sys.stderr)
    sh.setFormatter(RedactingFormatter("%(levelname)s %(name)s: %(message)s", secret))
    sh.setLevel(logging.INFO)
    root.addHandler(fh)
    root.addHandler(sh)
    for noisy in ("httpx", "httpcore", "faster_whisper", "aiohttp.access"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


async def natural_voice(voice: Voice, settings: dict[str, Any]) -> None:
    """Get Rose's natural voice ready: load it, or download it once (about 60 MB) the first time."""
    loop = asyncio.get_running_loop()
    if voice.natural:
        await loop.run_in_executor(None, voice.warm_up)
        return
    if settings["piper_voice"] or voices.piper() is None:
        return  # a custom voice file that's missing, or no Piper: keep the fallback voice
    name = settings["voice"] or voices.DEFAULT_VOICE
    print(f"Downloading Rose's natural voice ({name}, about 60 MB, once)…", flush=True)
    try:
        got, _path = await loop.run_in_executor(None, voices.download, name)
    except Exception as exc:  # noqa: BLE001
        log.warning("Couldn't download the voice %s (%s). Rose will use %s for now; try `rose voice`.",
                    name, exc, voice.backend)
        return
    voice.settings["voice"] = got
    if voice.reload() == "piper":
        await loop.run_in_executor(None, voice.warm_up)
        log.info("Rose's natural voice is ready.")


async def run(settings: dict[str, Any], voice_on: bool = True, ui_on: bool = True) -> None:
    key, _where = find_key()
    setup_logging(key)
    loop = asyncio.get_running_loop()

    rose: Rose | None = None

    async def say(text: str) -> None:
        if rose is not None:
            await rose.announce(text)

    brain = Gemini(key, settings["gemini_model"], settings["owner_name"], settings["think"], toolmod.build(say))
    stt = Whisper(settings["stt_model"], settings["stt_device"], settings["wake_word"])
    window = None
    events: list[dict[str, Any]] = []

    def emit(e: dict[str, Any]) -> None:
        if window is not None:
            window.emit(e)
        if e["type"] in ("you", "rose", "error") or (e["type"] == "heard" and e.get("text")):
            log.info("%s: %s", e["type"], e.get("text", ""))
        events.append(e)
        del events[:-5]

    voice = Voice.from_settings(settings)
    rose = Rose(settings, brain, stt, voice, emit)

    if ui_on and settings["ui"]:
        from .web import Window

        window = Window(settings["ui_port"], lambda t: rose.answer(t, typed=True), rose.toggle_mute, brain.forget)
        try:
            await window.start()
            print(f"Rose's window: {window.url}", flush=True)
            window.open()
        except OSError as exc:
            log.warning("Couldn't open Rose's window on port %s (%s). Carrying on without it.",
                        settings["ui_port"], exc)
            window = None

    mic = None
    workers: list[asyncio.Task[Any]] = []
    if settings["speak"]:
        workers.append(loop.create_task(natural_voice(voice, settings)))
    if voice_on:
        print("Loading the speech model (the first time it downloads, about 150 MB)…", flush=True)
        await loop.run_in_executor(None, stt.load)
        seg = Segmenter(settings["mic_sensitivity"])
        last_level = [0.0]

        def on_frame(frame: Any) -> None:
            audio = seg.feed(frame)
            now = loop.time()
            if window is not None and now - last_level[0] > 0.08:
                last_level[0] = now
                window.emit({"type": "level", "value": round(seg.level, 2)})
            if audio is not None:
                rose.utterance(audio)

        mic = Microphone(settings["mic_device"], on_frame)
        try:
            name = mic.start(loop)
        except Exception as exc:  # noqa: BLE001
            log.error("Couldn't open the microphone: %s. Run `rose devices` and set mic_device.", exc)
            emit({"type": "error", "text": f"Couldn't open the microphone: {exc}"})
            mic = None
        else:
            rose.mic = mic
            print(f"Listening on {name}. Say “{settings['wake_word'].capitalize()}, what time is it?”", flush=True)
        workers.append(loop.create_task(rose.worker()))

    async def tick() -> None:
        while True:
            await asyncio.sleep(0.5)
            if rose.state == "listening" and not rose.awake() and not rose.busy.locked():
                rose.set_state(rose.rest_state())

    workers.append(loop.create_task(tick()))
    rose.set_state("asleep" if mic is not None else "listening")
    if mic is None:
        rose.follow_until = float("inf")  # no mic: typed questions only, no wake word needed

    stop = asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except (NotImplementedError, RuntimeError):
            pass
    try:
        await stop.wait()
    finally:
        for w in workers:
            w.cancel()
        if mic is not None:
            mic.stop()
        if window is not None:
            await window.stop()
        await brain.close()

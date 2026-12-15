"""rose run | chat | ask | key | check | models | voice | say | mic-test | devices"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import importlib
import shutil
import sys
import time

from . import __version__
from .config import data_dir, load_settings, settings_file
from .secrets import KEY_NAME, find_key, loose_permissions, save_key


def need_key() -> str:
    key, _ = find_key()
    if not key:
        print("No Gemini key on this laptop yet. Run:  rose key", file=sys.stderr)
        sys.exit(2)
    return key


def cmd_key(_a: argparse.Namespace) -> None:
    print("Paste your Gemini API key. What you type is hidden and saved only on this laptop.")
    value = getpass.getpass("Key: ")
    try:
        path = save_key(value)
    except ValueError as exc:
        print(exc)
        sys.exit(1)
    print(f"Saved in {path} (only your user can read it).")


async def _chat(question: str | None) -> None:
    from . import tools
    from .brain import BrainError, Gemini

    s = load_settings()
    brain = Gemini(need_key(), s["gemini_model"], s["owner_name"], s["think"], tools.build())
    try:
        if question is not None:
            print(await brain.ask(question))
            return
        print("Type to Rose. Empty line or Ctrl+D to quit.")
        while True:
            try:
                line = await asyncio.get_running_loop().run_in_executor(None, input, "you> ")
            except EOFError:
                break
            if not line.strip():
                break
            t = time.perf_counter()
            try:
                print(f"rose> {await brain.ask(line)}  ({time.perf_counter() - t:.1f}s)")
            except BrainError as exc:
                print(f"rose> {exc}")
    finally:
        await brain.close()


async def _models() -> None:
    from .brain import Gemini, best_model

    s = load_settings()
    brain = Gemini(need_key(), s["gemini_model"])
    try:
        names = sorted(n.removeprefix("models/") for n in await brain.list_models())
    finally:
        await brain.close()
    if not names:
        print("Couldn't get the model list from Google. Check the internet connection and `rose key`.")
        return
    pick = best_model(names)
    for n in names:
        mark = "*" if n == s["gemini_model"] else ("+" if n == pick else " ")
        print(f"{mark} {n}")
    print(f"* = your setting ({s['gemini_model']})" + ("" if s["gemini_model"] in names else ", NOT available to your key"))
    print(f"+ = what Rose would switch to: {pick}" if pick and pick != s["gemini_model"] else "")
    print(f"To choose one, set gemini_model = \"...\" in {settings_file()}")


async def _model_check() -> tuple[bool, str]:
    """Ask Gemini one tiny question with the configured model. Returns (worked, what happened)."""
    from .brain import BrainError, Gemini

    s = load_settings()
    key, _ = find_key()
    brain = Gemini(key, s["gemini_model"])
    try:
        await brain.ask("Reply with the single word: ok")
    except BrainError as exc:
        return False, str(exc)
    finally:
        await brain.close()
    if brain.switched_from:
        return True, (f"{brain.switched_from} isn't available to your key, so Rose uses {brain.model}. "
                      f"Set gemini_model = \"{brain.model}\" in rose.toml to make that stick.")
    return True, f"{brain.model} answered"


def cmd_voice(a: argparse.Namespace) -> None:
    from . import voices

    s = load_settings()
    if a.list:
        for name, what in voices.VOICES.items():
            have = "downloaded" if voices.voice_file(name).exists() else ""
            mark = "*" if name == s["voice"] else " "
            print(f"{mark} {name:<26} {what}  {have}")
        print("Choose one with:  rose voice <name>")
        return
    name = a.name or s["voice"] or voices.DEFAULT_VOICE
    if voices.piper() is None:
        print("Piper isn't installed in Rose's environment. Run install/install.sh again.")
        sys.exit(1)
    print(f"Getting the {name} voice (about 60 MB the first time; it then works offline)…", flush=True)
    try:
        name, path = voices.download(name)
    except Exception as exc:  # noqa: BLE001
        print(f"Couldn't get that voice: {exc}")
        sys.exit(1)
    if name != s["voice"]:
        voices.set_voice_setting(name, settings_file())
        print(f"Set voice = \"{name}\" in {settings_file()}")
    if s["piper_voice"]:
        print("Note: piper_voice is set in rose.toml and takes priority. Clear it to use this voice.")
    print(f"Ready: {path}")
    asyncio.run(_say(f"Hi{', ' + s['owner_name'] if s['owner_name'] else ''}. I'm Rose. This is my new voice."))


async def _say(text: str) -> None:
    from .tts import Voice

    v = Voice.from_settings(load_settings())
    print(f"Speaking with {v.describe()}")
    await v.say(text)


def cmd_devices(_a: argparse.Namespace) -> None:
    import sounddevice as sd

    default_in = sd.default.device[0]
    for i, d in enumerate(sd.query_devices()):
        if d["max_input_channels"] > 0:
            mark = "*" if i == default_in else " "
            print(f"{mark} {i:>2}  {d['name']}  ({int(d['default_samplerate'])} Hz)")
    print("* = default. Put the number or part of the name in mic_device in", settings_file())


def cmd_mic_test(a: argparse.Namespace) -> None:
    """Record a few seconds, show the level live, then transcribe. Proves the mic and Whisper work."""
    import numpy as np

    from .audio import Microphone, Segmenter, rms
    from .stt import Whisper

    s = load_settings()
    stt = Whisper(s["stt_model"], s["stt_device"], s["wake_word"])
    print("Loading the speech model…", flush=True)
    t = time.perf_counter()
    stt.load()
    print(f"Ready in {time.perf_counter() - t:.1f}s on the {stt.device.upper()}. Speak now for {a.seconds} seconds.")
    frames: list[np.ndarray] = []
    seg = Segmenter(s["mic_sensitivity"])

    async def record() -> str:
        loop = asyncio.get_running_loop()

        def on_frame(f: np.ndarray) -> None:
            frames.append(f)
            seg.feed(f)
            bar = "#" * int(min(1.0, rms(f) * 20) * 40)
            print(f"\r  level |{bar:<40}| {'speech' if seg.active else '      '}", end="", flush=True)

        mic = Microphone(s["mic_device"], on_frame)
        name = mic.start(loop)
        print(f"Mic: {name}")
        await asyncio.sleep(a.seconds)
        mic.stop()
        print()
        return name

    asyncio.run(record())
    audio = np.concatenate(frames) if frames else np.zeros(0, dtype=np.float32)
    peak = float(np.abs(audio).max()) if audio.size else 0.0
    print(f"Recorded {audio.size / 16000:.1f}s, peak level {peak:.2f}.")
    if peak < 0.01:
        print("That's nearly silent: the mic may be muted or the wrong one. Try `rose devices`.")
    text = stt._run(audio)
    print(f"Whisper heard: “{text}”  ({stt.last_seconds:.1f}s)" if text else "Whisper heard no words.")


def cmd_check(_a: argparse.Namespace) -> None:
    ok = True

    def line(good: bool, what: str, note: str = "") -> None:
        nonlocal ok
        ok = ok and good
        print(f"  {'ok ' if good else 'NO '} {what}{(': ' + note) if note else ''}")

    print(f"Rose {__version__}")
    line(sys.version_info >= (3, 11), "Python", sys.version.split()[0])
    for mod in ("numpy", "sounddevice", "faster_whisper", "httpx", "aiohttp"):
        try:
            importlib.import_module(mod)
            line(True, mod)
        except Exception as exc:  # noqa: BLE001
            line(False, mod, str(exc).splitlines()[0][:100])
    key, where = find_key()
    line(bool(key), "Gemini key", f"found ({where})" if key else "missing, run `rose key`")
    from pathlib import Path

    if key and where not in ("environment",) and loose_permissions(Path(where)):
        line(False, "key file permissions", f"others can read it; run chmod 600 {where}")
    try:
        import sounddevice as sd

        dev = sd.query_devices(kind="input")
        line(True, "microphone", dev["name"])
    except Exception as exc:  # noqa: BLE001
        line(False, "microphone", str(exc).splitlines()[0][:100])
    from .tts import Voice

    v = Voice.from_settings(load_settings())
    line(v.backend != "none", "voice", v.describe() if v.backend != "none" else "none yet, run `rose voice`")
    if v.natural:
        try:
            v.warm_up()
            line(v.natural, "voice loads", "" if v.natural else "the voice file is damaged; run `rose voice`")
        except Exception as exc:  # noqa: BLE001
            line(False, "voice loads", str(exc)[:100])
    if key:
        good, what = asyncio.run(_model_check())
        line(good, "Gemini model", what)
    line(True, "playerctl (music control)", "found" if shutil.which("playerctl") else "not installed (optional)")
    print(f"  Settings: {settings_file()}  Log: {data_dir() / 'rose.log'}")
    sys.exit(0 if ok else 1)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="rose", description="Rose, your voice assistant.")
    p.add_argument("--version", action="version", version=f"rose {__version__}")
    sub = p.add_subparsers(dest="cmd")
    r = sub.add_parser("run", help="start Rose (voice + window)")
    r.add_argument("--no-voice", action="store_true", help="no microphone, typing only")
    r.add_argument("--no-window", action="store_true", help="no window")
    sub.add_parser("chat", help="type to Rose in the terminal")
    q = sub.add_parser("ask", help="ask one question and print the answer")
    q.add_argument("question", nargs="+")
    sub.add_parser("key", help=f"save your {KEY_NAME} on this laptop (hidden input)")
    sub.add_parser("check", help="check that everything Rose needs is there (asks Gemini one tiny question)")
    sub.add_parser("models", help="list the Gemini models your key can use")
    v = sub.add_parser("voice", help="download and switch to a natural voice (runs on this laptop)")
    v.add_argument("name", nargs="?", help="a voice from `rose voice --list`")
    v.add_argument("--list", action="store_true", help="show the voices")
    sy = sub.add_parser("say", help="say something out loud, to test the voice")
    sy.add_argument("text", nargs="+")
    m = sub.add_parser("mic-test", help="record a few seconds and show what Whisper hears")
    m.add_argument("--seconds", type=float, default=5.0)
    sub.add_parser("devices", help="list microphones")
    a = p.parse_args(argv)

    if a.cmd in (None, "run"):
        need_key()
        from .app import run

        s = load_settings()
        try:
            asyncio.run(run(s, voice_on=not getattr(a, "no_voice", False), ui_on=not getattr(a, "no_window", False)))
        except KeyboardInterrupt:
            pass
    elif a.cmd == "chat":
        asyncio.run(_chat(None))
    elif a.cmd == "ask":
        asyncio.run(_chat(" ".join(a.question)))
    elif a.cmd == "key":
        cmd_key(a)
    elif a.cmd == "check":
        cmd_check(a)
    elif a.cmd == "models":
        asyncio.run(_models())
    elif a.cmd == "voice":
        cmd_voice(a)
    elif a.cmd == "say":
        asyncio.run(_say(" ".join(a.text)))
    elif a.cmd == "mic-test":
        cmd_mic_test(a)
    elif a.cmd == "devices":
        cmd_devices(a)


if __name__ == "__main__":
    main()

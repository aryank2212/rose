"""Command line: ``rose`` (or ``python -m rose``).

    rose                  start Rose
    rose --no-voice       start without the microphone (messaging, phone, skills)
    rose settings         open the settings window (the only place owner switches change)
    rose check            run the self-check and print what needs fixing
    rose enroll           record your voice so Rose only obeys you
    rose pair             show the pairing code for the WhatsApp Web extension
    rose import-chats F   learn how you write from a WhatsApp .txt export or an Instagram message_1.json
    rose ask "question"   ask Rose something by typing
    rose voice            download the English voice now
    rose enroll --name N  record a guest's voice (a family member or friend) for guest mode
    rose google-login     sign in to Google once, for Calendar and Gmail
    rose plugins          list installed shared skills
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import sys
from collections.abc import Iterator
from pathlib import Path


def _setup_logging(verbose: bool) -> None:
    from .core import paths

    paths.ensure_dirs()
    handlers: list[logging.Handler] = [logging.FileHandler(paths.data_dir() / "rose.log", encoding="utf-8")]
    if verbose:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.DEBUG if verbose else logging.INFO, handlers=handlers,
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")


def cmd_run(args: argparse.Namespace) -> int:
    from .app import run

    try:
        asyncio.run(run(voice=not args.no_voice, ui=not args.no_ui))
    except KeyboardInterrupt:
        pass
    return 0


def cmd_settings(_args: argparse.Namespace) -> int:
    from .ui.settings_window import main

    return main()


@contextlib.contextmanager
def _no_send_later() -> Iterator[None]:
    """Set up messaging without the send-later scheduler.

    One-shot commands (check) may run while Rose itself is running; a second
    scheduler would send due messages twice.
    """
    from .messaging.hub import MessagingHub

    original = MessagingHub.start
    MessagingHub.start = lambda self: None  # type: ignore[method-assign]
    try:
        yield
    finally:
        MessagingHub.start = original  # type: ignore[method-assign]


def cmd_check(_args: argparse.Namespace) -> int:
    from .app import Rose
    from .core.settings import Settings
    from .skills.selfcheck import run_checks

    async def go() -> int:
        rose = Rose(Settings.load())
        rose._desktop()  # noqa: SLF001
        with _no_send_later():
            await rose._messaging()  # noqa: SLF001
        await rose.skills.load_builtin()
        checks = await run_checks(rose.ctx)
        for c in checks:
            print(f"{'OK  ' if c.ok else 'FIX '} {c.name}: {c.detail}")
        await rose.stop()
        return 0 if all(c.ok for c in checks) else 1

    return asyncio.run(go())


def cmd_enroll(args: argparse.Namespace) -> int:
    import numpy as np
    import sounddevice as sd

    from .voice.speaker import VoiceID

    lines = [
        "Rose, what's the weather like today?",
        "Open Firefox and play some music.",
        "Read me my new messages, please.",
    ]
    clips = []
    for i, line in enumerate(lines, 1):
        input(f"\n{i}/3  Press Enter, then read aloud: \"{line}\"")
        audio = sd.rec(int(5 * 16000), samplerate=16000, channels=1, dtype="float32")
        sd.wait()
        clips.append(np.asarray(audio[:, 0]))
        print("   Got it.")
    name = (getattr(args, "name", "") or "").strip()
    VoiceID().enroll(clips, name=name)
    if name:
        print(f"\nDone. Rose knows {name}'s voice now. Turn on guest mode to let them ask her things.")
    else:
        print("\nDone. Rose will now only obey your voice. Run this again any time to redo it.")
    return 0


def cmd_google_login(_args: argparse.Namespace) -> int:
    from .core.google import login, save_secret
    from .core.settings import Settings

    s = Settings.load()
    cid, csec = s.secret("GOOGLE_CLIENT_ID"), s.secret("GOOGLE_CLIENT_SECRET")
    if not cid or not csec:
        print("First make an OAuth client in Google Cloud (type: Desktop app), turn on the Calendar and "
              "Gmail APIs, and put GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET in secrets.env.")
        return 1
    save_secret("GOOGLE_REFRESH_TOKEN", login(cid, csec))
    print("Signed in. Rose can read your calendar and mail now; every change still asks you first.")
    return 0


def cmd_plugins(_args: argparse.Namespace) -> int:
    from .core.paths import skills_dir

    folder = skills_dir() / "plugins"
    files = sorted(folder.glob("*.py")) if folder.is_dir() else []
    if not files:
        print("No shared skills installed. Ask Rose to browse plugins.")
    for f in files:
        print(f"  {f.stem}")
    return 0


def cmd_pair(_args: argparse.Namespace) -> int:
    from .core.settings import Settings
    from .messaging.bridge import pairing_code

    port = Settings.load().get("messaging", "bridge_port")
    print(f"Pairing code: {pairing_code()}")
    print(f"In the Rose extension's options, enter port {port} and this code.")
    return 0


def cmd_import(args: argparse.Namespace) -> int:
    from .core.context import Context
    from .core.settings import Settings
    from .messaging.hub import MessagingHub
    from .messaging.store import Store
    from .messaging.style import parse_instagram_export, parse_whatsapp_export

    path = Path(args.file).expanduser()
    if not path.exists():
        print(f"I can't find {path}.")
        return 1
    settings = Settings.load()
    me = args.me or settings.get("owner", "name")
    is_json = path.suffix.lower() == ".json"
    chats = parse_instagram_export(path, me) if is_json else parse_whatsapp_export(path, me)
    app = "instagram" if is_json else "whatsapp"

    # Only the local store is needed: no server, no GOWA, and no send-later
    # scheduler (Rose may be running and would send due messages twice).
    store = Store()
    hub = MessagingHub(Context(settings=settings), store)
    try:
        for person, rows in chats.items():
            mine = sum(1 for d, _ in rows if d == "out")
            if mine == 0:
                print(f"{person}: none of the messages are from '{me}'. Use --me with your name as the export shows it.")
                continue
            p = hub.learn_from_rows(app, person, rows)
            lang = "Hinglish" if p.language == "hinglish" else "English"
            print(f"{person}: learned from {mine} of your messages. You usually write {lang} to them.")
    finally:
        store.close()
    return 0


def cmd_ask(args: argparse.Namespace) -> int:
    from .app import Rose
    from .core.settings import Settings

    async def go() -> None:
        rose = Rose(Settings.load())
        rose._desktop()  # noqa: SLF001
        await rose.skills.load_builtin()
        rose.ctx.set_screen(lambda kind, text: print(f"[{kind}] {text}") if kind in ("draft", "space") else None)

        async def ask_in_terminal(action) -> bool:  # noqa: ANN001
            answer = await asyncio.to_thread(input, f"Allow this? {action.summary} [y/N] ")
            return answer.strip().lower() in ("y", "yes")

        rose.ctx.guard.add_approver(ask_in_terminal)
        print(await rose.ask_text(" ".join(args.question)))
        await rose.stop()

    asyncio.run(go())
    return 0


def cmd_voice(_args: argparse.Namespace) -> int:
    from .core.settings import Settings
    from .voice.tts import download_voice

    name = Settings.load().get("voice", "tts_voice")
    print(f"Downloaded to {download_voice(name)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="rose", description="Rose, your voice assistant.")
    parser.add_argument("-v", "--verbose", action="store_true", help="print the log to the terminal")
    parser.add_argument("--no-voice", action="store_true", help="start without microphone and speaker")
    parser.add_argument("--no-ui", action="store_true", help="start without the notch")
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("run", help="start Rose (the default)")
    sub.add_parser("settings", help="open the settings window")
    sub.add_parser("check", help="run the self-check")
    enr = sub.add_parser("enroll", help="record your voice (or a guest's with --name)")
    enr.add_argument("--name", default="", help="a guest's name, for guest mode")
    sub.add_parser("google-login", help="sign in to Google for Calendar and Gmail")
    sub.add_parser("plugins", help="list installed shared skills")
    sub.add_parser("pair", help="show the WhatsApp Web extension pairing code")
    imp = sub.add_parser("import-chats", help="learn your writing style from an exported chat")
    imp.add_argument("file")
    imp.add_argument("--me", help="your name exactly as the export shows it")
    ask = sub.add_parser("ask", help="ask Rose by typing")
    ask.add_argument("question", nargs="+")
    sub.add_parser("voice", help="download the English voice")
    args = parser.parse_args(argv)
    _setup_logging(args.verbose)
    handlers = {
        None: cmd_run, "run": cmd_run, "settings": cmd_settings, "check": cmd_check, "enroll": cmd_enroll,
        "pair": cmd_pair, "import-chats": cmd_import, "ask": cmd_ask, "voice": cmd_voice,
        "google-login": cmd_google_login, "plugins": cmd_plugins,
    }
    try:
        return handlers[args.cmd](args)
    except Exception as exc:  # noqa: BLE001 - a plain message beats a traceback
        if args.verbose:
            raise
        print(f"Rose: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())

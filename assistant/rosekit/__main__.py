"""The feature kit's one-time setup commands (``python -m rosekit ...``; inside Rose 1.1 use ``python kit_cli.py``).

    google-login          sign in to Google once, for Calendar and Gmail (only a refresh token is kept, in the
                          kit's secrets.env)
    enroll [--name N]     record your voice for the kit, or a guest's with --name (guest mode)
    plugins               list installed shared skills
    skills                list the kit's skills: which load, which fail, which Rose keeps doing herself
    settings              open the kit's settings window (the only place owner-only switches change)
    import-chats F        learn how you write from a WhatsApp .txt export or an Instagram message_1.json
    check                 a quick offline check of the kit's setup

The first Rose's ``run``, ``pair``, ``ask`` and ``voice`` are gone: in Rose 1.1 the kit runs inside Rose, whose own
WhatsApp, Instagram, voice and windows stay in charge, and the kit never starts a messaging server, the WhatsApp
Web bridge or the send-later scheduler. No command here sends anything.
"""

from __future__ import annotations

import argparse
import contextlib
import importlib
import logging
import pkgutil
import sys
from collections.abc import Iterable, Iterator
from pathlib import Path


def _setup_logging(verbose: bool) -> None:
    from .core import paths

    paths.ensure_dirs()
    handlers: list[logging.Handler] = [logging.FileHandler(paths.data_dir() / "rose-kit-cli.log", encoding="utf-8")]
    if verbose:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.DEBUG if verbose else logging.INFO, handlers=handlers,
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")


@contextlib.contextmanager
def _no_send_later() -> Iterator[None]:
    """The kit's send-later scheduler never starts from a command (Rose may be running)."""
    from .messaging.hub import MessagingHub

    original = MessagingHub.start
    MessagingHub.start = lambda self: None  # type: ignore[method-assign]
    try:
        yield
    finally:
        MessagingHub.start = original  # type: ignore[method-assign]


def cmd_settings(_args: argparse.Namespace) -> int:
    from .ui.settings_window import main

    return main()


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
        print("\nDone. The kit knows your voice now. Run this again any time to redo it.")
    return 0


def cmd_google_login(_args: argparse.Namespace) -> int:
    from .core.google import login, save_secret
    from .core.paths import secrets_file
    from .core.settings import Settings

    s = Settings.load()
    cid, csec = s.secret("GOOGLE_CLIENT_ID"), s.secret("GOOGLE_CLIENT_SECRET")
    if not cid or not csec:
        print("First make an OAuth client in Google Cloud (type: Desktop app), turn on the Calendar and "
              f"Gmail APIs, and put GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET in {secrets_file()}.")
        return 1
    save_secret("GOOGLE_REFRESH_TOKEN", login(cid, csec))
    print("Signed in. Rose can read your calendar and mail now; every change still asks you first, "
          "and she never sends mail.")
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


def scan_skills(skip: Iterable[str] = ()) -> tuple[dict[str, int], dict[str, str], list[str]]:
    """Which built-in skills load (name -> tool count), which fail (name -> why), which are skipped.

    Imports each skill and builds it to count its tools, without starting it: nothing connects anywhere,
    listens or polls."""
    from .core.context import Context
    from .core.settings import Settings
    from .core.skills import _skill_classes
    from .core.tools import collect
    import rosekit.skills as pkg

    skip = set(skip)
    ctx = Context(settings=Settings.load())
    loaded: dict[str, int] = {}
    failed: dict[str, str] = {}
    skipped: list[str] = []
    for info in sorted(pkgutil.iter_modules(pkg.__path__), key=lambda i: i.name):
        if info.name.startswith("_"):
            continue
        if info.name in skip:
            skipped.append(info.name)
            continue
        try:
            module = importlib.import_module(f"rosekit.skills.{info.name}")
            for cls in _skill_classes(module):
                skill = cls(ctx)
                name = skill.name or cls.__name__.lower()
                if skill.platforms and ctx.platform not in skill.platforms:
                    continue
                loaded[name] = len(collect(skill, owner_skill=name))
        except Exception as exc:  # noqa: BLE001 - e.g. a missing optional package
            failed[info.name] = str(exc)[:200]
    return loaded, failed, skipped


def cmd_skills(args: argparse.Namespace) -> int:
    from .core.paths import skills_dir

    loaded, failed, skipped = scan_skills(getattr(args, "skip", ()) or ())
    print(f"{len(loaded)} skills load, with {sum(loaded.values())} tools:")
    for name, n in sorted(loaded.items()):
        print(f"  {name} ({n} tool{'s' if n != 1 else ''})")
    if skipped:
        print("Kept by Rose herself (her own version stays in charge): " + ", ".join(skipped))
    if failed:
        print(f"{len(failed)} failed to load:")
        for name, why in sorted(failed.items()):
            print(f"  {name}: {why}")
    mine = sorted(p.stem for p in skills_dir().glob("*.py") if not p.name.startswith("_")) if skills_dir().is_dir() else []
    if mine:
        print("Your own skills (loaded when Rose starts): " + ", ".join(mine))
    print("(Checked here without starting them. While Rose runs, her log line 'feature kit ready' has the live list.)")
    return 1 if failed else 0


def cmd_check(args: argparse.Namespace) -> int:
    """An offline look at the kit's setup. It never builds the kit's messaging hub (Rose 1.1 doesn't use it)."""
    from .core.paths import secrets_file
    from .core.settings import Settings

    s = Settings.load()
    lines: list[tuple[bool, str, str]] = []
    if s.secret("GOOGLE_CLIENT_ID"):
        ok = bool(s.secret("GOOGLE_REFRESH_TOKEN"))
        lines.append((ok, "Google", "signed in" if ok else "not signed in yet; run: python kit_cli.py google-login"))
    else:
        lines.append((True, "Google", f"not set up (optional: GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET in "
                                      f"{secrets_file()}, then google-login)"))
    contact = bool(str(s.get("owner_only", "emergency_contact") or "").strip())
    lines.append((True, "emergency contact", "set" if contact else "not set (owner-only, in the settings window)"))
    _loaded, failed, _skipped = scan_skills(getattr(args, "skip", ()) or ())
    for name, why in sorted(failed.items()):
        lines.append((False, f"skill {name}", why))
    for ok, name, detail in lines:
        print(f"{'OK  ' if ok else 'FIX '} {name}: {detail}")
    return 0 if all(ok for ok, _n, _d in lines) else 1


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

    # Only the local store: no server, no GOWA, no bridge and no send-later scheduler.
    store = Store()
    try:
        with _no_send_later():
            hub = MessagingHub(Context(settings=settings), store)
            for person, rows in chats.items():
                mine = sum(1 for d, _ in rows if d == "out")
                if mine == 0:
                    print(f"{person}: none of the messages are from '{me}'. Use --me with your name as the export "
                          "shows it.")
                    continue
                p = hub.learn_from_rows(app, person, rows)
                lang = "Hinglish" if p.language == "hinglish" else "English"
                print(f"{person}: learned from {mine} of your messages. You usually write {lang} to them.")
    finally:
        store.close()
    return 0


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="kit_cli.py", description="One-time setup for Rose's feature kit.")
    p.add_argument("-v", "--verbose", action="store_true", help="print the log to the terminal")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("google-login", help="sign in to Google for Calendar and Gmail")
    enr = sub.add_parser("enroll", help="record your voice (or a guest's with --name)")
    enr.add_argument("--name", default="", help="a guest's name, for guest mode")
    sub.add_parser("plugins", help="list installed shared skills")
    sub.add_parser("skills", help="list the kit's skills: loaded, failed, kept by Rose")
    sub.add_parser("settings", help="open the kit's settings window (owner-only switches)")
    sub.add_parser("check", help="a quick offline check of the kit's setup")
    imp = sub.add_parser("import-chats", help="learn your writing style from an exported chat")
    imp.add_argument("file")
    imp.add_argument("--me", help="your name exactly as the export shows it")
    return p


HANDLERS = {
    "settings": cmd_settings, "check": cmd_check, "enroll": cmd_enroll, "import-chats": cmd_import,
    "google-login": cmd_google_login, "plugins": cmd_plugins, "skills": cmd_skills,
}


def main(argv: list[str] | None = None, skip: Iterable[str] = (), handlers: dict | None = None) -> int:
    p = parser()
    args = p.parse_args(argv)
    args.skip = tuple(skip)
    if not args.cmd:
        p.print_help()
        return 0
    _setup_logging(args.verbose)
    try:
        return {**HANDLERS, **(handlers or {})}[args.cmd](args)
    except Exception as exc:  # noqa: BLE001 - a plain message beats a traceback
        if args.verbose:
            raise
        print(f"Rose: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())

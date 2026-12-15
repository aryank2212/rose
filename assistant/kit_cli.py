"""Rose 1.1: the feature kit's one-time setup commands, run from Rose's own folder.

    python kit_cli.py google-login        sign in to Google once (Calendar and Gmail; only a refresh token is kept,
                                          in ~/.config/rose/kit/secrets.env). Rose never sends mail.
    python kit_cli.py enroll --name N     record a guest's voice for guest mode (without --name: your own, for the kit)
    python kit_cli.py plugins             list installed shared skills
    python kit_cli.py skills              which kit skills load, which fail, which Rose keeps doing herself
    python kit_cli.py settings            the kit's settings window (owner-only switches: intruder photo, emergency
                                          contact, ...)
    python kit_cli.py check               a quick offline check of the kit's setup
    python kit_cli.py import-chats F --me NAME
                                          teach Rose how you write, from a WhatsApp .txt export or an Instagram
                                          message_1.json (kept in Rose's own style memory, on this PC only)

Nothing here sends a message, starts a server or touches WhatsApp or Instagram.
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))


def import_chats(args) -> int:  # noqa: ANN001
    """His own lines from an exported chat go into Rose's style memory (mystyle), which twin mode and Rose's own
    drafts read. Only his side is kept, and mystyle keeps only harmless short lines."""
    from rosekit.core.settings import Settings
    from rosekit.messaging.style import parse_instagram_export, parse_whatsapp_export

    path = Path(args.file).expanduser()
    if not path.exists():
        print(f"I can't find {path}.")
        return 1
    me = args.me or Settings.load().get("owner", "name")
    chats = (parse_instagram_export(path, me) if path.suffix.lower() == ".json"
             else parse_whatsapp_export(path, me))
    import mystyle
    total = 0
    for person, rows in chats.items():
        mine = [t for d, t in rows if d == "out"]
        if not mine:
            print(f"{person}: none of the messages are from '{me}'. Use --me with your name as the export shows it.")
            continue
        added = mystyle.add(person, mine, ts=1.0)     # old lines: what he writes now still comes first
        total += added
        print(f"{person}: kept {added} of your {len(mine)} messages as examples of how you write to them.")
    if chats and not total:
        print("Nothing new to keep (lines with links, numbers or anything private are never kept).")
    return 0


def main(argv: list[str] | None = None) -> int:
    from kit_host import SKIP_SKILLS
    from rosekit.__main__ import main as kit_main
    return kit_main(argv, skip=SKIP_SKILLS, handlers={"import-chats": import_chats})


if __name__ == "__main__":
    sys.exit(main())

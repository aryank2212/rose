"""Rose Hands lives in one permanent folder, ~/.local/share/rose/chrome_extension, kept equal to the code in this checkout.

Chrome remembers an unpacked extension by its folder. Pointed at a checkout (a worktree, a drive that mounts late, a folder that
gets moved or deleted) it breaks the day that folder goes. So Chrome is pointed at this folder once, and ROSE copies the
extension's files into it whenever they change; the extension then reloads itself from there (browser_bridge.py).

Chrome never lets a program choose the folder: `install_extension.sh` opens the page and puts the path on the clipboard, and a
notice in ROSE says so until Chrome is using it.
"""
import json
import logging
import shutil
from pathlib import Path

import config

log = logging.getLogger("rose.extension")
SOURCE = config.ROOT / "chrome_extension"
STABLE = config.DATA_DIR / "chrome_extension"
EXTENSION_ID = "acgjeghbhoabchdclfeckhokjjaikoaa"          # fixed by the "key" in manifest.json
FILES = ("manifest.json", "background.js", "lib.js", "popup.js", "popup.html", "wake.js")


def sync() -> bool:
    """Copy the extension into the permanent folder when it differs. True if anything was copied."""
    changed = False
    try:
        STABLE.mkdir(parents=True, exist_ok=True)
        for name in FILES:
            src, dst = SOURCE / name, STABLE / name
            if not src.exists():
                continue
            if not dst.exists() or dst.read_bytes() != src.read_bytes():
                tmp = dst.with_name(dst.name + ".tmp")
                shutil.copyfile(src, tmp)
                tmp.replace(dst)
                changed = True
        for stale in STABLE.iterdir():                                  # a file the extension no longer has
            if stale.is_file() and stale.name not in FILES and not stale.name.endswith(".tmp"):
                stale.unlink()
                changed = True
    except OSError as e:
        log.warning("could not copy the extension to %s: %s", STABLE, e)
        return False
    if changed:
        log.info("Rose Hands copied to %s", STABLE)
    return changed


def chrome_folder() -> str:
    """The folder Chrome loads Rose Hands from, read from Chrome's own settings ("" when it can't be told)."""
    for browser in ("google-chrome", "google-chrome-beta", "chromium", "microsoft-edge"):
        prefs = Path.home() / ".config" / browser / "Default" / "Preferences"
        try:
            data = json.loads(prefs.read_text())
            path = (data.get("extensions", {}).get("settings", {}).get(EXTENSION_ID, {}) or {}).get("path", "")
            if path:
                return str(path)
        except (OSError, ValueError):
            continue
    return ""


def using_stable() -> bool:
    path = chrome_folder()
    if not path:
        return True                                                     # can't tell: don't nag
    try:
        return Path(path).resolve() == STABLE.resolve()
    except OSError:
        return False

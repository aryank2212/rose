"""Find an installed app by its everyday name ("vs code", "spotify")."""

from __future__ import annotations

import configparser
import difflib
import os
import re
import shlex
import sys
from dataclasses import dataclass
from pathlib import Path

ALIASES = {
    "vs code": "code", "vscode": "code", "visual studio code": "code",
    "browser": "firefox", "files": "file manager", "explorer": "file explorer",
    "chrome": "google chrome", "terminal": "terminal",
}


@dataclass
class App:
    name: str
    launch: list[str]
    id: str = ""


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", "", text.lower()).strip()


def best_match(query: str, names: list[str]) -> int | None:
    q = _norm(ALIASES.get(_norm(query), query))
    normed = [_norm(n) for n in names]
    for i, n in enumerate(normed):
        if n == q:
            return i
    for i, n in enumerate(normed):
        if n.startswith(q) or q in n.split():
            return i
    close = difflib.get_close_matches(q, normed, n=1, cutoff=0.72)
    return normed.index(close[0]) if close else None


# -- Linux .desktop entries -------------------------------------------------------

def _xdg_app_dirs() -> list[Path]:
    data_home = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
    dirs = [data_home] + [Path(p) for p in os.environ.get("XDG_DATA_DIRS", "/usr/local/share:/usr/share").split(":")]
    dirs += [Path("/var/lib/flatpak/exports/share"), Path.home() / ".local/share/flatpak/exports/share"]
    return [d / "applications" for d in dirs]


_FIELD_CODES = re.compile(r"%[fFuUdDnNickvm]")


def linux_apps() -> list[App]:
    apps: dict[str, App] = {}
    for folder in _xdg_app_dirs():
        if not folder.is_dir():
            continue
        for path in folder.rglob("*.desktop"):
            parser = configparser.ConfigParser(interpolation=None, strict=False)
            try:
                parser.read(path, encoding="utf-8")
                entry = parser["Desktop Entry"]
            except (configparser.Error, KeyError, UnicodeDecodeError):
                continue
            if entry.get("NoDisplay", "false").lower() == "true" or entry.get("Type", "Application") != "Application":
                continue
            name = entry.get("Name")
            exe = entry.get("Exec")
            if not name or not exe:
                continue
            desktop_id = path.name
            if desktop_id in apps:
                continue
            try:
                cmd = shlex.split(_FIELD_CODES.sub("", exe))
            except ValueError:
                cmd = _FIELD_CODES.sub("", exe).split()
            apps[desktop_id] = App(name=name, launch=cmd, id=desktop_id.removesuffix(".desktop"))
    return list(apps.values())


# -- Windows Start Menu shortcuts -------------------------------------------------------

def windows_apps() -> list[App]:
    roots = [
        Path(os.environ.get("ProgramData", r"C:\ProgramData")) / r"Microsoft\Windows\Start Menu\Programs",
        Path(os.environ.get("APPDATA", "")) / r"Microsoft\Windows\Start Menu\Programs",
    ]
    apps = []
    for root in roots:
        if not root.is_dir():
            continue
        for lnk in root.rglob("*.lnk"):
            if "uninstall" in lnk.stem.lower():
                continue
            apps.append(App(name=lnk.stem, launch=[str(lnk)], id=str(lnk)))
    return apps


def installed_apps() -> list[App]:
    return windows_apps() if sys.platform.startswith("win") else linux_apps()


def find_app(query: str, apps: list[App] | None = None) -> App | None:
    apps = apps if apps is not None else installed_apps()
    idx = best_match(query, [a.name for a in apps])
    if idx is None:
        idx = best_match(query, [a.id for a in apps])
    return apps[idx] if idx is not None else None

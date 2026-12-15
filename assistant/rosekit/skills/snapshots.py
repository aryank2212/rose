"""Project snapshots: "save this setup as rose work" and later "restore rose
work". Rose remembers which apps were open, the folder your terminal was in,
the files you'd changed in that project and, with Firefox, your open tabs.
Restoring reopens them; it never closes anything you have open now.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

from ..core.paths import data_dir
from ..core.skills import Skill
from ..core.textio import JsonFile
from ..core.tools import tool
from ..desktop.base import spawn_detached
from ..desktop.extras import open_path
from .project import _git, project_root

SKIP_APPS = {"rose", "", "desktop", "plasmashell", "gnome-shell", "explorer", "dock", "panel", "waybar"}


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "snapshot"


def read_mozlz4(path: Path) -> dict:
    """Firefox keeps its session as mozLz4 (an LZ4 block with a small header)."""
    import lz4.block  # type: ignore[import-not-found]  # noqa: PLC0415

    raw = path.read_bytes()
    if not raw.startswith(b"mozLz40\0"):
        raise ValueError("not a mozLz4 file")
    return json.loads(lz4.block.decompress(raw[8:]))


def firefox_tabs() -> list[str]:
    """Open tab addresses from Firefox's session file, newest profile first.
    Needs the optional 'lz4' package; returns [] without it."""
    roots = [Path.home() / ".mozilla/firefox",
             Path(os.environ.get("APPDATA", "")) / "Mozilla/Firefox/Profiles"]
    files = []
    for r in roots:
        if r.is_dir():
            files += list(r.glob("*/sessionstore-backups/recovery.jsonlz4"))
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    for f in files[:1]:
        try:
            data = read_mozlz4(f)
        except Exception:  # noqa: BLE001
            return []
        urls = []
        for win in data.get("windows", []):
            for tab in win.get("tabs", []):
                entries = tab.get("entries", [])
                idx = max(0, min(len(entries), int(tab.get("index", 1))) - 1)
                if entries:
                    url = entries[idx].get("url", "")
                    if url.startswith(("http://", "https://")):
                        urls.append(url)
        return urls[:40]
    return []


def changed_files(root: Path, limit: int = 8) -> list[str]:
    out = []
    for line in _git(root, "status", "--porcelain").splitlines():
        name = line[3:].strip().split(" -> ")[-1]
        p = root / name
        if p.is_file():
            out.append(str(p))
    return out[:limit]


def terminal_command(folder: str) -> list[str] | None:
    """A command that opens a terminal in ``folder`` on this computer."""
    if sys.platform.startswith("win"):
        if shutil.which("wt"):
            return ["wt", "-d", folder]
        return ["cmd", "/c", "start", "cmd", "/K", "cd", "/d", folder]
    options = (("kitty", ["kitty", "--directory", folder]),
               ("alacritty", ["alacritty", "--working-directory", folder]),
               ("wezterm", ["wezterm", "start", "--cwd", folder]),
               ("foot", ["foot", "--working-directory", folder]),
               ("konsole", ["konsole", "--workdir", folder]),
               ("gnome-terminal", ["gnome-terminal", f"--working-directory={folder}"]),
               ("xfce4-terminal", ["xfce4-terminal", f"--working-directory={folder}"]))
    for exe, cmd in options:
        if shutil.which(exe):
            return cmd
    return None


class Snapshots(Skill):
    name = "snapshots"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.file = JsonFile(data_dir() / "snapshots.json", {})

    @tool("save_snapshot", "Save the current work setup (apps, terminal folder, changed files, browser tabs) "
                           "under a name.", {"name": {"type": "string"}}, ["name"])
    async def save_snapshot(self, name: str) -> str:
        d = self.ctx.desktop
        apps: list[str] = []
        if d is not None:
            for w in await d.windows():
                a = (w.app or "").strip()
                if a.lower() not in SKIP_APPS and a not in apps:
                    apps.append(a)
        folder = await d.cwd_of_active_terminal() if d is not None else ""
        root = project_root(folder) if folder else None
        snap = {"name": name, "at": time.time(), "apps": apps[:12], "folder": str(root or folder or ""),
                "files": changed_files(root) if root else [], "tabs": firefox_tabs()}
        data = self.file.load()
        data[slug(name)] = snap
        self.file.save(data)
        bits = [f"{len(snap['apps'])} apps"]
        if snap["folder"]:
            bits.append(f"the folder {Path(snap['folder']).name}")
        if snap["files"]:
            bits.append(f"{len(snap['files'])} changed files")
        if snap["tabs"]:
            bits.append(f"{len(snap['tabs'])} Firefox tabs")
        return f"Saved {name}: " + ", ".join(bits) + "."

    @tool("list_snapshots", "Names of saved work setups.")
    async def list_snapshots(self) -> str:
        data = self.file.load()
        return ("Saved setups: " + ", ".join(v["name"] for v in data.values()) + ".") if data else "No setups saved yet."

    @tool("restore_snapshot", "Reopen a saved work setup by name.", {"name": {"type": "string"}}, ["name"])
    async def restore_snapshot(self, name: str) -> str:
        data = self.file.load()
        snap = data.get(slug(name)) or next((v for k, v in data.items() if slug(name) in k), None)
        if snap is None:
            return f"I don't have a setup called {name}."
        opened = 0
        d = self.ctx.desktop
        running = {(w.app or "").lower() for w in await d.windows()} if d is not None else set()
        for app in snap["apps"]:
            if app.lower() in running or d is None:
                continue
            try:
                await d.open_app(app)
                opened += 1
            except Exception:  # noqa: BLE001
                pass
        if snap["folder"] and Path(snap["folder"]).is_dir():
            cmd = terminal_command(snap["folder"])
            if cmd:
                spawn_detached(*cmd)
        for f in snap["files"]:
            if Path(f).is_file():
                open_path(f)
        for url in snap["tabs"]:
            open_path(url)
        return (f"Restored {snap['name']}: {opened} apps, {len(snap['files'])} files and "
                f"{len(snap['tabs'])} tabs.")

    @tool("forget_snapshot", "Delete a saved work setup.", {"name": {"type": "string"}}, ["name"])
    async def forget_snapshot(self, name: str) -> str:
        data = self.file.load()
        if data.pop(slug(name), None) is None:
            return f"I don't have a setup called {name}."
        self.file.save(data)
        return f"Forgot {name}."

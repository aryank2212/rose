"""Smart downloads: sorts your Downloads folder into Documents, Pictures,
Music, Videos, Archives and Installers, and offers to clear old installers.

Rose always shows the plan first. Moving files needs your Allow, and
"undo" puts everything back. Deleting old installers is a separate step
with its own Allow, and files go to the system trash where possible.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path

from ..core.skills import Skill
from ..core.tools import tool

KINDS = {
    "Documents": {".pdf", ".doc", ".docx", ".odt", ".txt", ".md", ".ppt", ".pptx", ".xls", ".xlsx", ".csv", ".epub",
                  ".tex", ".ipynb"},
    "Pictures": {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".heic", ".bmp"},
    "Music": {".mp3", ".flac", ".wav", ".ogg", ".m4a", ".opus"},
    "Videos": {".mp4", ".mkv", ".webm", ".mov", ".avi"},
    "Archives": {".zip", ".tar", ".gz", ".xz", ".zst", ".7z", ".rar", ".bz2"},
    "Installers": {".exe", ".msi", ".deb", ".rpm", ".appimage", ".dmg", ".pkg"},
}
PARTIAL = {".part", ".crdownload", ".tmp", ".download"}


def plan_moves(folder: Path) -> list[tuple[Path, Path]]:
    moves = []
    for f in sorted(folder.iterdir()):
        if not f.is_file() or f.name.startswith(".") or f.suffix.lower() in PARTIAL:
            continue
        ext = f.suffix.lower() if f.suffix.lower() != ".gz" or not f.name.endswith(".tar.gz") else ".gz"
        kind = next((k for k, exts in KINDS.items() if ext in exts or (k == "Installers" and f.name.lower().endswith(".pkg.tar.zst"))), None)
        if kind is None:
            continue
        dest = folder / kind / f.name
        n = 1
        while dest.exists():
            dest = folder / kind / f"{f.stem} ({n}){f.suffix}"
            n += 1
        moves.append((f, dest))
    return moves


def to_trash(path: Path) -> None:
    try:
        from send2trash import send2trash  # noqa: PLC0415

        send2trash(str(path))
        return
    except ImportError:
        pass
    if shutil.which("gio"):
        subprocess.run(["gio", "trash", str(path)], check=False, timeout=20)  # noqa: S603, S607
        if not path.exists():
            return
    path.unlink()


class Downloads(Skill):
    name = "downloads"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.plan: list[tuple[Path, Path]] = []

    def folder(self) -> Path:
        return Path(os.path.expanduser(self.ctx.settings.get("downloads", "folder")))

    @tool("tidy_downloads_plan", "Show how the Downloads folder would be sorted (nothing moves yet).")
    async def tidy_downloads_plan(self) -> str:
        folder = self.folder()
        if not folder.is_dir():
            return f"I can't find your downloads folder at {folder}."
        self.plan = plan_moves(folder)
        if not self.plan:
            return "Your downloads folder is already tidy."
        counts: dict[str, int] = {}
        for _, dest in self.plan:
            counts[dest.parent.name] = counts.get(dest.parent.name, 0) + 1
        self.ctx.show("plan", "\n".join(f"{s.name} -> {d.parent.name}/" for s, d in self.plan[:60]))
        summary = ", ".join(f"{n} to {k}" for k, n in counts.items())
        return f"I'd move {len(self.plan)} files: {summary}. Say tidy my downloads to do it."

    @tool("tidy_downloads", "Sort the Downloads folder as planned.", action_kind="move_files",
          summarize=lambda a: "Move files in Downloads into sorted folders")
    async def tidy_downloads(self) -> str:
        if not self.plan:
            await self.tidy_downloads_plan()
        done = []
        for src, dest in self.plan:
            if not src.exists():
                continue
            dest.parent.mkdir(exist_ok=True)
            shutil.move(str(src), str(dest))
            done.append((src, dest))
        self.plan = []

        async def revert() -> None:
            for src, dest in reversed(done):
                if dest.exists() and not src.exists():
                    shutil.move(str(dest), str(src))

        self.ctx.undo.push("the downloads tidy-up", revert)
        return f"Moved {len(done)} files. Say undo to put them back."

    def old_installers(self) -> list[Path]:
        days = int(self.ctx.settings.get("downloads", "installer_days"))
        cutoff = time.time() - days * 86400
        folder = self.folder()
        found = []
        for base in (folder, folder / "Installers"):
            if base.is_dir():
                for f in base.iterdir():
                    name = f.name.lower()
                    if f.is_file() and (f.suffix.lower() in KINDS["Installers"] or name.endswith(".pkg.tar.zst")) \
                            and f.stat().st_mtime < cutoff:
                        found.append(f)
        return found

    @tool("clear_old_installers", "Move installers older than the set number of days to the trash.",
          action_kind="delete", summarize=lambda a: "Move old installers in Downloads to the trash")
    async def clear_old_installers(self) -> str:
        files = self.old_installers()
        if not files:
            return "There are no old installers."
        size = sum(f.stat().st_size for f in files) / 1e6
        for f in files:
            to_trash(f)
        return f"Moved {len(files)} old installers to the trash, about {size:.0f} megabytes."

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

from ..core.guard import Action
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
    planned: set[Path] = set()  # destinations already taken by an earlier file in this plan
    for f in sorted(folder.iterdir()):
        if not f.is_file() or f.name.startswith(".") or f.suffix.lower() in PARTIAL:
            continue
        ext = f.suffix.lower() if f.suffix.lower() != ".gz" or not f.name.endswith(".tar.gz") else ".gz"
        kind = next((k for k, exts in KINDS.items() if ext in exts or (k == "Installers" and f.name.lower().endswith(".pkg.tar.zst"))), None)
        if kind is None:
            continue
        dest = folder / kind / f.name
        n = 1
        while dest.exists() or dest in planned:
            dest = folder / kind / f"{f.stem} ({n}){f.suffix}"
            n += 1
        planned.add(dest)
        moves.append((f, dest))
    return moves


def _short(name: str, n: int = 40) -> str:
    return name if len(name) <= n else name[: n - 3] + "..."


def _free_name(dest: Path) -> Path:
    n = 1
    fresh = dest
    while os.path.lexists(fresh):
        fresh = dest.with_name(f"{dest.stem} ({n}){dest.suffix}")
        n += 1
    return fresh


def move_no_clobber(src: Path, dest: Path) -> Path:
    """Move ``src`` to ``dest`` without ever replacing a file that is there now
    (one may have appeared since the plan was made): a free name is picked instead.
    Returns where the file ended up."""
    for _ in range(50):
        dest = _free_name(dest)
        try:
            os.link(src, dest, follow_symlinks=False)  # fails if dest exists: nothing is overwritten
        except FileExistsError:
            continue
        except (OSError, NotImplementedError):
            break  # no hard links here (e.g. FAT); fall back below
        os.unlink(src)
        return dest
    dest = _free_name(dest)
    shutil.move(str(src), str(dest))
    return dest


def to_trash(path: Path) -> bool:
    """Move ``path`` to the system trash. Never deletes for good: if no trash
    is available the file stays where it is and this returns False."""
    try:
        from send2trash import send2trash  # noqa: PLC0415

        send2trash(str(path))
        return not path.exists()
    except ImportError:
        pass
    except Exception:  # noqa: BLE001 - e.g. no trash on this drive
        return False
    if shutil.which("gio"):
        try:
            subprocess.run(["gio", "trash", str(path)], check=False, timeout=20)  # noqa: S603, S607
        except (OSError, subprocess.TimeoutExpired):
            return False
        return not path.exists()
    return False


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

    # The guard is asked inside, with the plan made right then, so the Allow
    # covers exactly the files that move (not an old plan, nor one made after).
    @tool("tidy_downloads", "Sort the Downloads folder into Documents, Pictures and so on (asks you first).")
    async def tidy_downloads(self) -> str:
        folder = self.folder()
        if not folder.is_dir():
            return f"I can't find your downloads folder at {folder}."
        plan = plan_moves(folder)
        self.plan = []
        if not plan:
            return "Your downloads folder is already tidy."
        counts: dict[str, int] = {}
        for _, dest in plan:
            counts[dest.parent.name] = counts.get(dest.parent.name, 0) + 1
        names = ", ".join(_short(src.name) for src, _ in plan[:3]) + (f" and {len(plan) - 3} more" if len(plan) > 3 else "")
        action = Action(
            "move_files",
            f"Move {len(plan)} files in Downloads into sorted folders ({names})",
            {"folder": str(folder), "count": len(plan),
             "to": ", ".join(f"{n} to {k}" for k, n in counts.items()),
             "files": [f"{s.name} -> {d.parent.name}/{d.name}" for s, d in plan[:60]]
                      + ([f"... and {len(plan) - 60} more"] if len(plan) > 60 else [])},
        )
        done: list[tuple[Path, Path]] = []

        async def move() -> None:
            for src, dest in plan:
                if not os.path.lexists(src) or src.is_dir():
                    continue  # gone or changed since you allowed it
                dest.parent.mkdir(exist_ok=True)
                done.append((src, move_no_clobber(src, dest)))

        ran, _ = await self.ctx.guard.run(action, move)
        if not ran:
            return "Not done: you didn't allow it."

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
        moved, kept, size = [], [], 0
        for f in files:
            n = f.stat().st_size
            if to_trash(f):
                moved.append(f)
                size += n
            else:
                kept.append(f)
        reply = f"Moved {len(moved)} old installers to the trash, about {size / 1e6:.0f} megabytes."
        if kept:
            names = ", ".join(f.name for f in kept[:5]) + (" and more" if len(kept) > 5 else "")
            reply += (f" I couldn't find a trash to use, so I left {len(kept)} where they are: {names}. "
                      "I don't delete files for good.")
        return reply

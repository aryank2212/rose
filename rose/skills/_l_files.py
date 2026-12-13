"""Small file helpers shared by the deck, prototype and file finder skills.

Kept pure where possible: slugs, unique paths and "is this inside home".
Defines no Skill, so the loader imports it and finds nothing to start.
"""

from __future__ import annotations

import os
import re
from datetime import date
from pathlib import Path


def slugify(text: str, fallback: str = "untitled", max_len: int = 40) -> str:
    """A short, safe file name part: lower case words joined by hyphens."""
    words = re.findall(r"[a-z0-9]+", (text or "").lower())
    slug = "-".join(words)[:max_len].strip("-")
    return slug or fallback


def expand(folder: str) -> Path:
    return Path(os.path.expanduser(os.path.expandvars(folder)))


def inside_home(path: Path, home: Path | None = None) -> bool:
    home = (home or Path.home()).resolve()
    try:
        path.resolve().relative_to(home)
        return True
    except ValueError:
        return False


def dated_path(folder: Path, slug: str, ext: str, today: date | None = None) -> Path:
    """<folder>/<slug>-<YYYY-MM-DD>.<ext>, with -2, -3 ... when it exists."""
    stamp = (today or date.today()).isoformat()
    base = f"{slug}-{stamp}"
    path = folder / f"{base}.{ext}"
    n = 2
    while path.exists():
        path = folder / f"{base}-{n}.{ext}"
        n += 1
    return path


def unique_dir(folder: Path, slug: str) -> Path:
    path = folder / slug
    n = 2
    while path.exists():
        path = folder / f"{slug}-{n}"
        n += 1
    return path


def open_file(path: Path | str) -> bool:
    """Open a file with the system's default app. False when that isn't possible."""
    try:
        from ..desktop.extras import open_path  # noqa: PLC0415

        open_path(path)
        return True
    except Exception:  # noqa: BLE001
        return False

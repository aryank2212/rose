"""Shared helpers for skills that show one of Rose's local pages (team f)."""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path
from typing import Any

from ..core.pages import get_pages

log = logging.getLogger("rose.pages")


def _default_opener(url: str) -> None:
    from ..desktop.extras import open_path  # noqa: PLC0415

    open_path(url)


opener = _default_opener  # tests replace this


def open_page(ctx: Any, name: str) -> bool:
    """Open a registered page in the browser. True when it was handed to the browser."""
    url = get_pages(ctx).url(name)
    try:
        opener(url)
        return True
    except Exception as exc:  # noqa: BLE001
        log.warning("Couldn't open %s: %s", url, exc)
        return False


def slug(text: str, limit: int = 40) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s[:limit].strip("-") or "untitled"


def inside_home(path: Path) -> bool:
    try:
        Path(os.path.expanduser(str(path))).resolve().relative_to(Path.home().resolve())
        return True
    except ValueError:
        return False

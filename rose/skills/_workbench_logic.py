"""Pure helpers for the holo workbench: finding model files, reading spoken
speeds, zoom levels and explode amounts, and packing a GLTF with its buffers."""

from __future__ import annotations

import base64
import difflib
import json
import os
import re
from collections import deque
from pathlib import Path
from typing import Callable

MODEL_EXT = {".stl": "stl", ".obj": "obj", ".glb": "glb", ".gltf": "gltf"}
SKIP_DIRS = {
    "node_modules", "__pycache__", "site-packages", "venv", "env", "dist-packages", "proc", "sys",
    "snap", "AppData", "Library", "target", "build", "dist",
}
# Words that always mean the built-in sample, and words that only mean it when no file of
# the owner's matches (he may well have a gear.stl or a test.obj).
STRICT_SAMPLE_WORDS = {"sample", "demo"}
SAMPLE_WORDS = STRICT_SAMPLE_WORDS | {"test", "arc reactor", "reactor", "gear", "built in", "builtin", "example"}

NUMBER_WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "ten": 10, "fifteen": 15, "twenty": 20,
    "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
    "hundred": 100,
}


def model_format(path: str | Path) -> str | None:
    return MODEL_EXT.get(Path(str(path)).suffix.lower())


def _sample_phrase(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().strip("\"'").lower()).strip(" .!?")


def is_sample_request(text: str) -> bool:
    """Only "sample", "demo", "the sample ..." or nothing: always the built-in model, no file search."""
    t = _sample_phrase(text)
    return not t or t in STRICT_SAMPLE_WORDS or t.startswith("the sample") or t.startswith("a sample")


def wants_sample(text: str) -> bool:
    """Words that may mean the sample; use it only when no file of the owner's matches."""
    t = _sample_phrase(text)
    return is_sample_request(t) or t in SAMPLE_WORDS


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def match_score(query: str, name: str) -> float:
    """How well a spoken name matches a file name (0..1)."""
    q, n = _norm(query), _norm(Path(name).stem if "." in name else name)
    for ext in ("stl", "obj", "glb", "gltf", "model", "file", "the"):
        q = re.sub(rf"\b{ext}\b", " ", q)
    q = re.sub(r"\s+", " ", q).strip()
    if not q or not n:
        return 0.0
    if q == n:
        return 1.0
    words = q.split()
    if all(w in n for w in words):
        return 0.9
    if q.replace(" ", "") == n.replace(" ", ""):
        return 0.95
    return difflib.SequenceMatcher(None, q, n).ratio()


def find_models(roots: list[str | Path], max_depth: int = 4, max_results: int = 200,
                max_dirs: int = 4000) -> list[Path]:
    """Model files under ``roots``, breadth first, skipping hidden and bulky folders."""
    found: list[Path] = []
    queue: deque[tuple[Path, int]] = deque()
    for r in roots:
        p = Path(os.path.expanduser(str(r)))
        if p.is_dir():
            queue.append((p, 0))
    seen = 0
    while queue and seen < max_dirs and len(found) < max_results:
        folder, depth = queue.popleft()
        seen += 1
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for e in entries:
            if e.name.startswith("."):
                continue
            try:
                if e.is_dir(follow_symlinks=False):
                    if depth < max_depth and e.name not in SKIP_DIRS:
                        queue.append((Path(e.path), depth + 1))
                elif e.is_file() and model_format(e.name):
                    found.append(Path(e.path))
                    if len(found) >= max_results:
                        break
            except OSError:
                continue
    return found


def pick_model(query: str, candidates: list[Path], cutoff: float = 0.6) -> Path | None:
    best, best_score = None, 0.0
    for c in candidates:
        s = match_score(query, c.name)
        if s > best_score or (s == best_score and best is not None and len(str(c)) < len(str(best))):
            best, best_score = c, s
    return best if best_score >= cutoff else None


def _first_number(text: str) -> float | None:
    m = re.search(r"-?\d+(?:\.\d+)?", text)
    if m:
        return float(m.group())
    for w, v in NUMBER_WORDS.items():
        if re.search(rf"\b{w}\b", text):
            return float(v)
    return None


def _has(t: str, words: tuple[str, ...]) -> bool:
    return any(re.search(rf"\b{re.escape(w)}\b", t) for w in words)


def parse_speed(text: str, current: float = 0.0) -> float:
    """Spin speed in degrees per second from words like 'slow', 'faster', '45', 'stop'."""
    t = (text or "").lower().strip()
    if _has(t, ("stop", "off", "still", "freeze", "halt", "pause", "zero")):
        return 0.0
    sgn = -1.0 if current < 0 else 1.0
    reverse = _has(t, ("reverse", "other way", "backward", "backwards", "anticlockwise", "counterclockwise",
                       "counter clockwise"))
    n = _first_number(t)
    if n is not None:
        v = -abs(n) if reverse else n
    elif _has(t, ("faster", "speed up", "quicker")):
        v = (current or 30.0) * 2
    elif _has(t, ("slower", "slow down")):
        v = (current or 30.0) / 2
    elif reverse:
        v = -(current or 30.0)
    elif _has(t, ("slow", "slowly", "gentle", "gently")):
        v = sgn * 12.0
    elif _has(t, ("fast", "quick", "quickly")):
        v = sgn * 90.0
    else:
        v = current or 30.0
    return round(max(-360.0, min(360.0, v)), 2)


def next_zoom(current: float, how: str) -> float:
    """New zoom factor (1 = whole model fits) from 'in', 'out', '2', '150%', 'reset'."""
    t = (how or "").lower().strip()
    cur = current or 1.0
    n = _first_number(t)
    big = _has(t, ("lot", "way", "much"))
    if _has(t, ("reset", "fit", "normal", "default", "whole")):
        z = 1.0
    elif n is not None and ("%" in t or "percent" in t):
        z = n / 100.0
    elif n is not None and not _has(t, ("in", "out", "closer", "away")):
        z = n
    elif _has(t, ("out", "away", "back", "smaller", "further", "farther", "wider")):
        z = cur / (2.0 if big else 1.4)
    else:  # in, closer, bigger, or nothing
        z = cur * (2.0 if big else 1.4)
    return round(max(0.2, min(8.0, z)), 3)


def parse_amount(text: str) -> float | None:
    """Explode amount 0..1 from 'apart', 'half', '30 percent', 'together', '0.4'."""
    t = (text or "").lower().strip()
    if not t:
        return 1.0
    if _has(t, ("together", "close", "collapse", "assemble", "back", "none", "reset", "rebuild", "closed")):
        return 0.0
    n = _first_number(t)
    if n is not None:
        v = n / 100.0 if (n > 1 or "%" in t or "percent" in t) else n
        return round(max(0.0, min(1.0, v)), 3)
    if "half" in t:
        return 0.5
    if _has(t, ("bit", "slightly", "slight", "little", "touch")):
        return 0.25
    if any(w in t for w in ("apart", "full", "all the way", "explode", "max", "complete", "open")):
        return 1.0
    return None


def obj_parts(text: str) -> int:
    """Rough count of separate objects in an OBJ file."""
    return sum(1 for ln in text.splitlines() if ln.startswith(("o ", "g ")))


def inline_gltf(raw: bytes, base_dir: Path, read: Callable[[Path], bytes] | None = None,
                max_bytes: int = 30_000_000) -> bytes:
    """Turn a .gltf with side files (.bin, textures) into one self-contained JSON.

    Only plain relative file names inside the model's own folder are read; links,
    absolute paths and '..' are left alone (they simply won't load)."""
    read = read or (lambda p: p.read_bytes())
    doc = json.loads(raw.decode("utf-8"))
    base = base_dir.resolve()
    total = len(raw)
    for key, mime in (("buffers", "application/octet-stream"), ("images", "")):
        for item in doc.get(key, []) or []:
            uri = item.get("uri") if isinstance(item, dict) else None
            if not uri or uri.startswith("data:") or "://" in uri or uri.startswith(("/", "\\")) or ".." in uri:
                continue
            target = (base / uri).resolve()
            try:
                target.relative_to(base)
            except ValueError:
                continue
            try:
                data = read(target)
            except OSError:
                continue
            total += len(data) * 4 // 3
            if total > max_bytes:
                raise ValueError("too big")
            kind = mime or ("image/png" if uri.lower().endswith(".png") else "image/jpeg")
            item["uri"] = f"data:{kind};base64," + base64.b64encode(data).decode("ascii")
    return json.dumps(doc).encode("utf-8")

"""File finder: "find the file where I wrote about the GPU budget".

Finds files by what they say, not only by their names. Text-like files in
the finder folders (Documents, Desktop, Downloads, code by default) are read
(the first 20 KB of each, PDFs too when pypdf is installed) into a local
SQLite full-text index in Rose's data folder. A search can ask the AI brain
for related words; only your search words are sent, never file contents.
Results are ranked by text match, a boost when the file name matches, and
how recently the file changed.

Why not the memory_search index: that one lives inside its skill (no helper
to call), covers different folders, keeps whole files and no modified time,
so it can't rank by recency. This index is separate and small.
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import re
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from ..core.paths import data_dir
from ..core.skills import Skill
from ..core.tools import tool
from ._l_files import expand, open_file

TEXT_EXT = {".txt", ".md", ".py", ".js", ".ts", ".json", ".csv", ".html", ".tex", ".pdf"}
SKIP_DIRS = {"node_modules", ".git", ".venv", "venv", "__pycache__", ".cache", ".tox", ".mypy_cache",
             ".pytest_cache", "site-packages", "dist", "build", ".next", ".idea", ".vscode"}
STOP = {"the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "with", "about", "my", "me", "i", "it",
        "that", "this", "file", "files", "find", "where", "wrote", "write", "some", "thing", "was", "is",
        "from", "doc", "document", "which", "what", "had", "have", "one", "please", "rose", "can", "you",
        "show", "open", "look", "search", "talked", "talking", "mentioned", "something", "stuff"}
DAY = 86400.0

EXPAND_SYSTEM = (
    "You help search a person's own files. Given a short search description, reply with up to 10 related "
    "single words or short phrases (synonyms, technical terms, likely file words) as a JSON list of strings. "
    "English only. Nothing else."
)


# -- pure parts ---------------------------------------------------------------------------------
def should_skip_dir(name: str) -> bool:
    return name in SKIP_DIRS or name.startswith(".")


def split_words(text: str) -> list[str]:
    """Words from a path or name: splits on punctuation and camelCase."""
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)
    return [w.lower() for w in re.findall(r"[A-Za-z0-9]+", text)]


def path_words(path: Path, root: Path) -> str:
    try:
        rel = path.relative_to(root)
    except ValueError:
        rel = path
    parts = list(rel.parent.parts) + [path.stem]
    return " ".join(w for part in parts for w in split_words(part))


def query_terms(text: str) -> list[str]:
    seen, out = set(), []
    for w in re.findall(r"[a-z0-9]+", (text or "").lower()):
        if len(w) > 1 and w not in STOP and w not in seen:
            seen.add(w)
            out.append(w)
    return out[:12]


def parse_expansion(raw: str, limit: int = 10) -> list[str]:
    """Related words from the brain's reply (a JSON list, or comma separated)."""
    raw = (raw or "").strip()
    items: list[str] = []
    m = re.search(r"\[.*\]", raw, re.DOTALL)
    if m:
        try:
            data = json.loads(m.group(0))
            items = [str(x) for x in data if isinstance(x, (str, int, float))]
        except json.JSONDecodeError:
            items = []
    if not items:
        items = re.split(r"[,\n;]+", raw)
    out: list[str] = []
    for item in items:
        for w in query_terms(item):
            if w not in out:
                out.append(w)
    return out[:limit]


def fts_match(terms: list[str]) -> str:
    """An FTS5 MATCH string: any of the terms, prefix-matched, safely quoted."""
    safe = [re.sub(r"[^a-z0-9]", "", t.lower()) for t in terms]
    return " OR ".join(f'"{t}"*' for t in safe if t)


@dataclass
class Hit:
    path: str
    name: str
    bm25: float  # SQLite's bm25: lower (more negative) is better
    mtime: float
    score: float = 0.0


def rank(hits: list[Hit], terms: list[str], now: float, name_boost: float = 2.0,
         recency_weight: float = 1.0, half_life_days: float = 60.0) -> list[Hit]:
    """Order hits: text relevance (bm25), plus a boost per query word in the file name,
    plus a recency bonus that halves every ``half_life_days``."""
    if not hits:
        return []
    rel = [-h.bm25 for h in hits]
    top = max(rel) or 1.0
    words = [t.lower() for t in terms]
    for h, r in zip(hits, rel):
        name_words = set(split_words(Path(h.name).stem))
        name_hits = sum(1 for w in words if w in name_words or any(n.startswith(w) for n in name_words))
        age_days = max(0.0, (now - h.mtime) / DAY)
        recency = math.pow(0.5, age_days / half_life_days)
        h.score = 3.0 * (r / top if top > 0 else 0.0) + name_boost * name_hits + recency_weight * recency
    return sorted(hits, key=lambda h: h.score, reverse=True)


def when_text(mtime: float, now: float) -> str:
    days = int((now - mtime) // DAY)
    if days <= 0:
        return "today"
    if days == 1:
        return "yesterday"
    if days < 30:
        return f"{days} days ago"
    return datetime.fromtimestamp(mtime).strftime("%B %Y")


# -- index --------------------------------------------------------------------------------------
class FileIndex:
    """SQLite FTS5 index of files. Each call opens its own connection, so it works from threads."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def _db(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path)
        db.execute("create virtual table if not exists files using fts5("
                   "path unindexed, name, pathwords, body, tokenize='porter unicode61')")
        db.execute("create table if not exists seen(path text primary key, mtime real, size integer)")
        db.execute("create table if not exists meta(key text primary key, value text)")
        return db

    @staticmethod
    def read_text(path: Path, max_bytes: int) -> str:
        if path.suffix.lower() == ".pdf":
            try:
                from pypdf import PdfReader  # noqa: PLC0415
            except ImportError:
                return ""
            try:
                reader = PdfReader(str(path))
                out = ""
                for page in reader.pages[:20]:
                    out += (page.extract_text() or "") + "\n"
                    if len(out) >= max_bytes:
                        break
                return out[:max_bytes]
            except Exception:  # noqa: BLE001
                return ""
        try:
            with path.open("rb") as fh:
                data = fh.read(max_bytes)
        except OSError:
            return ""
        if b"\x00" in data[:1024]:
            return ""
        return data.decode("utf-8", errors="ignore")

    def walk(self, folders: list[Path], max_files: int):  # noqa: ANN201
        n = 0
        for root in folders:
            if not root.is_dir():
                continue
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if not should_skip_dir(d)]
                for fn in filenames:
                    if fn.startswith("."):
                        continue
                    p = Path(dirpath) / fn
                    if p.suffix.lower() not in TEXT_EXT:
                        continue
                    yield root, p
                    n += 1
                    if n >= max_files:
                        return

    def index(self, folders: list[Path], max_files: int = 20000, max_bytes: int = 20_000) -> tuple[int, int]:
        """Index new and changed files, drop vanished ones. Returns (files seen, files read)."""
        db = self._db()
        try:
            known = {p: m for p, m in db.execute("select path, mtime from seen")}
            walked: set[str] = set()
            read = 0
            capped = False
            for count, (root, p) in enumerate(self.walk(folders, max_files), 1):
                capped = count >= max_files
                key = str(p)
                try:
                    st = p.stat()
                except OSError:
                    continue
                walked.add(key)
                if known.get(key) == st.st_mtime:
                    continue
                body = self.read_text(p, max_bytes)
                db.execute("delete from files where path=?", (key,))
                db.execute("insert into files(path, name, pathwords, body) values (?,?,?,?)",
                           (key, p.name, path_words(p, root), body))
                db.execute("insert or replace into seen values (?,?,?)", (key, st.st_mtime, st.st_size))
                read += 1
                if read % 500 == 0:
                    db.commit()
            if not capped:
                gone = [p for p in known if p not in walked]
                for p in gone:
                    db.execute("delete from files where path=?", (p,))
                    db.execute("delete from seen where path=?", (p,))
            db.execute("insert or replace into meta values ('indexed_at', ?)", (str(time.time()),))
            db.commit()
            return len(walked), read
        finally:
            db.close()

    def indexed_at(self) -> float:
        db = self._db()
        try:
            row = db.execute("select value from meta where key='indexed_at'").fetchone()
            return float(row[0]) if row else 0.0
        finally:
            db.close()

    def count(self) -> int:
        db = self._db()
        try:
            return int(db.execute("select count(*) from seen").fetchone()[0])
        finally:
            db.close()

    def search(self, terms: list[str], limit: int = 50) -> list[Hit]:
        q = fts_match(terms)
        if not q:
            return []
        db = self._db()
        try:
            rows = db.execute(
                "select files.path, files.name, bm25(files, 0.0, 10.0, 4.0, 1.0), seen.mtime "
                "from files join seen on seen.path = files.path where files match ? "
                "order by bm25(files, 0.0, 10.0, 4.0, 1.0) limit ?", (q, limit)).fetchall()
        except sqlite3.OperationalError:
            return []
        finally:
            db.close()
        return [Hit(path=r[0], name=r[1], bm25=float(r[2]), mtime=float(r[3] or 0)) for r in rows]


# -- the skill ----------------------------------------------------------------------------------
class FileFinder(Skill):
    name = "file_finder"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.index = FileIndex(data_dir() / "file_finder.sqlite3")
        self.last: list[Hit] = []
        self.loop_task: asyncio.Task | None = None
        self._lock = asyncio.Lock()

    async def start(self) -> None:
        self.loop_task = self.ctx.task(self._daily())

    async def stop(self) -> None:
        if self.loop_task:
            self.loop_task.cancel()

    def _folders(self) -> list[Path]:
        return [expand(str(f)) for f in self.ctx.settings.get("finder", "folders")]

    async def _reindex(self) -> tuple[int, int]:
        async with self._lock:
            s = self.ctx.settings
            return await asyncio.to_thread(self.index.index, self._folders(), int(s.get("finder", "max_files")),
                                           int(s.get("finder", "max_kb")) * 1024)

    async def _daily(self) -> None:
        await asyncio.sleep(90)
        while True:
            try:
                last = await asyncio.to_thread(self.index.indexed_at)
                if time.time() - last > DAY:
                    await self._reindex()
            except Exception:  # noqa: BLE001
                pass
            await asyncio.sleep(3600)

    async def _expand(self, description: str) -> list[str]:
        if not self.ctx.settings.get("finder", "expand_query") or self.ctx.brain is None:
            return []
        try:
            # Only the owner's own search words go to the brain. Never file contents.
            raw = await asyncio.wait_for(self.ctx.brain.complete(f"Search: {description}", system=EXPAND_SYSTEM), 15)
        except Exception:  # noqa: BLE001
            return []
        return parse_expansion(raw)

    @tool("find_file", "Find one of the owner's files by what it is about (meaning), not just its name. "
                       "Searches a local index on this laptop.",
          {"description": {"type": "string", "description": "What the file is about or contains."}},
          ["description"])
    async def find_file(self, description: str) -> str:
        terms = query_terms(description)
        if not terms:
            return "Tell me a little about what's in the file."
        if await asyncio.to_thread(self.index.count) == 0:
            await self._reindex()
        extra = [w for w in await self._expand(description) if w not in terms]
        hits = await asyncio.to_thread(self.index.search, terms + extra)
        # Related words widen the text match; the file-name boost uses only the owner's own words.
        ranked = rank(hits, terms, time.time())[:5]
        self.last = ranked
        if not ranked:
            return "I couldn't find a file like that. Say reindex my files if it's new."
        now = time.time()
        self.ctx.show("search", "\n".join(f"{i}. {h.name} ({Path(h.path).parent.name}, {when_text(h.mtime, now)})"
                                          for i, h in enumerate(ranked, 1)))
        best = ranked[0]
        more = f" I found {len(ranked) - 1} more, they're on your screen." if len(ranked) > 1 else ""
        return (f"Best match: {best.name} in {Path(best.path).parent.name}, changed {when_text(best.mtime, now)}."
                f"{more} Say open number one to open it.")

    @tool("reindex_files", "Re-read the owner's folders for the file finder now.")
    async def reindex_files(self) -> str:
        seen, read = await self._reindex()
        return f"Done. {seen} files indexed, {read} of them new or changed."

    @tool("open_found", "Open one of the files the last find_file search found (1 is the best match).",
          {"index": {"type": "integer", "description": "Result number, starting at 1."}}, ["index"])
    async def open_found(self, index: int) -> str:
        if not self.last:
            return "Search for a file first."
        try:
            n = int(index)
        except (TypeError, ValueError):
            return "Tell me the number of the result."
        if not 1 <= n <= len(self.last):
            return f"Pick a number from 1 to {len(self.last)}."
        hit = self.last[n - 1]
        if not Path(hit.path).exists():
            return "That file isn't there anymore."
        if not open_file(hit.path):
            return f"I couldn't open it. It's at {hit.path}."
        self.ctx.activity.record("open", f"Opened {hit.path}")
        return f"Opening {hit.name}."

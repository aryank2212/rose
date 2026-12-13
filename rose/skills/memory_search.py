"""Local memory search: "what did Rahul say about the deadline", "find my
notes on transformers". Searches your notes folders and the message history
Rose keeps, with SQLite full-text search, all on this laptop.

What it finds is shown on your screen. It goes to the AI brain only when
the brain is Ollama (running on this laptop), so nothing found here is sent
to a cloud service.
"""

from __future__ import annotations

import asyncio
import os
import re
import sqlite3
import time
from pathlib import Path

from ..core.paths import data_dir
from ..core.skills import Skill
from ..core.tools import tool

TEXT_EXT = {".md", ".txt", ".org", ".rst", ".tex", ".py", ".ipynb", ".json", ".csv", ".html", ".pdf"}
MAX_FILE = 3_000_000


def fts_query(text: str) -> str:
    words = [w for w in re.findall(r"[\w']+", text.lower()) if len(w) > 2 and w not in
             {"the", "and", "what", "did", "say", "about", "find", "my", "notes", "for", "from", "that", "with"}]
    return " OR ".join(f'"{w}"' for w in words[:8])


class MemorySearch(Skill):
    name = "memory_search"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.db: sqlite3.Connection | None = None
        self.task: asyncio.Task | None = None

    def _open(self) -> sqlite3.Connection:
        if self.db is None:
            self.db = sqlite3.connect(data_dir() / "memory_index.sqlite3")
            self.db.execute("create virtual table if not exists docs using fts5(source, title, body, tokenize='porter')")
            self.db.execute("create table if not exists seen(path text primary key, mtime real)")
        return self.db

    async def start(self) -> None:
        self.task = self.ctx.task(self._loop())

    async def stop(self) -> None:
        if self.task:
            self.task.cancel()
        if self.db:
            self.db.close()
            self.db = None

    async def _loop(self) -> None:
        await asyncio.sleep(20)
        while True:
            try:
                await asyncio.to_thread(self.index_files)
            except Exception:  # noqa: BLE001
                pass
            await asyncio.sleep(1800)

    def index_files(self) -> int:
        db = self._open()
        n = 0
        for folder in self.ctx.settings.get("memory", "folders"):
            root = Path(os.path.expanduser(folder))
            if not root.is_dir():
                continue
            for path in root.rglob("*"):
                if path.suffix.lower() not in TEXT_EXT or not path.is_file() or any(
                        p.startswith(".") for p in path.parts[len(root.parts):]):
                    continue
                try:
                    st = path.stat()
                except OSError:
                    continue
                if st.st_size > MAX_FILE:
                    continue
                row = db.execute("select mtime from seen where path=?", (str(path),)).fetchone()
                if row and row[0] >= st.st_mtime:
                    continue
                body = self._read(path)
                db.execute("delete from docs where source=?", (str(path),))
                if body:
                    db.execute("insert into docs values (?,?,?)", (str(path), path.stem, body))
                db.execute("insert or replace into seen values (?,?)", (str(path), st.st_mtime))
                n += 1
        db.commit()
        return n

    @staticmethod
    def _read(path: Path) -> str:
        if path.suffix.lower() == ".pdf":
            try:
                from ..core.textio import pdf_to_text  # noqa: PLC0415

                return pdf_to_text(path)
            except Exception:  # noqa: BLE001
                return ""
        try:
            return path.read_text(errors="ignore")
        except OSError:
            return ""

    def search(self, query: str, limit: int = 5) -> list[tuple[str, str, str]]:
        q = fts_query(query)
        if not q:
            return []
        out = []
        db = self._open()
        for source, title, snip in db.execute(
                "select source, title, snippet(docs, 2, '[', ']', ' … ', 16) from docs where docs match ? "
                "order by rank limit ?", (q, limit)):
            out.append((source, title, snip))
        if self.ctx.settings.get("memory", "include_messages") and self.ctx.messaging is not None:
            words = [w.strip('"') for w in q.split(" OR ")]
            store = self.ctx.messaging.store
            for app, handle, direction, text, at in store.search_text(words, limit):
                who = "you" if direction == "out" else handle
                out.append((f"{app}:{handle}", time.strftime("%d %b", time.localtime(at)), f"{who}: {text[:160]}"))
        return out

    @tool("search_my_stuff", "Search the owner's own notes, files and message history on this laptop.",
          {"query": {"type": "string"}}, ["query"])
    async def search_my_stuff(self, query: str) -> str:
        hits = await asyncio.to_thread(self.search, query)
        if not hits:
            return "I didn't find anything about that in your notes or messages."
        self.ctx.show("search", "\n\n".join(f"{t} ({s})\n{snip}" for s, t, snip in hits))
        local_brain = (self.ctx.settings.get("brain", "provider") == "ollama")
        if local_brain and self.ctx.brain is not None:
            ctx_text = "\n".join(f"- {t}: {snip}" for _, t, snip in hits)
            return (await self.ctx.brain.complete(
                f"Answer in one or two spoken English sentences using only these notes. Question: {query}\n{ctx_text}")).strip()
        return f"I found {len(hits)} matches. They're on your screen, the best one is {hits[0][1]}."

    @tool("reindex_my_stuff", "Re-read the owner's notes folders for search now.")
    async def reindex_my_stuff(self) -> str:
        n = await asyncio.to_thread(self.index_files)
        return f"Done, {n} files read."

"""Rose's local database (SQLite): contacts, messages, scheduled sends.

Contacts are saved, so after a restart "reply to Riya" still knows who Riya
is (CLOVE kept them only in memory and forgot them).
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..core import paths

SCHEMA = """
CREATE TABLE IF NOT EXISTS contacts (
    app TEXT NOT NULL,            -- whatsapp or instagram
    handle TEXT NOT NULL,         -- phone/JID or Instagram user id
    name TEXT NOT NULL,
    username TEXT DEFAULT '',
    aliases TEXT DEFAULT '[]',
    important INTEGER DEFAULT 0,
    updated REAL,
    PRIMARY KEY (app, handle)
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    app TEXT NOT NULL,
    handle TEXT NOT NULL,
    direction TEXT NOT NULL,      -- in or out
    text TEXT NOT NULL,
    at REAL NOT NULL,
    read INTEGER DEFAULT 0,
    external_id TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS messages_by_contact ON messages(app, handle, at);
CREATE TABLE IF NOT EXISTS scheduled (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    app TEXT NOT NULL,
    handle TEXT NOT NULL,
    name TEXT NOT NULL,
    text TEXT NOT NULL,
    send_at REAL NOT NULL,
    status TEXT DEFAULT 'waiting', -- waiting, sent, failed, cancelled
    note TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS styles (
    app TEXT NOT NULL,
    handle TEXT NOT NULL,
    profile TEXT NOT NULL,
    PRIMARY KEY (app, handle)
);
CREATE TABLE IF NOT EXISTS kv (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


@dataclass
class Contact:
    app: str
    handle: str
    name: str
    username: str = ""
    aliases: list[str] = field(default_factory=list)
    important: bool = False

    @property
    def label(self) -> str:
        return self.name or self.username or self.handle


@dataclass
class StoredMessage:
    id: int
    app: str
    handle: str
    direction: str
    text: str
    at: float
    read: bool


class Store:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or paths.data_dir() / "rose.db"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.db.commit()

    def close(self) -> None:
        self.db.close()

    def _x(self, sql: str, args: tuple[Any, ...] = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self.db.execute(sql, args)
            self.db.commit()
            return cur

    # -- contacts ----------------------------------------------------------------
    def save_contact(self, c: Contact) -> None:
        existing = self.contact(c.app, c.handle)
        if existing:
            # Keep names you set and aliases already learned.
            c.aliases = sorted(set(existing.aliases) | set(c.aliases))
            c.important = c.important or existing.important
            if not c.name or c.name == c.handle:
                c.name = existing.name
        self._x(
            "INSERT OR REPLACE INTO contacts(app, handle, name, username, aliases, important, updated) VALUES (?,?,?,?,?,?,?)",
            (c.app, c.handle, c.name, c.username, json.dumps(c.aliases), int(c.important), time.time()),
        )

    def contact(self, app: str, handle: str) -> Contact | None:
        row = self._x("SELECT * FROM contacts WHERE app=? AND handle=?", (app, handle)).fetchone()
        return _contact(row) if row else None

    def contacts(self, app: str | None = None) -> list[Contact]:
        if app:
            rows = self._x("SELECT * FROM contacts WHERE app=? ORDER BY updated DESC", (app,)).fetchall()
        else:
            rows = self._x("SELECT * FROM contacts ORDER BY updated DESC").fetchall()
        return [_contact(r) for r in rows]

    def set_important(self, app: str, handle: str, important: bool) -> None:
        self._x("UPDATE contacts SET important=? WHERE app=? AND handle=?", (int(important), app, handle))

    # -- messages ------------------------------------------------------------------
    def add_message(self, app: str, handle: str, direction: str, text: str, at: float | None = None,
                    external_id: str = "") -> int:
        if external_id:
            dup = self._x("SELECT id FROM messages WHERE app=? AND external_id=?", (app, external_id)).fetchone()
            if dup:
                return int(dup["id"])
        cur = self._x(
            "INSERT INTO messages(app, handle, direction, text, at, read, external_id) VALUES (?,?,?,?,?,?,?)",
            (app, handle, direction, text, time.time() if at is None else at, int(direction == "out"), external_id),
        )
        return int(cur.lastrowid)

    def unread(self) -> list[StoredMessage]:
        rows = self._x("SELECT * FROM messages WHERE direction='in' AND read=0 ORDER BY at").fetchall()
        return [_msg(r) for r in rows]

    def mark_read(self, ids: list[int]) -> None:
        for i in ids:
            self._x("UPDATE messages SET read=1 WHERE id=?", (i,))

    def history(self, app: str, handle: str, limit: int = 30) -> list[StoredMessage]:
        rows = self._x(
            "SELECT * FROM messages WHERE app=? AND handle=? ORDER BY at DESC LIMIT ?", (app, handle, limit)
        ).fetchall()
        return [_msg(r) for r in reversed(rows)]

    def search_text(self, words: list[str], limit: int = 5) -> list[sqlite3.Row]:
        """Messages containing any of the words, newest first."""
        if not words:
            return []
        where = " or ".join("lower(text) like ?" for _ in words)
        return list(self._x(f"select app, handle, direction, text, at from messages where {where} "  # noqa: S608
                            "order by at desc limit ?", tuple(f"%{w.lower()}%" for w in words) + (limit,)))

    def sent_by_me(self, app: str, handle: str, limit: int = 200) -> list[str]:
        rows = self._x(
            "SELECT text FROM messages WHERE app=? AND handle=? AND direction='out' ORDER BY at DESC LIMIT ?",
            (app, handle, limit),
        ).fetchall()
        return [r["text"] for r in rows]

    # -- scheduled -------------------------------------------------------------------
    def schedule(self, app: str, handle: str, name: str, text: str, send_at: float) -> int:
        cur = self._x(
            "INSERT INTO scheduled(app, handle, name, text, send_at) VALUES (?,?,?,?,?)",
            (app, handle, name, text, send_at),
        )
        return int(cur.lastrowid)

    def due(self, now: float | None = None) -> list[sqlite3.Row]:
        return self._x(
            "SELECT * FROM scheduled WHERE status='waiting' AND send_at<=? ORDER BY send_at", (now or time.time(),)
        ).fetchall()

    def waiting(self) -> list[sqlite3.Row]:
        return self._x("SELECT * FROM scheduled WHERE status='waiting' ORDER BY send_at").fetchall()

    def set_scheduled(self, sid: int, status: str, note: str = "") -> None:
        self._x("UPDATE scheduled SET status=?, note=? WHERE id=?", (status, note, sid))

    # -- styles and small values -------------------------------------------------------
    def save_style(self, app: str, handle: str, profile: dict[str, Any]) -> None:
        self._x("INSERT OR REPLACE INTO styles(app, handle, profile) VALUES (?,?,?)",
                (app, handle, json.dumps(profile, ensure_ascii=False)))

    def style(self, app: str, handle: str) -> dict[str, Any] | None:
        row = self._x("SELECT profile FROM styles WHERE app=? AND handle=?", (app, handle)).fetchone()
        return json.loads(row["profile"]) if row else None

    def put(self, key: str, value: Any) -> None:
        self._x("INSERT OR REPLACE INTO kv(key, value) VALUES (?,?)", (key, json.dumps(value)))

    def get(self, key: str, default: Any = None) -> Any:
        row = self._x("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        return json.loads(row["value"]) if row else default


def _contact(row: sqlite3.Row) -> Contact:
    return Contact(app=row["app"], handle=row["handle"], name=row["name"], username=row["username"] or "",
                   aliases=json.loads(row["aliases"] or "[]"), important=bool(row["important"]))


def _msg(row: sqlite3.Row) -> StoredMessage:
    return StoredMessage(id=row["id"], app=row["app"], handle=row["handle"], direction=row["direction"],
                         text=row["text"], at=row["at"], read=bool(row["read"]))

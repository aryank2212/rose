"""Activity log: one plain file of everything Rose sent, opened or ran.

Each line is a JSON object with the time, the kind of action and a short
description. Open ``activity.jsonl`` in any editor, or ask Rose "what did you
do today?".
"""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from . import paths


class ActivityLog:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or paths.data_dir() / "activity.jsonl"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def record(self, kind: str, summary: str, **details: Any) -> dict[str, Any]:
        entry = {
            "time": datetime.now().astimezone().isoformat(timespec="seconds"),
            "ts": time.time(),
            "kind": kind,
            "summary": summary,
        }
        if details:
            entry["details"] = details
        line = json.dumps(entry, ensure_ascii=False, default=str)
        with self._lock, self.path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
        return entry

    def since(self, ts: float) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        out = []
        with self.path.open(encoding="utf-8") as fh:
            for line in fh:
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if entry.get("ts", 0) >= ts:
                    out.append(entry)
        return out

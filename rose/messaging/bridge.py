"""Bridge to the Rose browser extension (WhatsApp Web backup).

The extension connects to ``ws://127.0.0.1:<port>/bridge`` and must present a
pairing code that only you can see (``rose pair``). Any web page could try to
open a local socket, so without the code nothing is accepted.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import secrets
import uuid
from pathlib import Path
from typing import Any

from ..core import paths

log = logging.getLogger("rose.bridge")


def pairing_code(path: Path | None = None) -> str:
    path = path or paths.config_dir() / "bridge_code"
    if path.exists():
        return path.read_text().strip()
    path.parent.mkdir(parents=True, exist_ok=True)
    code = secrets.token_urlsafe(18)
    path.write_text(code)
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return code


class Bridge:
    def __init__(self, code: str) -> None:
        self.code = code
        self._ws: Any = None
        self._waiting: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self.on_incoming = None  # async fn(app, dict) for messages the extension sees
        # Incoming handlers run as their own tasks: one that sends a reply through
        # request() needs this reader loop free to receive the answer.
        self._tasks: set[asyncio.Task[None]] = set()

    @property
    def connected(self) -> bool:
        return self._ws is not None and not self._ws.closed

    async def handle(self, ws: Any) -> None:
        """Serve one extension connection (an aiohttp WebSocketResponse)."""
        try:
            hello = await asyncio.wait_for(ws.receive_json(), 10)
        except Exception:  # noqa: BLE001
            await ws.close()
            return
        if not isinstance(hello, dict) or not hmac.compare_digest(str(hello.get("code", "")), self.code):
            await ws.send_json({"op": "error", "error": "wrong pairing code"})
            await ws.close()
            return
        self._ws = ws
        await ws.send_json({"op": "hello", "ok": True})
        log.info("Browser extension connected")
        try:
            async for msg in ws:
                try:
                    data = json.loads(msg.data)
                except (TypeError, ValueError):
                    continue
                rid = data.get("rid")
                if rid and rid in self._waiting:
                    fut = self._waiting.pop(rid)
                    if not fut.done():
                        fut.set_result(data)
                elif data.get("op") == "incoming" and self.on_incoming:
                    self._spawn(self.on_incoming(data.get("app", "whatsapp"), data))
        finally:
            if self._ws is ws:
                self._ws = None

    def _spawn(self, coro: Any) -> None:
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._done)

    def _done(self, task: "asyncio.Task[None]") -> None:
        self._tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            log.warning("Handling a message from the extension failed", exc_info=task.exception())

    async def request(self, op: str, timeout: float = 45.0, **args: Any) -> dict[str, Any]:
        if not self.connected:
            raise ConnectionError("The Rose browser extension isn't connected. Open Chrome with the extension on.")
        rid = uuid.uuid4().hex
        fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._waiting[rid] = fut
        await self._ws.send_json({"op": op, "rid": rid, **args})
        try:
            return await asyncio.wait_for(fut, timeout)
        finally:
            self._waiting.pop(rid, None)

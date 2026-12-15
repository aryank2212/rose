"""WhatsApp that actually sends.

Route 1: your GOWA bridge (go-whatsapp-web-multidevice). Rose checks the number
is on WhatsApp, sends, and treats the message as sent only when GOWA returns a
message id for it (and, on GOWA versions that list chat messages, finds it
in the chat).

Route 2 (backup): WhatsApp Web in Chrome through the Rose extension. The
extension opens the chat, checks the chat header shows exactly the right
name before typing, and checks the message appears as sent afterwards.

When both fail, the error says exactly why.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any

import httpx

log = logging.getLogger("rose.whatsapp")


class MaybeSent(RuntimeError):
    """The send may have gone through; never retry it another way (no doubles)."""


class SendError(RuntimeError):
    """A message was not sent. The text says why, in plain words."""


@dataclass
class Sent:
    app: str
    to: str
    message_id: str
    route: str
    verified: bool


def normalize_number(raw: str, country_code: str = "91") -> str:
    """'98765 43210' -> '919876543210'; JIDs are kept as they are."""
    raw = raw.strip()
    if "@" in raw:
        return raw
    digits = re.sub(r"\D", "", raw)
    if raw.startswith("+"):
        return digits
    if digits.startswith("00"):
        return digits[2:]
    if len(digits) == 10:
        return country_code + digits
    if len(digits) == 11 and digits.startswith("0"):
        return country_code + digits[1:]
    return digits


def to_jid(handle: str, country_code: str = "91") -> str:
    handle = normalize_number(handle, country_code)
    return handle if "@" in handle else f"{handle}@s.whatsapp.net"


class GowaClient:
    def __init__(self, url: str, user: str = "", password: str = "", timeout: float = 15.0,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.url = url.rstrip("/")
        self.auth = (user, password) if user else None
        self.timeout = timeout
        self.transport = transport

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=self.url, auth=self.auth, timeout=self.timeout, transport=self.transport)

    async def _get(self, path: str, **params: Any) -> dict[str, Any]:
        async with self._client() as c:
            r = await c.get(path, params=params)
        return _json(r)

    async def connected(self) -> tuple[bool, str]:
        try:
            data = await self._get("/app/devices")
        except httpx.ConnectError:
            return False, f"GOWA isn't running at {self.url}."
        except SendError as exc:
            return False, str(exc)
        devices = data.get("results") or []
        if not devices:
            return False, "GOWA is running but no phone is linked. Open GOWA and scan the QR code."
        return True, "GOWA is linked."

    async def on_whatsapp(self, jid: str) -> bool | None:
        if jid.endswith("@g.us"):
            return True
        try:
            data = await self._get("/user/check", phone=jid)
        except (SendError, httpx.HTTPError):
            return None  # older GOWA without this endpoint: don't block the send
        res = data.get("results") or {}
        value = res.get("is_on_whatsapp", res.get("IsOnWhatsapp"))
        return None if value is None else bool(value)

    async def send(self, jid: str, text: str) -> Sent:
        try:
            async with self._client() as c:
                r = await c.post("/send/message", json={"phone": jid, "message": text})
        except httpx.ConnectError as exc:
            raise SendError(f"GOWA isn't running at {self.url}.") from exc
        except httpx.TimeoutException as exc:
            raise MaybeSent("GOWA didn't answer in time, so the message may or may not have gone. "
                            "Check the chat before sending it again.") from exc
        data = _json(r)
        results = data.get("results") or {}
        msg_id = results.get("message_id") or results.get("id") or ""
        if not msg_id:
            raise SendError(f"GOWA didn't confirm the message: {data.get('message') or r.text[:120]}")
        verified = await self._seen_in_chat(jid, msg_id, text)
        return Sent("whatsapp", jid, msg_id, "gowa", verified)

    async def _seen_in_chat(self, jid: str, msg_id: str, text: str) -> bool:
        try:
            data = await self._get(f"/chat/{jid}/messages", limit=10)
        except (SendError, httpx.HTTPError):
            return False  # endpoint not in this GOWA version; the message id is the proof
        items = (data.get("results") or {}).get("data") or data.get("results") or []
        if not isinstance(items, list):
            return False
        for m in items:
            if not isinstance(m, dict):
                continue
            if m.get("id") == msg_id or (m.get("is_from_me") and (m.get("content") or m.get("text")) == text):
                return True
        return False


def _json(r: httpx.Response) -> dict[str, Any]:
    if r.status_code == 401:
        raise SendError("GOWA refused the login. Check GOWA_USER and GOWA_PASSWORD in your secrets file.")
    try:
        data = r.json()
    except ValueError:
        data = {}
    if r.status_code >= 400:
        msg = data.get("message") if isinstance(data, dict) else ""
        raise SendError(f"GOWA error {r.status_code}: {msg or r.text[:120]}")
    return data if isinstance(data, dict) else {"results": data}


def parse_gowa_webhook(payload: dict[str, Any]) -> dict[str, Any] | None:
    """Turn GOWA's webhook body (old or new shape) into one simple message."""
    body = payload.get("payload") if isinstance(payload.get("payload"), dict) else payload
    event = payload.get("event", "message")
    if event not in ("message", "messages", "message.received"):
        return None
    msg = body.get("message")
    text = ""
    msg_id = body.get("id", "")
    if isinstance(msg, dict):
        text = msg.get("text") or msg.get("conversation") or ""
        msg_id = msg.get("id") or msg_id
    elif isinstance(msg, str):
        text = msg
    text = text or body.get("text") or body.get("body") or ""
    if not text:
        return None
    if body.get("is_from_me") or body.get("from_me") or body.get("fromMe"):
        return None
    chat = body.get("chat_id") or body.get("from") or body.get("sender_id") or ""
    sender = body.get("from") or body.get("sender_id") or chat
    chat_jid = chat if "@" in chat else f"{chat}@s.whatsapp.net"
    if "@g.us" not in chat_jid:
        chat_jid = to_jid(sender.split("@")[0]) if sender else chat_jid
    return {
        "handle": chat_jid,
        "name": body.get("pushname") or body.get("sender_name") or "",
        "text": text,
        "id": msg_id,
        "group": "@g.us" in chat_jid,
    }

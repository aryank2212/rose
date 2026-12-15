"""Instagram messages through the official Instagram API.

Fixes over CLOVE:

* People are saved to Rose's database, so names still work after a restart.
* Long texts are split at sentence boundaries (Instagram allows 1000
  characters per message).
* Errors are explained: the 24-hour reply window, an expired token, a person
  who can't be messaged.
* The token comes from one place (your secrets file or environment); no
  stale saved copy overrides a newer one.
* Incoming webhooks are checked against your app secret before use.
"""

from __future__ import annotations

import hashlib
import hmac
import re
from typing import Any

import httpx

from .whatsapp import Sent, SendError

GRAPH = "https://graph.instagram.com"
MAX_LEN = 1000


def split_text(text: str, limit: int = MAX_LEN) -> list[str]:
    text = text.strip()
    if len(text) <= limit:
        return [text] if text else []
    parts: list[str] = []
    sentences = re.split(r"(?<=[.!?])\s+", text)
    current = ""
    for s in sentences:
        while len(s) > limit:  # one giant sentence: cut at a space
            cut = s.rfind(" ", 0, limit)
            cut = cut if cut > limit // 2 else limit
            if current:
                parts.append(current)
                current = ""
            parts.append(s[:cut].strip())
            s = s[cut:].strip()
        if len(current) + len(s) + 1 > limit:
            parts.append(current)
            current = s
        else:
            current = f"{current} {s}".strip()
    if current:
        parts.append(current)
    return [p for p in parts if p]


def explain(status: int, data: dict[str, Any]) -> str:
    err = data.get("error") or {}
    code = err.get("code")
    sub = err.get("error_subcode")
    message = err.get("message", "")
    if code == 190 or status == 401:
        return "Your Instagram token has expired. Make a new one and put it in INSTAGRAM_ACCESS_TOKEN."
    if code == 10 and sub == 2534022 or "outside of allowed window" in message.lower():
        return ("Instagram only lets apps reply within 24 hours of that person's last message. "
                "They need to message you first.")
    if code == 100 and ("recipient" in message.lower() or sub in (2534014, 2018001)):
        return "Instagram says that person can't be messaged from this account."
    if code in (4, 17, 32, 613):
        return "Instagram is rate-limiting messages right now. Try again in a few minutes."
    if code == 200 or code == 10:
        return "This Instagram app doesn't have permission to send messages (instagram_business_manage_messages)."
    return f"Instagram error {code or status}: {message[:150] or 'unknown'}"


class InstagramClient:
    def __init__(self, token: str, version: str = "v21.0", transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.token = token
        self.version = version
        self.transport = transport

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=f"{GRAPH}/{self.version}", timeout=20, transport=self.transport)

    def _need_token(self) -> None:
        if not self.token:
            raise SendError("There's no Instagram token. Put INSTAGRAM_ACCESS_TOKEN in your secrets file.")

    async def me(self) -> dict[str, Any]:
        self._need_token()
        async with self._client() as c:
            r = await c.get("/me", params={"fields": "user_id,username", "access_token": self.token})
        data = r.json() if r.content else {}
        if r.status_code >= 400:
            raise SendError(explain(r.status_code, data))
        return data

    async def conversations(self) -> list[dict[str, str]]:
        """People you've chatted with: [{'id', 'username'}]."""
        self._need_token()
        people: dict[str, dict[str, str]] = {}
        me = await self.me()
        my_id = str(me.get("user_id") or me.get("id") or "")
        async with self._client() as c:
            r = await c.get("/me/conversations", params={
                "platform": "instagram", "fields": "participants", "access_token": self.token,
            })
            data = r.json() if r.content else {}
            if r.status_code >= 400:
                raise SendError(explain(r.status_code, data))
        for convo in data.get("data", []):
            for p in (convo.get("participants") or {}).get("data", []):
                pid = str(p.get("id", ""))
                if pid and pid != my_id:
                    people[pid] = {"id": pid, "username": p.get("username", "")}
        return list(people.values())

    async def send(self, recipient_id: str, text: str) -> Sent:
        self._need_token()
        parts = split_text(text)
        if not parts:
            raise SendError("The message is empty.")
        last_id = ""
        async with self._client() as c:
            for i, part in enumerate(parts):
                try:
                    r = await c.post(
                        "/me/messages",
                        json={"recipient": {"id": recipient_id}, "message": {"text": part}},
                        headers={"Authorization": f"Bearer {self.token}"},
                    )
                except httpx.HTTPError as exc:
                    raise SendError(f"I couldn't reach Instagram ({type(exc).__name__}).") from exc
                data = r.json() if r.content else {}
                if r.status_code >= 400 or "error" in data:
                    sent_note = f" The first {i} of {len(parts)} parts were sent." if i else ""
                    raise SendError(explain(r.status_code, data) + sent_note)
                last_id = data.get("message_id", "")
                if not last_id:
                    raise SendError("Instagram didn't confirm the message.")
        return Sent("instagram", recipient_id, last_id, "instagram-api", True)


def verify_signature(app_secret: str, body: bytes, header: str) -> bool:
    if not app_secret or not header.startswith("sha256="):
        return False
    expected = hmac.new(app_secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.split("=", 1)[1])


def parse_webhook(payload: dict[str, Any], my_id: str = "") -> list[dict[str, Any]]:
    out = []
    for entry in payload.get("entry", []):
        for ev in entry.get("messaging", []):
            msg = ev.get("message") or {}
            if msg.get("is_echo") or msg.get("is_deleted"):
                continue
            text = msg.get("text")
            sender = str((ev.get("sender") or {}).get("id", ""))
            if not text or not sender or sender == my_id:
                continue
            out.append({"handle": sender, "text": text, "id": msg.get("mid", ""), "name": ""})
    return out

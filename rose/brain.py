"""Rose's thinking: Gemini over plain HTTPS, with a small set of tools.

The key goes only into the ``x-goog-api-key`` request header, never into the
URL, a log line or an error message.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any

import httpx

from .secrets import redact

log = logging.getLogger("rose.brain")

API = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


class BrainError(Exception):
    pass


def system_prompt(owner: str) -> str:
    who = f" for {owner}" if owner else ""
    return (
        f"You are Rose, a voice assistant running on a laptop{who}. Your replies are spoken aloud, so keep them "
        "short and natural: one or two sentences, no lists, no markdown, no emoji, unless asked for detail. "
        "Always answer in English. Use a tool when the request needs one; otherwise just answer. "
        "If a tool fails, say so plainly. Never claim to have done something a tool didn't do."
    )


@dataclass
class Gemini:
    api_key: str
    model: str = "gemini-2.5-flash"
    owner: str = ""
    think: bool = False
    tools: Any = None  # a ToolBox
    history: list[dict[str, Any]] = field(default_factory=list)
    max_turns: int = 12
    client: httpx.AsyncClient | None = None

    def __post_init__(self) -> None:
        if not self.api_key:
            raise BrainError("No Gemini key yet. Run `rose key` on this laptop to add it.")
        self.client = self.client or httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=10.0))

    def _body(self, contents: list[dict[str, Any]]) -> dict[str, Any]:
        body: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": system_prompt(self.owner)}]},
            "contents": contents,
            "generationConfig": {"temperature": 0.6, "maxOutputTokens": 512},
        }
        if not self.think:
            body["generationConfig"]["thinkingConfig"] = {"thinkingBudget": 0}
        if self.tools is not None and len(self.tools):
            body["tools"] = [{"functionDeclarations": self.tools.declarations()}]
        return body

    async def _post(self, contents: list[dict[str, Any]]) -> dict[str, Any]:
        try:
            r = await self.client.post(API.format(model=self.model), json=self._body(contents),  # type: ignore[union-attr]
                                       headers={"x-goog-api-key": self.api_key})
        except httpx.HTTPError as exc:
            raise BrainError(f"Couldn't reach Gemini ({type(exc).__name__}). Check the internet connection.") from None
        if r.status_code != 200:
            try:
                msg = r.json().get("error", {}).get("message", "")
            except ValueError:
                msg = ""
            msg = redact(msg, self.api_key)[:200]
            if r.status_code in (400, 401, 403) and "key" in msg.lower():
                raise BrainError("Gemini didn't accept the key. Run `rose key` to enter it again.")
            if r.status_code == 429:
                raise BrainError("Gemini says we've hit the usage limit for now.")
            raise BrainError(f"Gemini returned an error ({r.status_code}). {msg}".strip())
        return r.json()

    async def ask(self, text: str) -> str:
        self.history.append({"role": "user", "parts": [{"text": text}]})
        contents = list(self.history)
        for _ in range(5):  # at most five rounds of tool use per question
            data = await self._post(contents)
            cand = (data.get("candidates") or [{}])[0]
            content = cand.get("content") or {"role": "model", "parts": []}
            content.setdefault("role", "model")
            parts = content.get("parts") or []
            calls = [p["functionCall"] for p in parts if "functionCall" in p]
            if not calls:
                reply = " ".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
                if not reply:
                    reply = "Sorry, I don't have an answer for that." if cand.get("finishReason") != "SAFETY" \
                        else "I can't help with that one."
                self.history.append({"role": "model", "parts": [{"text": reply}]})
                self._trim()
                return reply
            contents.append(content)
            responses = []
            for call in calls:
                name, args = call.get("name", ""), call.get("args") or {}
                result = await self.tools.call(name, args) if self.tools is not None else "No tools."
                log.info("tool %s(%s) -> %s", name, json.dumps(args)[:120], result[:120])
                responses.append({"functionResponse": {"name": name, "response": {"result": result}}})
            contents.append({"role": "user", "parts": responses})
        self.history.append({"role": "model", "parts": [{"text": "That took too many steps, so I stopped."}]})
        self._trim()
        return "That took too many steps, so I stopped."

    def _trim(self) -> None:
        if len(self.history) > self.max_turns * 2:
            self.history = self.history[-self.max_turns * 2:]
            while self.history and self.history[0]["role"] != "user":
                self.history.pop(0)

    def forget(self) -> None:
        self.history.clear()

    async def close(self) -> None:
        if self.client is not None:
            await self.client.aclose()

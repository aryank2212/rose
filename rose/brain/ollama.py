"""Local brain through Ollama, for offline and private use."""

from __future__ import annotations

import base64
import json
from typing import Any, AsyncIterator

import httpx

from .base import Brain, BrainError, Message, TextChunk, ToolCall, args_to_dict


class OllamaBrain(Brain):
    name = "ollama"

    def __init__(self, model: str = "qwen2.5:7b", url: str = "http://127.0.0.1:11434", temperature: float = 0.6) -> None:
        self.model = model
        self.url = url.rstrip("/")
        self.temperature = temperature
        self.last_raw: Any = None

    def _messages(self, system: str, history: list[Message]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        if system:
            out.append({"role": "system", "content": system})
        for m in history:
            if m.role == "user":
                out.append({"role": "user", "content": m.text})
            elif m.role == "assistant":
                msg: dict[str, Any] = {"role": "assistant", "content": m.text}
                if m.tool_calls:
                    msg["tool_calls"] = [{"function": {"name": c.name, "arguments": c.args}} for c in m.tool_calls]
                out.append(msg)
            elif m.role == "tool":
                out.append({"role": "tool", "content": m.text, "tool_name": m.tool_name})
        return out

    async def stream(
        self, system: str, history: list[Message], tools: list[dict[str, Any]]
    ) -> AsyncIterator[TextChunk | ToolCall]:
        self.last_raw = None
        body: dict[str, Any] = {
            "model": self.model,
            "messages": self._messages(system, history),
            "stream": True,
            "options": {"temperature": self.temperature},
        }
        if tools:
            body["tools"] = [{"type": "function", "function": t} for t in tools]
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(120, connect=5)) as client:
                async with client.stream("POST", f"{self.url}/api/chat", json=body) as resp:
                    if resp.status_code == 404:
                        raise BrainError(f"Ollama doesn't have {self.model}. Run: ollama pull {self.model}")
                    resp.raise_for_status()
                    async for line in resp.aiter_lines():
                        if not line.strip():
                            continue
                        data = json.loads(line)
                        if data.get("error"):
                            raise BrainError(f"Ollama error: {data['error']}")
                        msg = data.get("message") or {}
                        if msg.get("content"):
                            yield TextChunk(msg["content"])
                        for call in msg.get("tool_calls") or []:
                            fn = call.get("function", {})
                            yield ToolCall(name=fn.get("name", ""), args=args_to_dict(fn.get("arguments", {})))
                        if data.get("done"):
                            break
        except BrainError:
            raise
        except httpx.ConnectError as exc:
            raise BrainError("Ollama isn't running. Start it with: ollama serve") from exc
        except Exception as exc:  # noqa: BLE001
            raise BrainError(f"Ollama error: {exc}") from exc

    async def see(self, prompt: str, image: bytes, mime: str = "image/png", system: str = "") -> str:
        messages = ([{"role": "system", "content": system}] if system else []) + [
            {"role": "user", "content": prompt, "images": [base64.b64encode(image).decode()]}
        ]
        try:
            async with httpx.AsyncClient(timeout=120) as client:
                r = await client.post(f"{self.url}/api/chat", json={"model": self.model, "messages": messages, "stream": False})
        except httpx.ConnectError as exc:
            raise BrainError("Ollama isn't running. Start it with: ollama serve") from exc
        if r.status_code >= 400:
            raise BrainError(f"{self.model} can't look at pictures; use a vision model such as llava or qwen2.5vl.")
        return (r.json().get("message") or {}).get("content", "").strip()

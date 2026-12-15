"""Rose's thinking: Gemini over plain HTTPS, with a small set of tools.

The key goes only into the ``x-goog-api-key`` request header, never into the
URL, a log line or an error message.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any

import httpx

from .secrets import redact

log = logging.getLogger("rose.brain")

BASE = "https://generativelanguage.googleapis.com/v1beta"
API = BASE + "/models/{model}:generateContent"

# Google limits older models to people who used them before, so a new key gets a 404 on them.
# The default is the one Google recommends for new projects; if it ever goes away too, Rose asks
# Google which models this key can use and switches to the best one (see pick_model).
DEFAULT_MODEL = "gemini-3.5-flash-lite"
PREFERRED = ("gemini-3.5-flash-lite", "gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.1-flash-lite")
_NOT_CHAT = ("tts", "image", "live", "audio", "embedding", "transcribe", "robotics", "preview", "exp",
             "computer-use", "translate", "lyria", "imagen", "veo", "deep-research")


def model_gone(status: int, msg: str) -> bool:
    """Does this error mean the model itself can't be used (retired, renamed or not open to this key)?"""
    m = msg.lower()
    if status == 404:
        return True
    return status == 400 and "model" in m and any(w in m for w in ("not found", "no longer", "not supported",
                                                                   "not available", "unavailable"))


def best_model(names: list[str]) -> str:
    """Pick a chat model from Google's list: a preferred one first, else the newest plain Flash model."""
    clean = [n.removeprefix("models/") for n in names]
    for want in PREFERRED:
        if want in clean:
            return want
    chat = [n for n in clean if n.startswith("gemini-") and "flash" in n and not any(w in n for w in _NOT_CHAT)]

    def version(n: str) -> tuple[float, int]:
        m = re.match(r"gemini-(\d+(?:\.\d+)?)", n)
        return (float(m.group(1)) if m else 0.0, "lite" in n)  # lite first at the same version: it's fastest

    return max(chat, key=version) if chat else ""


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
    model: str = DEFAULT_MODEL
    owner: str = ""
    think: bool = False
    tools: Any = None  # a ToolBox
    history: list[dict[str, Any]] = field(default_factory=list)
    max_turns: int = 12
    client: httpx.AsyncClient | None = None
    switched_from: str = ""      # the model we moved off, if Google refused the configured one
    _think_cfg: bool = True      # send thinkingConfig; dropped if a model refuses it
    _plain: bool = False         # send no generationConfig at all, if a model refuses ours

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
        # Only 2.x models take a thinking budget; newer ones reject it as an invalid argument.
        if not self.think and self._think_cfg and self.model.startswith("gemini-2"):
            body["generationConfig"]["thinkingConfig"] = {"thinkingBudget": 0}
        if self._plain:
            del body["generationConfig"]
        if self.tools is not None and len(self.tools):
            body["tools"] = [{"functionDeclarations": self.tools.declarations()}]
        return body

    async def list_models(self) -> list[str]:
        """Names of the models this key may call with generateContent."""
        names: list[str] = []
        token = ""
        for _ in range(5):  # a few pages is plenty
            params = {"pageSize": "200"} | ({"pageToken": token} if token else {})
            try:
                r = await self.client.get(BASE + "/models", params=params,  # type: ignore[union-attr]
                                          headers={"x-goog-api-key": self.api_key})
            except httpx.HTTPError:
                return names
            if r.status_code != 200:
                return names
            data = r.json()
            names += [m.get("name", "") for m in data.get("models", [])
                      if "generateContent" in (m.get("supportedGenerationMethods") or [])]
            token = data.get("nextPageToken", "")
            if not token:
                break
        return names

    async def _send(self, contents: list[dict[str, Any]]) -> tuple[int, dict[str, Any], str]:
        try:
            r = await self.client.post(API.format(model=self.model), json=self._body(contents),  # type: ignore[union-attr]
                                       headers={"x-goog-api-key": self.api_key})
        except httpx.HTTPError as exc:
            raise BrainError(f"Couldn't reach Gemini ({type(exc).__name__}). Check the internet connection.") from None
        if r.status_code == 200:
            return 200, r.json(), ""
        try:
            msg = r.json().get("error", {}).get("message", "")
        except ValueError:
            msg = ""
        return r.status_code, {}, redact(msg, self.api_key)[:200]

    async def _post(self, contents: list[dict[str, Any]]) -> dict[str, Any]:
        status, data, msg = await self._send(contents)
        for _ in range(3):  # at most three fixes: thinking budget, our settings, or a working model
            if status == 400 and self._think_cfg and self.model.startswith("gemini-2") and (
                    "thinking" in msg.lower() or "invalid argument" in msg.lower()):
                self._think_cfg = False  # this model doesn't take a thinking budget: ask again without it
            elif status == 400 and "invalid argument" in msg.lower() and not self._plain:
                log.warning("Gemini %s refused Rose's generation settings; asking again with its defaults.",
                            self.model)
                self._plain = True
            elif model_gone(status, msg) and not self.switched_from:
                new = best_model(await self.list_models())
                if not new or new == self.model:
                    break
                log.warning("Gemini model %s isn't available to this key (%s); switching to %s. "
                            "Set gemini_model in rose.toml to choose another.", self.model, status, new)
                self.switched_from, self.model = self.model, new
            else:
                break
            status, data, msg = await self._send(contents)
        if status == 200:
            return data
        if status in (400, 401, 403) and "key" in msg.lower():
            raise BrainError("Gemini didn't accept the key. Run `rose key` to enter it again.")
        if status == 429:
            raise BrainError("Gemini says we've hit the usage limit for now.")
        if model_gone(status, msg):
            raise BrainError(f"Gemini model {self.model} isn't available to your key. Run `rose models` "
                             "to see the ones that are, and set gemini_model in rose.toml.")
        raise BrainError(f"Gemini returned an error ({status}). {msg}".strip())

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

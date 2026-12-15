"""Backup brain: local ears and voice (Whisper + Kokoro, like Hybrid), thinking on your OWN key for a second cloud
provider that speaks the OpenAI chat format (Groq, OpenRouter, or any other you set in .env).

ROSE switches here when every Gemini model is out of quota, says so, and every QUOTA_RECHECK_MIN minutes asks Gemini
for a one-word answer; once Gemini answers it switches back to the brain it came from. Only your own keys are used.
"""
import asyncio
import json
import logging
import time
from types import SimpleNamespace

import config
from brain_local import SENTENCE_END, LocalBrain, _text_tool_call
from prompt import system_prompt

log = logging.getLogger("rose")


def configured() -> tuple[bool, str]:
    if not config.BACKUP_PROVIDER:
        return False, "no backup provider set (BACKUP_PROVIDER in .env)"
    if not config.BACKUP_API_KEY:
        return False, "no BACKUP_API_KEY in .env"
    if not config.BACKUP_BASE_URL:
        return False, "no BACKUP_BASE_URL for this provider"
    if not config.BACKUP_MODEL:
        return False, "no BACKUP_MODEL in .env"
    return True, ""


def to_openai(messages: list[dict]) -> list[dict]:
    """ROSE's history (Ollama style: tool results carry tool_name) -> OpenAI chat messages, where each tool call
    has an id and each tool result names the id it answers. Results are matched to calls in order."""
    out, waiting = [], []
    n = 0
    for m in messages:
        role = m.get("role")
        if role == "assistant" and m.get("tool_calls"):
            calls = []
            for c in m["tool_calls"]:
                n += 1
                f = c["function"]
                args = f.get("arguments")
                calls.append({"id": f"call_{n}", "type": "function",
                              "function": {"name": f["name"],
                                           "arguments": args if isinstance(args, str) else json.dumps(args or {})}})
            waiting = [c["id"] for c in calls]
            out.append({"role": "assistant", "content": m.get("content") or None, "tool_calls": calls})
        elif role == "tool":
            if not waiting:                  # a result with no call left to answer: keep it as a plain note
                out.append({"role": "user", "content": f"[Tool result: {m.get('content', '')}]"})
                continue
            out.append({"role": "tool", "tool_call_id": waiting.pop(0), "content": str(m.get("content", ""))})
        else:
            out.append({"role": role, "content": m.get("content", "")})
    return out


class BackupBrain(LocalBrain):
    key = "backup"

    def __init__(self, a):
        super().__init__(a)
        self.http = None
        self.came_from = ""                  # the brain to go back to once Gemini answers again
        self.recheck_task: asyncio.Task | None = None

    @property
    def label(self) -> str:
        return config.BACKUP_LABEL

    def available(self) -> tuple[bool, str]:
        import importlib.util
        ok, why = configured()
        if not ok:
            return ok, why
        if any(importlib.util.find_spec(m) is None for m in ("httpx", "faster_whisper", "kokoro_onnx")):
            return False, "speech packages missing (pip install -r requirements.txt)"
        return True, ""

    async def prepare(self):
        if self.unload_task:
            self.unload_task.cancel()
            self.unload_task = None
        if self.stt is None or self.tts is None:
            self.a.ui.send(type="notice", text="Loading speech models…")
            from stt import STT
            from tts import TTS
            from prompt import vocabulary
            if self.stt is None:
                self.stt = await asyncio.to_thread(STT.shared, vocabulary())
            if self.tts is None:
                self.tts = await asyncio.to_thread(TTS)
        if self.http is None:
            import httpx
            self.http = httpx.AsyncClient(base_url=config.BACKUP_BASE_URL.rstrip("/"), timeout=60,
                                          headers={"Authorization": f"Bearer {config.BACKUP_API_KEY}"})
        self.system = system_prompt("backup") + (
            "\n\nYou are speaking through a local voice: keep every reply short and plain (no markdown, lists or "
            "emoji), one to three sentences unless asked for more.")
        self.warm = True
        self.came_from = getattr(self.a, "quota_from", "") or self.came_from
        if self.came_from and not (self.recheck_task and not self.recheck_task.done()):
            self.recheck_task = asyncio.create_task(self._recheck_gemini())

    async def release(self):
        if self.recheck_task:
            self.recheck_task.cancel()
            self.recheck_task = None
        if self.warm:
            self.unload_task = asyncio.create_task(self._unload_later())

    async def _unload_later(self):
        try:
            await asyncio.sleep(max(config.LOCAL_KEEP_WARM_MIN, 0) * 60)
            if self.a.active != self.key:
                self.stt = self.tts = None             # frees the GPU memory Whisper and Kokoro hold
                self.warm = False
        except asyncio.CancelledError:
            raise

    async def greet(self):
        self.say(f"{self.label} here.")

    async def _keepalive(self):
        await asyncio.Event().wait()                    # nothing to keep warm: the model lives in the cloud

    # ---- going back to Gemini --------------------------------------------------------------------
    async def _recheck_gemini(self):
        from google.genai import types
        try:
            while True:
                await asyncio.sleep(config.QUOTA_RECHECK_MIN * 60)
                if self.a.active != self.key or not self.a.client or not self.came_from:
                    continue
                import privacy
                if privacy.offline():
                    continue
                try:
                    privacy.record("gemini-text", "quota check")
                    await asyncio.wait_for(self.a.client.aio.models.generate_content(
                        model=config.HYBRID_MODELS[0], contents="Reply with: ok",
                        config=types.GenerateContentConfig(max_output_tokens=4)), 20)
                except Exception as e:
                    log.info("backup: Gemini still unavailable (%s)", str(e)[:80])
                    continue
                back = self.came_from
                self.came_from = ""
                self.a.quota_from = ""
                self.a.ui.send(type="notice", text=f"Your Gemini quota is back; switching from {self.label} to "
                                                   f"{self.a.brains[back].label}.")
                self.a.request_switch(back, "quota-back")
                return
        except asyncio.CancelledError:
            pass

    # ---- one model reply ----------------------------------------------------------------------
    async def _generate(self, tools: bool = True, extra: list | None = None) -> tuple[str, list]:
        import privacy
        if privacy.offline():
            raise RuntimeError("offline mode is on: nothing leaves this PC")
        privacy.record("backup-text", config.BACKUP_PROVIDER)
        messages = to_openai([{"role": "system", "content": self.system}] + self.history + (extra or []))
        body = {"model": config.BACKUP_MODEL, "messages": messages, "stream": True, "temperature": 0.4,
                "max_tokens": 600}
        tl = self._turn_tools() if tools else []
        if tl:
            body["tools"] = tl
        text, buf, first = "", "", True
        pending: dict[int, dict] = {}            # streamed tool calls arrive in pieces, by index
        async with self.http.stream("POST", "/chat/completions", json=body) as r:
            if r.status_code >= 400:
                detail = (await r.aread()).decode(errors="replace")[:200]
                raise RuntimeError(f"{self.label} answered {r.status_code}: {detail}")
            async for line in r.aiter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    delta = (json.loads(data).get("choices") or [{}])[0].get("delta") or {}
                except ValueError:
                    continue
                for tc in delta.get("tool_calls") or []:
                    slot = pending.setdefault(tc.get("index", 0), {"name": "", "args": ""})
                    f = tc.get("function") or {}
                    slot["name"] += f.get("name") or ""
                    slot["args"] += f.get("arguments") or ""
                piece = delta.get("content")
                if piece:
                    self.a.awaiting = False
                    text += piece
                    buf += piece
                    *done, buf = SENTENCE_END.split(buf)
                    for s in done:
                        if s.strip():
                            self.a.caption("rose", s.strip() + " ", new=first)
                            first = False
                            self.say(s)
        calls = []
        for slot in pending.values():
            try:
                args = json.loads(slot["args"] or "{}")
            except ValueError:
                args = {}
            if slot["name"]:
                calls.append(SimpleNamespace(function=SimpleNamespace(name=slot["name"], arguments=args)))
        if calls:
            self.picker.used({c.function.name for c in calls})
        elif (fake := _text_tool_call(text, self.tool_names)):
            calls, text, buf = [fake], "", ""
            self.a.cap_who = None
        if buf.strip():
            self.a.caption("rose", buf.strip(), new=first)
            self.say(buf)
        return text.strip(), calls


def quota_fallback(a, came_from: str) -> str:
    """The brain to use when Gemini is out of quota: your backup key first, then Qwen on this PC. Remembers where it
    came from so the backup can switch back later. Returns "" when neither is ready."""
    for k in ("backup", "qwen"):
        if k in a.brains and a.brains[k].available()[0]:
            a.quota_from = came_from
            return k
    return ""


def quota_notice(a, target: str) -> str:
    if target == "backup":
        return f"Your Gemini quota is used up, so ROSE is now using your {a.brains[target].label} key."
    return f"Your Gemini quota is used up, so ROSE is now using {a.brains[target].label} on this PC."

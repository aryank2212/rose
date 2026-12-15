"""ROSE as Hermes Agent's brain. Hermes (on Anton) talks to any OpenAI-style endpoint; this is one, on this PC, so
whatever he types to Hermes, in its terminal chat or on Telegram through Hermes's gateway, is answered by ROSE:
same memory, tools and approval rules as the notch chat. Nothing is spoken aloud; the answer goes back to Hermes.

  GET  /v1/models            -> one model, "rose"
  POST /v1/chat/completions  -> his last message, answered by ROSE (stream or not)

Hermes also asks its model for small chores (a session title, a summary when its history gets long). Those come
without tools and are answered by a plain cloud model, so they never reach ROSE's memory as things he said.

It is also the Oracle for Anton's own Hermes service (the Telegram bot "Hermes" that sends his status reports):
that bot hands every plain message to an "Oracle" on this PC (port 8003, its HERMES_ORACLE_URL):

  POST /v1/ask, /v1/agent    {"message", "history", "context"} -> {"reply", "model"}
  POST /v1/decide            the bot's automatic recovery (restart/stop containers): not answered (503), so it stays
                             with him, as before

Only Anton's addresses (MACHINES anton=...) and this PC may connect, and every request needs a key: the one in
~/.local/share/rose/hermes_link.key (mode 600; Hermes Agent keeps it as ROSE_LINK_KEY in ~/.hermes/.env), or the
Hermes bot's own token, kept in ~/.local/share/rose/hermes_oracle.key (its HERMES_ORACLE_TOKEN).
Ports HERMES_LINK_PORT (8766) and HERMES_ORACLE_PORT (8003); HERMES_LINK=0 turns it off.
"""
import asyncio
import hmac
import ipaddress
import json
import logging
import os
import re
import secrets
import socket
import time
import uuid

import config

log = logging.getLogger("rose.hermes_link")
PORT = int(os.environ.get("HERMES_LINK_PORT") or 8766)
KEY_PATH = config.DATA_DIR / "hermes_link.key"
ORACLE_KEY_PATH = config.DATA_DIR / "hermes_oracle.key"
ORACLE_PORT = int(os.environ.get("HERMES_ORACLE_PORT") or 8003)
ORACLE_TIMEOUT_S = 110                                  # the bot waits 120 s
CONTEXT_MAX = 1500
MODEL = "rose"
MAX_BODY = 16 * 1024 * 1024
KEEPALIVE_S = 10
TURN_TIMEOUT_S = 600


def enabled() -> bool:
    if config.FRIEND and os.environ.get("HERMES_LINK") != "1":
        return False                    # a friend build has no Hermes unless its owner sets one up themselves
    return os.environ.get("HERMES_LINK", "1") != "0" and "anton" in config.MACHINES


def key() -> str:
    """The shared key, made once."""
    try:
        k = KEY_PATH.read_text().strip()
        if k:
            return k
    except OSError:
        pass
    KEY_PATH.parent.mkdir(parents=True, exist_ok=True)
    k = secrets.token_urlsafe(32)
    fd = os.open(KEY_PATH, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(k + "\n")
    return k


def keys() -> list[str]:
    out = [key()]
    try:
        k = ORACLE_KEY_PATH.read_text().strip()
        if k:
            out.append(k)
    except OSError:
        pass
    return out


def allowed_peers() -> set[str]:
    """Anton's addresses (resolved once) and this PC."""
    out = {"127.0.0.1", "::1"}
    for h in (config.MACHINES.get("anton", "").split("|")):
        host = h.strip().rpartition("@")[2].strip()
        if not host:
            continue
        try:
            out.add(str(ipaddress.ip_address(host)))
        except ValueError:
            try:
                out.update(ai[4][0] for ai in socket.getaddrinfo(host, None))
            except OSError:
                pass
    return out


def _peer_ok(peer: str, peers: set[str]) -> bool:
    try:
        ip = ipaddress.ip_address(peer)
    except ValueError:
        return False
    if getattr(ip, "ipv4_mapped", None):
        ip = ip.ipv4_mapped
    return str(ip) in peers


def _text_of(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(str(p.get("text", "")) for p in content if isinstance(p, dict) and p.get("type") in ("text", "input_text"))
    return ""


def last_user_text(messages: list) -> str:
    for m in reversed(messages or []):
        if isinstance(m, dict) and m.get("role") == "user":
            t = _text_of(m.get("content")).strip()
            if t:
                return t
    return ""


def is_chore(body: dict) -> bool:
    """A Hermes chore (title, summary...), not his message: Hermes's real turns always carry its tools."""
    return not body.get("tools")


def _completion(text: str, model: str = MODEL) -> dict:
    return {"id": "chatcmpl-" + uuid.uuid4().hex[:24], "object": "chat.completion", "created": int(time.time()),
            "model": model, "choices": [{"index": 0, "message": {"role": "assistant", "content": text},
                                         "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}}


def _chunk(cid: str, delta: dict, finish=None) -> bytes:
    d = {"id": cid, "object": "chat.completion.chunk", "created": int(time.time()), "model": MODEL,
         "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
    return b"data: " + json.dumps(d, ensure_ascii=False).encode() + b"\n\n"


async def answer_him(a, text: str, via: str = "hermes") -> str:
    """His message, answered by ROSE's text brain (the notch chat's)."""
    import ctl
    out = await ctl.chat(a, json.dumps({"text": text, "via": via}))
    try:
        d = json.loads(out)
    except ValueError:
        return out
    return d.get("text") or ("ROSE: " + d.get("error", "no answer"))


async def chore(a, body: dict) -> str:
    """A small job for Hermes (a title, a summary), done by a plain cloud model."""
    import llm
    from google.genai import types
    if not a.client:
        return ""
    parts, system = [], []
    for m in body.get("messages") or []:
        if not isinstance(m, dict):
            continue
        t = _text_of(m.get("content"))
        if m.get("role") == "system":
            system.append(t)
        elif t:
            parts.append(f"{m.get('role', 'user')}: {t}")
    cfg = types.GenerateContentConfig(system_instruction="\n".join(system)[:20000] or None, temperature=0.3)
    _, text = await llm.hedged(a.client, config.HYBRID_MODELS, "\n\n".join(parts)[-200000:], cfg)
    return text.strip()


class Link:
    def __init__(self, a):
        self.a = a
        self.keys = keys()
        self.peers = allowed_peers()

    async def serve(self):
        servers = [await asyncio.start_server(self.handle, host=None, port=p, limit=1 << 20) for p in (PORT, ORACLE_PORT)]
        log.info("Hermes link on ports %d and %d (from %s)", PORT, ORACLE_PORT, ", ".join(sorted(self.peers)))
        await asyncio.gather(*(s.serve_forever() for s in servers))

    async def handle(self, reader, writer):
        try:
            await self._handle(reader, writer)
        except (ConnectionError, asyncio.IncompleteReadError, asyncio.TimeoutError):
            pass
        except Exception:                                            # noqa: BLE001
            log.exception("hermes link request failed")
        finally:
            try:
                writer.close()
            except Exception:                                        # noqa: BLE001
                pass

    async def _send(self, writer, status: int, body: dict | str, ctype="application/json"):
        data = (json.dumps(body, ensure_ascii=False) if isinstance(body, dict) else body).encode()
        reason = {200: "OK", 400: "Bad Request", 401: "Unauthorized", 403: "Forbidden", 404: "Not Found",
                  413: "Payload Too Large", 500: "Internal Server Error", 503: "Service Unavailable"}.get(status, "OK")
        writer.write(f"HTTP/1.1 {status} {reason}\r\nContent-Type: {ctype}\r\nContent-Length: {len(data)}\r\n"
                     f"Connection: close\r\n\r\n".encode() + data)
        await writer.drain()

    async def _handle(self, reader, writer):
        peer = (writer.get_extra_info("peername") or ("",))[0]
        if not _peer_ok(peer, self.peers):
            log.warning("hermes link: refused a connection from %s", peer)
            return
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 15)
        lines = head.decode("latin-1").split("\r\n")
        method, path, *_ = (lines[0].split(" ") + ["", ""])[:3]
        headers = {k.strip().lower(): v.strip() for k, _, v in (l.partition(":") for l in lines[1:] if ":" in l)}
        path = path.split("?", 1)[0]
        if path in ("/health", "/v1/health"):
            return await self._send(writer, 200, {"ok": True})
        auth = headers.get("authorization", "")
        given = auth[7:].strip() if auth.lower().startswith("bearer ") else headers.get("x-api-key", "")
        if not any(hmac.compare_digest(given.encode(), k.encode()) for k in self.keys):
            log.warning("hermes link: a request from %s with a wrong key", peer)
            return await self._send(writer, 401, {"error": {"message": "wrong key", "type": "auth"}})
        if method == "GET" and path in ("/v1/models", "/models"):
            return await self._send(writer, 200, {"object": "list", "data": [
                {"id": MODEL, "object": "model", "created": 0, "owned_by": "rose", "context_length": 128000}]})
        if method == "POST" and path in ("/v1/ask", "/v1/agent", "/v1/decide"):
            return await self._oracle(reader, writer, headers, path)
        if method != "POST" or path not in ("/v1/chat/completions", "/chat/completions"):
            return await self._send(writer, 404, {"error": {"message": "not here", "type": "not_found"}})
        n = int(headers.get("content-length") or 0)
        if n <= 0 or n > MAX_BODY:
            return await self._send(writer, 413 if n else 400, {"error": {"message": "bad body size"}})
        try:
            body = json.loads(await asyncio.wait_for(reader.readexactly(n), 60))
        except ValueError:
            return await self._send(writer, 400, {"error": {"message": "not JSON"}})
        if not isinstance(body, dict):
            return await self._send(writer, 400, {"error": {"message": "not an object"}})
        if is_chore(body):
            job = self._chore(body)
        else:
            text = last_user_text(body.get("messages"))
            if not text:
                return await self._send(writer, 400, {"error": {"message": "no message from him"}})
            log.info("hermes link: a message from Hermes (%d chars)", len(text))
            job = answer_him(self.a, re.sub(r"\s+\n", "\n", text)[:8000])
        task = asyncio.ensure_future(asyncio.wait_for(job, TURN_TIMEOUT_S))
        if body.get("stream"):
            return await self._stream(writer, task)
        try:
            text = await task
        except Exception as e:                                       # noqa: BLE001
            return await self._send(writer, 503, {"error": {"message": f"ROSE couldn't answer: {str(e)[:160]}"}})
        await self._send(writer, 200, _completion(text))

    async def _oracle(self, reader, writer, headers: dict, path: str):
        """Anton's Hermes bot: a message he sent it on Telegram."""
        if path == "/v1/decide":
            return await self._send(writer, 503, {"detail": "ROSE doesn't make recovery decisions; ask him"})
        n = int(headers.get("content-length") or 0)
        if n <= 0 or n > MAX_BODY:
            return await self._send(writer, 400, {"detail": "bad body size"})
        try:
            body = json.loads(await asyncio.wait_for(reader.readexactly(n), 60))
            text = str(body.get("message") or "").strip()
        except (ValueError, AttributeError):
            return await self._send(writer, 400, {"detail": "not JSON"})
        if not text:
            return await self._send(writer, 400, {"detail": "empty message"})
        ctx = re.sub(r"\s+", " ", str(body.get("context") or "")).strip()[:CONTEXT_MAX]
        log.info("hermes link: a Telegram message through the Hermes bot (%d chars)", len(text))
        ask = text[:8000] + (f"\n\n(Anton's status right now, from the Hermes bot, for reference only: {ctx})" if ctx else "")
        try:
            reply = await asyncio.wait_for(answer_him(self.a, ask, "telegram"), ORACLE_TIMEOUT_S)
        except asyncio.TimeoutError:
            reply = "That took me too long, so I stopped. Try it again, or ask me on the PC."
        except Exception as e:                                       # noqa: BLE001
            return await self._send(writer, 503, {"detail": f"ROSE couldn't answer: {str(e)[:160]}"})
        await self._send(writer, 200, {"reply": reply or "Done.", "model": MODEL})

    async def _chore(self, body: dict) -> str:
        try:
            return await chore(self.a, body)
        except Exception as e:                                       # noqa: BLE001
            log.info("hermes link: chore failed: %s", str(e)[:120])
            return ""

    async def _stream(self, writer, task):
        """Server-sent events: comments every few seconds while ROSE works (so Hermes doesn't give up), then the
        answer as one piece."""
        cid = "chatcmpl-" + uuid.uuid4().hex[:24]
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nCache-Control: no-cache\r\n"
                     b"Connection: close\r\n\r\n")
        writer.write(_chunk(cid, {"role": "assistant", "content": ""}))
        await writer.drain()
        while True:
            done, _ = await asyncio.wait({task}, timeout=KEEPALIVE_S)
            if done:
                break
            writer.write(b": rose is working\n\n")
            await writer.drain()
        try:
            text = task.result()
        except Exception as e:                                       # noqa: BLE001
            text = f"ROSE couldn't answer: {str(e)[:160]}"
        writer.write(_chunk(cid, {"content": text}) + _chunk(cid, {}, "stop") + b"data: [DONE]\n\n")
        await writer.drain()


async def run(a):
    if not enabled():
        return
    try:
        await Link(a).serve()
    except OSError as e:
        log.warning("Hermes link unavailable: %s", e)

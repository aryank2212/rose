"""The Hermes link (hermes_link.py): an OpenAI-style endpoint that lets Hermes on Anton use ROSE as its brain.
Real sockets on this PC, ROSE's answer and the chore model faked, a throw-away key."""
import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

T = tempfile.mkdtemp()
os.environ["XDG_DATA_HOME"] = T
os.environ["HERMES_LINK_PORT"] = "18766"
os.environ["HERMES_ORACLE_PORT"] = "18003"
os.environ["MACHINES"] = "anton=ak@192.168.1.44|ak@100.77.54.107"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import hermes_link as H  # noqa: E402

fails = 0


def check(name, ok):
    global fails
    print(("PASS " if ok else "FAIL ") + name)
    fails += not ok


k = H.key()
check("a key is made once, kept private", len(k) > 30 and H.key() == k and oct(H.KEY_PATH.stat().st_mode)[-3:] == "600")
peers = H.allowed_peers()
check("Anton's addresses and this PC may connect", {"192.168.1.44", "100.77.54.107", "127.0.0.1"} <= peers)
check("…others may not", not H._peer_ok("192.168.1.99", peers) and not H._peer_ok("10.42.0.5", peers)
      and H._peer_ok("::ffff:192.168.1.44", peers))
check("his last message, text or parts", H.last_user_text([{"role": "user", "content": "old"}, {"role": "assistant",
      "content": "x"}, {"role": "user", "content": [{"type": "text", "text": "what's on today?"}]}]) == "what's on today?")
check("a turn with tools is his; one without is a chore", not H.is_chore({"tools": [{"x": 1}]}) and H.is_chore({}))

seen, vias = [], []


async def fake_answer(a, text, via="hermes"):
    seen.append(text)
    vias.append(via)
    await asyncio.sleep(0.3)
    return "You have a class at 10."


async def fake_chore(a, body):
    return "Today's plan"


H.answer_him = fake_answer
H.chore = fake_chore
H.KEEPALIVE_S = 0.1


async def request(method, path, body=None, key=k, port=None):
    r, w = await asyncio.open_connection("127.0.0.1", port or H.PORT)
    data = json.dumps(body).encode() if body is not None else b""
    hdr = f"{method} {path} HTTP/1.1\r\nHost: x\r\nContent-Length: {len(data)}\r\n"
    if key:
        hdr += f"Authorization: Bearer {key}\r\n"
    w.write(hdr.encode() + b"\r\n" + data)
    await w.drain()
    raw = await r.read()
    w.close()
    head, _, rest = raw.partition(b"\r\n\r\n")
    return int(head.split(b" ")[1]), rest.decode()


async def main():
    link = H.Link(object())
    server = asyncio.ensure_future(link.serve())
    await asyncio.sleep(0.2)
    st, _ = await request("GET", "/v1/models", key="wrong")
    check("a wrong key is refused", st == 401)
    st, _ = await request("GET", "/v1/models", key="")
    check("no key is refused", st == 401)
    st, out = await request("GET", "/v1/models")
    check("the model list", st == 200 and json.loads(out)["data"][0]["id"] == "rose")
    msg = {"model": "rose", "tools": [{"type": "function", "function": {"name": "terminal"}}],
           "messages": [{"role": "system", "content": "You are Hermes"}, {"role": "user", "content": "what's on today?"}]}
    st, out = await request("POST", "/v1/chat/completions", msg)
    d = json.loads(out)
    check("his message is answered by ROSE", st == 200 and d["choices"][0]["message"]["content"] == "You have a class at 10."
          and seen == ["what's on today?"])
    st, out = await request("POST", "/v1/chat/completions", dict(msg, stream=True))
    events = [l[6:] for l in out.split("\n") if l.startswith("data: ")]
    text = "".join(json.loads(e)["choices"][0]["delta"].get("content", "") for e in events if e != "[DONE]")
    check("…streamed too, with keep-alives while it works", st == 200 and text == "You have a class at 10."
          and events[-1] == "[DONE]" and ": rose is working" in out)
    st, out = await request("POST", "/v1/chat/completions", {"messages": [{"role": "user", "content": "Title this chat"}]})
    check("a chore never reaches ROSE", json.loads(out)["choices"][0]["message"]["content"] == "Today's plan" and len(seen) == 2)
    st, _ = await request("POST", "/v1/chat/completions", {"tools": [1], "messages": [{"role": "assistant", "content": "x"}]})
    check("no message from him: refused", st == 400)
    st, _ = await request("GET", "/v1/secret")
    check("anything else: not found", st == 404)
    st, out = await request("GET", "/health", key="")
    check("health needs no key", st == 200)
    # ---- the Oracle for Anton's Hermes bot (Telegram) ----
    st, _ = await request("POST", "/v1/ask", {"message": "yo"}, key="bot-token", port=H.ORACLE_PORT)
    check("the bot's token isn't known yet: refused", st == 401)
    H.ORACLE_KEY_PATH.write_text("bot-token\n")
    link.keys = H.keys()
    seen.clear()
    vias.clear()
    st, out = await request("POST", "/v1/agent", {"message": "is anton ok?", "history": [], "context": "containers 52/53 up"},
                            key="bot-token", port=H.ORACLE_PORT)
    d = json.loads(out)
    check("a Telegram message is answered by ROSE", st == 200 and d["reply"] == "You have a class at 10." and d["model"] == "rose")
    check("…told it came from Telegram, with Anton's status", vias == ["telegram"] and seen[0].startswith("is anton ok?")
          and "containers 52/53 up" in seen[0])
    st, _ = await request("POST", "/v1/ask", {"message": "hi"}, key="bot-token", port=H.ORACLE_PORT)
    check("/v1/ask works too", st == 200 and len(seen) == 2)
    st, out = await request("POST", "/v1/decide", {"situation": "restart x?"}, key="bot-token", port=H.ORACLE_PORT)
    check("recovery decisions are never made by ROSE", st == 503 and len(seen) == 2)
    st, _ = await request("POST", "/v1/ask", {"message": ""}, key="bot-token", port=H.ORACLE_PORT)
    check("an empty message: refused", st == 400)
    st, _ = await request("POST", "/v1/ask", {"message": "hi"}, key="wrong", port=H.ORACLE_PORT)
    check("a wrong token: refused", st == 401)

    link.peers = {"10.0.0.1"}
    r, w = await asyncio.open_connection("127.0.0.1", H.PORT)
    w.write(b"GET /health HTTP/1.1\r\n\r\n")
    await w.drain()
    try:
        got = await r.read()
    except ConnectionResetError:
        got = b""
    check("a stranger's connection is dropped", got == b"")
    server.cancel()


asyncio.run(main())
print("ALL PASSED" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)

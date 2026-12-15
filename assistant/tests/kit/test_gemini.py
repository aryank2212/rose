"""Drives the real google-genai library against a local stand-in for Gemini,
to check the tool loop, streaming and thought signatures."""

import json

import pytest

genai = pytest.importorskip("google.genai")
from aiohttp import web  # noqa: E402

from rosekit.brain.base import Conversation  # noqa: E402
from rosekit.brain.gemini import GeminiBrain  # noqa: E402
from rosekit.core.activity import ActivityLog  # noqa: E402
from rosekit.core.guard import Guard  # noqa: E402
from rosekit.core.tools import Tool, ToolBox  # noqa: E402


async def test_gemini_tool_loop(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    seen = []

    async def handler(request):
        seen.append(await request.json())
        resp = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await resp.prepare(request)
        if len(seen) == 1:
            parts = [[{"functionCall": {"name": "open_app", "args": {"name": "Spotify"}},
                       "thoughtSignature": "c2ln"}]]
        else:
            parts = [[{"text": "Spotify is open. "}], [{"text": "Anything else?"}]]
        for p in parts:
            chunk = {"candidates": [{"content": {"role": "model", "parts": p}}]}
            await resp.write(f"data: {json.dumps(chunk)}\n\n".encode())
        await resp.write_eof()
        return resp

    app = web.Application()
    app.router.add_post("/{tail:.*}", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]  # noqa: SLF001
    try:
        brain = GeminiBrain("test-key")
        brain.client = genai.Client(api_key="test-key",
                                    http_options=genai.types.HttpOptions(base_url=f"http://127.0.0.1:{port}"))
        box = ToolBox(Guard(ActivityLog()))

        async def open_app(name):
            return f"Opened {name}."

        box.add(Tool("open_app", "Open an app", open_app,
                     {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}))
        said = []

        async def on(s):
            said.append(s)

        reply = await Conversation(brain, box, "You are Rose.").ask("open spotify", on)
    finally:
        await runner.cleanup()
    assert reply == "Spotify is open. Anything else?"
    assert said == ["Spotify is open.", "Anything else?"]
    second = seen[1]["contents"]
    assert [c["role"] for c in second] == ["user", "model", "user"]
    assert "thoughtSignature" in json.dumps(second[1])
    assert second[2]["parts"][0]["functionResponse"]["response"] == {"result": "Opened Spotify."}

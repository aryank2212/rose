import asyncio
import json
import os
import re
import stat
from pathlib import Path

import httpx
import numpy as np
import pytest

from rose import secrets, tools
from rose.assistant import Rose
from rose.audio import FRAME, Segmenter, resample
from rose.brain import Gemini
from rose.config import DEFAULTS, load_settings
from rose.stt import clean, split_wake

ROOT = Path(__file__).resolve().parent.parent
FAKE_KEY = "test-key-" + "x" * 30


# -- speech detection ----------------------------------------------------------------------
def tone(seconds: float, amp: float, rate: int = 16000) -> np.ndarray:
    t = np.arange(int(seconds * rate)) / rate
    return (amp * np.sin(2 * np.pi * 220 * t)).astype(np.float32)


def frames(x: np.ndarray):
    for i in range(0, len(x) - FRAME + 1, FRAME):
        yield x[i:i + FRAME]


def run_seg(audio: np.ndarray, **kw) -> list[np.ndarray]:
    seg = Segmenter(**kw)
    return [u for f in frames(audio) if (u := seg.feed(f)) is not None]


def test_one_utterance_is_cut_out_of_silence():
    rng = np.random.default_rng(1)
    noise = lambda s: (rng.standard_normal(int(s * 16000)) * 0.002).astype(np.float32)  # noqa: E731
    audio = np.concatenate([noise(1.5), tone(1.2, 0.2) + noise(1.2), noise(1.5)])
    out = run_seg(audio)
    assert len(out) == 1
    assert 1.2 <= len(out[0]) / 16000 <= 2.4  # speech plus a little before and after


def test_two_utterances_and_a_click_is_ignored():
    q = np.zeros(int(16000 * 1.2), dtype=np.float32)
    click = tone(0.06, 0.5)
    audio = np.concatenate([q, click, q, tone(0.8, 0.2), q, tone(0.8, 0.2), q])
    assert len(run_seg(audio)) == 2


def test_learns_a_noisy_room_and_still_hears_speech():
    rng = np.random.default_rng(2)
    room = (rng.standard_normal(16000 * 3) * 0.02).astype(np.float32)
    speech = tone(1.0, 0.25) + (rng.standard_normal(16000) * 0.02).astype(np.float32)
    out = run_seg(np.concatenate([room, speech, room]))
    assert len(out) == 1


def test_quiet_voice_with_more_sensitivity():
    audio = np.concatenate([np.zeros(16000, np.float32), tone(1.0, 0.006), np.zeros(16000, np.float32)])
    assert run_seg(audio, sensitivity=1.0) == []
    assert len(run_seg(audio, sensitivity=2.0)) == 1


def test_long_speech_is_cut_at_the_limit():
    out = run_seg(np.concatenate([np.zeros(16000, np.float32), tone(20, 0.2)]), max_s=15)
    assert len(out) == 1 and len(out[0]) / 16000 <= 15.1


def test_resample_48k_to_16k():
    assert len(resample(np.zeros(1440, np.float32), 48000)) == 480


# -- wake word -----------------------------------------------------------------------------
@pytest.mark.parametrize("text,woke,rest", [
    ("Rose, what time is it?", True, "what time is it?"),
    ("Hey Rose what's the weather", True, "what's the weather"),
    ("Hey, Rose. Open Firefox.", True, "Open Firefox."),
    ("Rows, open spotify", True, "open spotify"),
    ("Rose.", True, ""),
    ("I bought a rose today", False, ""),
    ("what time is it", False, ""),
    ("", False, ""),
])
def test_split_wake(text, woke, rest):
    assert split_wake(text) == (woke, rest)


def test_clean_drops_whisper_noise():
    assert clean(" Thank you. ") == ""
    assert clean("[BLANK_AUDIO]") == ""
    assert clean("  open   firefox ") == "open firefox"


# -- settings and the key ------------------------------------------------------------------
def test_settings_override_and_bad_types(tmp_path):
    f = tmp_path / "rose.toml"
    f.write_text('wake_word = "rose"\nfollow_up_seconds = 12\nspeak = "yes"\nnope = 1\n')
    s = load_settings(f)
    assert s["follow_up_seconds"] == 12.0 and s["speak"] is True and "nope" not in s
    assert set(s) == set(DEFAULTS)


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.setenv("ROSE_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("ROSE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(secrets, "env_files", lambda: [tmp_path / "cfg" / ".env", tmp_path / "repo.env"])
    return tmp_path


def test_save_key_is_owner_only_and_keeps_other_lines(cfg):
    env = cfg / "cfg" / ".env"
    env.parent.mkdir(parents=True)
    env.write_text("OTHER=1\nGEMINI_API_KEY=old\n")
    secrets.save_key(FAKE_KEY)
    text = env.read_text()
    assert "OTHER=1" in text and text.count("GEMINI_API_KEY=") == 1 and FAKE_KEY in text
    if os.name != "nt":
        assert stat.S_IMODE(env.stat().st_mode) == 0o600
    assert secrets.find_key() == (FAKE_KEY, str(env))


def test_key_order_env_then_files(cfg, monkeypatch):
    (cfg / "repo.env").write_text('GEMINI_API_KEY="from-repo-file-123"\n')
    assert secrets.find_key()[0] == "from-repo-file-123"
    monkeypatch.setenv("GEMINI_API_KEY", "from-env-123456")
    assert secrets.find_key() == ("from-env-123456", "environment")


def test_bad_key_refused(cfg):
    with pytest.raises(ValueError):
        secrets.save_key("has space")
    with pytest.raises(ValueError):
        secrets.save_key("   ")


def test_log_lines_never_show_the_key(tmp_path):
    import logging

    stream = tmp_path / "log.txt"
    h = logging.FileHandler(stream)
    h.setFormatter(secrets.RedactingFormatter("%(message)s", FAKE_KEY))
    lg = logging.getLogger("leaktest")
    lg.addHandler(h)
    lg.error("oops %s", FAKE_KEY)
    try:
        raise RuntimeError("bad " + FAKE_KEY)
    except RuntimeError:
        lg.exception("trace")
    h.close()
    text = stream.read_text()
    assert FAKE_KEY not in text and secrets.REDACTED in text


def test_env_files_are_gitignored():
    ignore = (ROOT / ".gitignore").read_text().splitlines()
    assert ".env" in ignore and "*.env" in ignore


def test_no_real_keys_anywhere_in_the_repo():
    pattern = re.compile(r"AIza[0-9A-Za-z_\-]{20,}")
    for p in ROOT.rglob("*"):
        if p.is_file() and ".git" not in p.parts and p.suffix in {".py", ".md", ".toml", ".html", ".sh", ".txt", ".env",
                                                                    ".example", ""}:
            assert not pattern.search(p.read_text(errors="ignore")), p


# -- the brain -----------------------------------------------------------------------------
def gemini_with(handler) -> Gemini:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return Gemini(FAKE_KEY, tools=tools.build(), client=client)


async def test_key_goes_in_header_not_url_and_tool_loop_works():
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        body = json.loads(req.content)
        if len(seen) == 1:
            assert body["tools"][0]["functionDeclarations"]
            assert "thinkingConfig" not in body["generationConfig"]  # 3.x models refuse a budget
            return httpx.Response(200, json={"candidates": [{"content": {"role": "model", "parts": [
                {"functionCall": {"name": "get_time", "args": {}}}]}}]})
        assert body["contents"][-1]["parts"][0]["functionResponse"]["name"] == "get_time"
        return httpx.Response(200, json={"candidates": [{"content": {"role": "model", "parts": [
            {"text": "It's noon."}]}}]})

    g = gemini_with(handler)
    assert await g.ask("what time is it") == "It's noon."
    for r in seen:
        assert FAKE_KEY not in str(r.url) and r.headers["x-goog-api-key"] == FAKE_KEY
    assert [m["role"] for m in g.history] == ["user", "model"]


async def test_bad_key_message_never_echoes_the_key():
    def handler(_req):
        return httpx.Response(400, json={"error": {"message": f"API key not valid: {FAKE_KEY}"}})

    with pytest.raises(Exception) as e:
        await gemini_with(handler).ask("hi")
    assert "rose key" in str(e.value) and FAKE_KEY not in str(e.value)


async def test_network_error_is_friendly():
    def handler(req):
        raise httpx.ConnectError("boom", request=req)

    with pytest.raises(Exception) as e:
        await gemini_with(handler).ask("hi")
    assert "internet" in str(e.value)


def test_no_key_is_a_clear_error():
    with pytest.raises(Exception, match="rose key"):
        Gemini("")


# -- tools ---------------------------------------------------------------------------------
def test_tools_are_few_and_valid():
    box = tools.build()
    assert 10 <= len(box) <= 16
    for d in box.declarations():
        assert re.fullmatch(r"[a-z_]+", d["name"]) and d["description"]


async def test_unknown_tool_and_bad_args_dont_crash():
    box = tools.build()
    assert "no tool" in await box.call("rm_rf", {})
    assert "failed" in await box.call("set_volume", {"percent": "loud"})


def test_open_website_refuses_odd_urls(monkeypatch):
    opened = []
    monkeypatch.setattr(tools.webbrowser, "open", opened.append)
    assert "doesn't look" in tools.open_website("javascript:alert(1)")
    assert tools.open_website("github.com/aryank2212") == "Opened github.com."
    assert opened == ["https://github.com/aryank2212"]


def test_find_app_by_name_and_part(tmp_path):
    entries = {"firefox": Path("firefox.desktop"), "visual studio code": Path("code.desktop"),
               "code": Path("code.desktop")}
    assert tools.find_app("Firefox", entries).name == "firefox.desktop"
    assert tools.find_app("visual studio", entries).name == "code.desktop"
    assert tools.find_app("nothing", entries) is None


def test_notes_round_trip(cfg):
    assert tools.read_notes() == "You have no notes yet."
    tools.take_note("buy milk")
    assert "buy milk" in tools.read_notes()


async def test_timer_announces():
    said = []

    async def say(t):
        said.append(t)

    box = tools.build(say)
    assert "Timer set" in await box.call("set_timer", {"minutes": 0.001, "label": "tea"})
    await asyncio.sleep(1.2)
    assert said == ["Your tea timer is done."]


# -- the whole loop with fakes -----------------------------------------------------------
class FakeSTT:
    def __init__(self, texts):
        self.texts = list(texts)
        self.last_seconds = 0.1

    async def transcribe(self, _audio):
        return self.texts.pop(0)


class FakeBrain:
    def __init__(self):
        self.asked = []

    async def ask(self, text):
        self.asked.append(text)
        return f"answer to {text}"


class FakeVoice:
    def __init__(self):
        self.said = []

    async def say(self, t):
        self.said.append(t)

    def stop(self):
        pass


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def make(texts):
    events, clock = [], Clock()
    r = Rose(dict(DEFAULTS), FakeBrain(), FakeSTT(texts), FakeVoice(), events.append, clock)
    return r, events, clock


async def test_wake_word_then_follow_up_without_name_then_sleep():
    r, events, clock = make(["Rose, what time is it?", "and the date?", "and the weather?"])
    a = np.zeros(10)
    await r.hear(a)
    assert r.brain.asked == ["what time is it?"] and r.voice.said == ["answer to what time is it?"]
    assert r.state == "listening"
    clock.t += 3
    await r.hear(a)  # inside the follow-up window: no name needed
    assert r.brain.asked[-1] == "and the date?"
    clock.t += 60
    await r.hear(a)  # window closed: ignored
    assert len(r.brain.asked) == 2 and r.state == "asleep"
    assert any(e["type"] == "heard" and not e["for_me"] for e in events)


async def test_name_alone_says_yes_and_opens_the_window():
    r, _e, _c = make(["Hey Rose.", "open firefox"])
    await r.hear(np.zeros(10))
    assert r.voice.said == ["Yes?"] and r.awake()
    await r.hear(np.zeros(10))
    assert r.brain.asked == ["open firefox"]


async def test_speech_not_for_rose_is_ignored():
    r, events, _c = make(["I love roses in the garden"])
    await r.hear(np.zeros(10))
    assert r.brain.asked == [] and events[-1]["state"] == "asleep"


async def test_stop_word_closes_the_window():
    r, _e, _c = make(["Rose, hi", "stop"])
    await r.hear(np.zeros(10))
    await r.hear(np.zeros(10))
    assert r.brain.asked == ["hi"] and not r.awake()


async def test_typed_question_and_brain_error():
    r, events, _c = make([])

    async def broken(_t):
        raise RuntimeError("Gemini didn't accept the key. Run `rose key` to enter it again.")

    r.brain.ask = broken
    reply = await r.answer("hi", typed=True)
    assert "rose key" in reply and any(e["type"] == "error" for e in events)


async def test_mic_paused_while_speaking_and_muted_ignores_speech():
    r, _e, _c = make(["Rose, hi"])

    class Mic:
        paused = False

    r.mic = Mic()
    states = []

    async def say(t):
        states.append(r.mic.paused)

    r.voice.say = say
    await r.hear(np.zeros(10))
    assert states == [True] and r.mic.paused is False
    r.toggle_mute()
    r.utterance(np.zeros(10))
    assert r.queue.empty() and r.state == "muted"


def test_steady_fan_noise_stops_triggering_after_one_long_cut():
    rng = np.random.default_rng(5)
    quiet = (rng.standard_normal(16000) * 0.002).astype(np.float32)
    fan = (rng.standard_normal(16000 * 40) * 0.05).astype(np.float32)
    out = run_seg(np.concatenate([quiet, fan]), max_s=15)
    assert len(out) <= 1

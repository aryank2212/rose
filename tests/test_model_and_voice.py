"""Rose 0.4.1: a Gemini model that works for new keys, and a natural voice on the laptop."""

import asyncio
import json
import types
from pathlib import Path

import httpx
import pytest

from rose import tts, voices
from rose.brain import DEFAULT_MODEL, Gemini, best_model, model_gone
from rose.config import DEFAULTS, load_settings

FAKE_KEY = "test-key-" + "y" * 30
GONE = {"error": {"code": 404, "message": "This model models/gemini-2.5-flash is no longer available to new users."}}
LIST = {"models": [
    {"name": "models/gemini-2.5-flash", "supportedGenerationMethods": ["generateContent"]},
    {"name": "models/gemini-3.8-flash", "supportedGenerationMethods": ["generateContent", "countTokens"]},
    {"name": "models/gemini-3.5-flash-lite", "supportedGenerationMethods": ["generateContent"]},
    {"name": "models/gemini-embedding-2", "supportedGenerationMethods": ["embedContent"]},
]}


def ok(text="Hi."):
    return httpx.Response(200, json={"candidates": [{"content": {"role": "model", "parts": [{"text": text}]}}]})


def brain(handler, model="gemini-2.5-flash"):
    return Gemini(FAKE_KEY, model, client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))


# -- the model -----------------------------------------------------------------------------
def test_default_is_the_model_google_recommends_for_new_keys():
    assert DEFAULT_MODEL == DEFAULTS["gemini_model"] == "gemini-3.5-flash-lite"
    assert Gemini(FAKE_KEY).model == DEFAULT_MODEL


def test_model_setting_and_env_override(tmp_path, monkeypatch):
    f = tmp_path / "rose.toml"
    f.write_text('gemini_model = "gemini-3.8-flash"\n')
    assert load_settings(f)["gemini_model"] == "gemini-3.8-flash"
    monkeypatch.setenv("ROSE_MODEL", "gemini-3.6-flash")
    assert load_settings(f)["gemini_model"] == "gemini-3.6-flash"
    assert load_settings(tmp_path / "missing.toml")["gemini_model"] == "gemini-3.6-flash"


def test_best_model_prefers_known_good_then_newest_plain_flash():
    assert best_model([m["name"] for m in LIST["models"]]) == "gemini-3.5-flash-lite"
    assert best_model(["models/gemini-4.2-flash", "models/gemini-4.2-flash-lite", "models/gemini-4.3-flash-tts",
                       "models/gemini-4.9-flash-preview", "models/gemini-4-pro"]) == "gemini-4.2-flash-lite"
    assert best_model(["models/gemini-embedding-2"]) == ""


def test_model_gone_spots_the_real_error_only():
    assert model_gone(404, GONE["error"]["message"])
    assert model_gone(400, "models/x is not found for API version v1beta")
    assert not model_gone(400, "API key not valid. Please pass a valid API key.")
    assert not model_gone(429, "quota")


async def test_retired_model_switches_to_a_working_one_and_answers():
    calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req)
        assert FAKE_KEY not in str(req.url) and req.headers["x-goog-api-key"] == FAKE_KEY
        if req.method == "GET":
            assert req.url.path == "/v1beta/models"
            return httpx.Response(200, json=LIST)
        if "gemini-2.5-flash:" in req.url.path:
            return httpx.Response(404, json=GONE)
        assert "gemini-3.5-flash-lite:generateContent" in req.url.path
        return ok("Hello Aryan.")

    b = brain(handler)
    assert await b.ask("hello") == "Hello Aryan."
    assert b.model == "gemini-3.5-flash-lite" and b.switched_from == "gemini-2.5-flash"
    assert [r.method for r in calls] == ["POST", "GET", "POST"]
    assert await b.ask("again") == "Hello Aryan."  # stays on the new model, no second lookup
    assert [r.method for r in calls] == ["POST", "GET", "POST", "POST"]


async def test_when_nothing_works_the_error_says_what_to_do():
    def handler(req):
        if req.method == "GET":
            return httpx.Response(200, json={"models": []})
        return httpx.Response(404, json=GONE)

    with pytest.raises(Exception) as e:
        await brain(handler).ask("hi")
    assert "rose models" in str(e.value) and FAKE_KEY not in str(e.value)


async def test_new_models_get_no_thinking_budget():
    bodies = []

    def handler(req):
        body = json.loads(req.content)
        bodies.append(body)
        if "thinkingConfig" in body["generationConfig"]:
            return httpx.Response(400, json={"error": {"message": "Request contains an invalid argument."}})
        return ok()

    b = brain(handler, DEFAULT_MODEL)
    assert await b.ask("hi") == "Hi."
    assert len(bodies) == 1 and "thinkingConfig" not in bodies[0]["generationConfig"]


async def test_model_that_refuses_a_thinking_budget_is_asked_again_without_it():
    bodies = []

    def handler(req):
        body = json.loads(req.content)
        bodies.append(body)
        if "thinkingConfig" in body["generationConfig"]:
            return httpx.Response(400, json={"error": {"message": "Thinking budget is not supported for this model."}})
        return ok()

    b = brain(handler, "gemini-2.5-flash")
    assert await b.ask("hi") == "Hi."
    assert await b.ask("hi") == "Hi."
    assert len(bodies) == 3  # one refusal, then never sent again


# -- the voice -----------------------------------------------------------------------------
class FakeChunk:
    def __init__(self, data, rate=22050):
        self.audio_int16_bytes, self.sample_rate = data, rate


class FakePiperVoice:
    loads = 0

    def __init__(self, path):
        self.path = path

    @classmethod
    def load(cls, path, *a, **k):
        if Path(path).read_bytes() == b"broken":
            raise ValueError("bad onnx")
        cls.loads += 1
        return cls(path)

    def synthesize(self, text, syn_config=None):
        self.cfg = syn_config
        yield FakeChunk(b"\x01\x00" * 10)
        yield FakeChunk(b"\x02\x00" * 10)


class FakeConfig:
    def __init__(self, length_scale=None):
        self.length_scale = length_scale


@pytest.fixture
def fake_piper(tmp_path, monkeypatch):
    monkeypatch.setenv("ROSE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("ROSE_CONFIG_DIR", str(tmp_path / "cfg"))
    FakePiperVoice.loads = 0

    def download_voice(name, folder):
        (Path(folder) / f"{name}.onnx").write_bytes(b"onnx")
        (Path(folder) / f"{name}.onnx.json").write_text("{}")
        return name

    mod = types.SimpleNamespace(__name__="fakepiper", PiperVoice=FakePiperVoice, SynthesisConfig=FakeConfig)
    dl = types.SimpleNamespace(download_voice=download_voice)
    monkeypatch.setattr(voices, "piper", lambda: mod)
    monkeypatch.setattr(voices.importlib, "import_module",
                        lambda n: dl if n == "fakepiper.download_voices" else __import__(n))
    return tmp_path


def test_voice_names_are_english_only():
    assert all(n.startswith("en_") for n in voices.VOICES)
    assert voices.valid_name("en_US-lessac-medium")
    for bad in ("de_DE-thorsten-medium", "../../etc/passwd", "en_US-lessac-medium; rm -rf ~", ""):
        assert not voices.valid_name(bad)
    with pytest.raises(ValueError):
        voices.download("fr_FR-siwis-medium")


def test_without_the_voice_rose_uses_the_backup_then_switches_after_download(fake_piper, monkeypatch):
    monkeypatch.setattr(tts.shutil, "which", lambda n: "/usr/bin/espeak-ng" if n == "espeak-ng" else None)
    v = tts.Voice.from_settings(dict(DEFAULTS))
    assert v.backend == "espeak-ng" and not v.natural and "rose voice" in v.describe()
    name, path = voices.download(voices.DEFAULT_VOICE)
    assert path == voices.voices_dir() / "en_US-lessac-medium.onnx" and path.exists()
    assert v.reload() == "piper" and v.natural and "lessac" in v.describe()


def test_a_voice_that_wont_load_is_removed(fake_piper, monkeypatch):
    def broken(name, folder):
        (Path(folder) / f"{name}.onnx").write_bytes(b"broken")
        (Path(folder) / f"{name}.onnx.json").write_text("{}")
        return name

    import importlib as real

    monkeypatch.setattr(voices.importlib, "import_module",
                        lambda n: types.SimpleNamespace(download_voice=broken) if n.endswith("download_voices")
                        else real.import_module(n))
    with pytest.raises(RuntimeError, match="won't load"):
        voices.download("en_US-amy-medium")
    assert not voices.voice_file("en_US-amy-medium").exists()


async def test_piper_speaks_through_a_player_at_the_voice_rate(fake_piper, monkeypatch):
    voices.download(voices.DEFAULT_VOICE)
    FakePiperVoice.loads = 0  # the download loaded it once to check it
    monkeypatch.setattr(tts.shutil, "which", lambda n: "/usr/bin/pw-play" if n == "pw-play" else None)
    played = []

    async def run(self, cmd, stdin=None, env=None):
        played.append((cmd, stdin))

    monkeypatch.setattr(tts.Voice, "_run", run)
    v = tts.Voice.from_settings(dict(DEFAULTS, speech_rate=1.25))
    v.warm_up()
    await v.say("Hello **Aryan**, see https://example.com")
    cmd, audio = played[0]
    assert cmd[:3] == ["pw-play", "--rate", "22050"]
    assert audio == b"\x01\x00" * 10 + b"\x02\x00" * 10
    assert v.model.cfg.length_scale == pytest.approx(0.8)
    assert FakePiperVoice.loads == 1  # loaded once, kept for every answer


async def test_a_broken_voice_falls_back_instead_of_going_silent(fake_piper, monkeypatch):
    voices.download(voices.DEFAULT_VOICE)
    monkeypatch.setattr(tts.shutil, "which", lambda n: f"/usr/bin/{n}" if n in ("espeak-ng", "pw-play") else None)
    ran = []

    async def run(self, cmd, stdin=None, env=None):
        ran.append(cmd)

    def explode(self, text):
        raise RuntimeError("onnxruntime crashed")

    monkeypatch.setattr(tts.Voice, "_run", run)
    monkeypatch.setattr(tts.Voice, "synth", explode)
    v = tts.Voice.from_settings(dict(DEFAULTS))
    assert v.natural
    await v.say("still here")
    assert v.backend == "espeak-ng" and ran[0][0] == "espeak-ng"


def test_rose_voice_writes_only_the_voice_line(fake_piper):
    f = fake_piper / "cfg" / "rose.toml"
    f.parent.mkdir(parents=True)
    f.write_text('owner_name = "Aryan"\nvoice = "en_US-amy-medium"\n')
    voices.set_voice_setting("en_GB-jenny_dioco-medium", f)
    s = load_settings(f)
    assert s["voice"] == "en_GB-jenny_dioco-medium" and s["owner_name"] == "Aryan"
    assert f.read_text().count("voice =") == 1


def test_piper_is_a_normal_dependency_and_install_script_is_fixed():
    root = Path(__file__).resolve().parent.parent
    deps = root.joinpath("pyproject.toml").read_text()
    assert '"piper-tts>=1.3"' in deps.split("[project.optional-dependencies]")[0]
    sh = root.joinpath("install/install.sh").read_text()
    assert "grep -q libportaudio" not in sh  # pipefail made a found library look missing
    assert 'if [ ! -x "$venv/bin/python" ]' in sh and "uninstall --quiet --yes rose-assistant" in sh


async def test_a_model_that_refuses_our_settings_is_asked_again_with_its_defaults():
    bodies = []

    def handler(req):
        body = json.loads(req.content)
        bodies.append(body)
        if "generationConfig" in body:
            return httpx.Response(400, json={"error": {"message": "Request contains an invalid argument."}})
        return ok("Hi Aryan.")

    b = brain(handler, DEFAULT_MODEL)
    assert await b.ask("hi") == "Hi Aryan."
    assert await b.ask("hi") == "Hi Aryan."
    assert len(bodies) == 3 and "generationConfig" not in bodies[-1]

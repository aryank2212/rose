"""Friend edition and the backup brain: your own second key when Gemini's quota runs out, pronouns, what a friend
build leaves out, and what it says about who can see what. No network: the provider is faked."""
import asyncio
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
T = tempfile.mkdtemp()
os.environ.setdefault("ROSE_INTERACTION", f"{T}/interaction.json")
os.environ.setdefault("ROSE_ANALYTICS_DB", f"{T}/analytics.db")

import config  # noqa: E402

fails = 0


def check(what, ok):
    global fails
    print(("PASS " if ok else "FAIL ") + what)
    fails += not ok


# ---- pronouns ---------------------------------------------------------------------------------------
from prompt import pronouns  # noqa: E402

check("he: the text is unchanged", pronouns("Tell him his plan; he is busy.", "he") == "Tell him his plan; he is busy.")
check("she: him/his/he and sir follow", pronouns('Address him as "sir"; he has his notes.', "she")
      == 'Address her as "ma\'am"; she has her notes.')
check("they: the verb agrees too", pronouns("He is out and he has his phone; ask him.", "they")
      == "They are out and they have their phone; ask them.")
check("words that only contain 'he' are left alone", pronouns("the helper said hello there", "she") == "the helper said hello there")

# ---- about you, for auto-replies ----------------------------------------------------------------------
import autoreply  # noqa: E402

config.ABOUT_USER, config.USER_PRONOUNS = "a design student in Pune", "she"
check("ABOUT_USER is used, in her pronouns", autoreply._about() == "she is a design student in Pune.")
config.ABOUT_USER = ""
check("empty ABOUT_USER: nothing invented", autoreply._about() == "their name, nothing more.")
config.USER_PRONOUNS = "he"
check("the auto-reply prompt no longer names the maker's college or RedClove", "RedClove" not in autoreply.PROMPT
      and "Delhi" not in autoreply.PROMPT)

# ---- OpenAI message format ----------------------------------------------------------------------------
from brain_backup import BackupBrain, quota_fallback, quota_notice, to_openai  # noqa: E402

msgs = to_openai([{"role": "system", "content": "s"}, {"role": "user", "content": "open notes"},
                  {"role": "assistant", "content": "", "tool_calls": [
                      {"function": {"name": "open_app", "arguments": {"name": "notes"}}},
                      {"function": {"name": "volume", "arguments": {"level": 30}}}]},
                  {"role": "tool", "content": "opened", "tool_name": "open_app"},
                  {"role": "tool", "content": "30%", "tool_name": "volume"},
                  {"role": "tool", "content": "stray", "tool_name": "x"}])
calls = msgs[2]["tool_calls"]
check("tool calls get ids and JSON arguments", [c["id"] for c in calls] == ["call_1", "call_2"]
      and json.loads(calls[0]["function"]["arguments"]) == {"name": "notes"})
check("each result answers its call, in order", [m.get("tool_call_id") for m in msgs[3:5]] == ["call_1", "call_2"])
check("a result with no call becomes a plain note", msgs[5]["role"] == "user" and "stray" in msgs[5]["content"])


# ---- which brain takes over --------------------------------------------------------------------------
class B:
    def __init__(self, ok, label):
        self.ok, self.label = ok, label

    def available(self):
        return (self.ok, "" if self.ok else "no")


a = SimpleNamespace(brains={"hybrid": B(True, "Hybrid"), "backup": B(True, "Groq"), "qwen": B(True, "Qwen")},
                    quota_from="")
check("out of quota: your backup key comes before Qwen", quota_fallback(a, "hybrid") == "backup"
      and a.quota_from == "hybrid")
check("the notice names your own key", quota_notice(a, "backup")
      == "Your Gemini quota is used up, so ROSE is now using your Groq key.")
a.brains["backup"].ok = False
check("no backup set up: Qwen, as before", quota_fallback(a, "gemini") == "qwen")
a.brains["qwen"].ok = False
check("nothing ready: no switch", quota_fallback(a, "gemini") == "")


# ---- one streamed reply from the provider ------------------------------------------------------------
class FakeResp:
    def __init__(self, lines, status=200):
        self.lines, self.status_code = lines, status

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def aiter_lines(self):
        for line in self.lines:
            yield line

    async def aread(self):
        return b'{"error": "bad key"}'


class FakeHttp:
    def __init__(self, resp):
        self.resp, self.sent = resp, None

    def stream(self, method, url, json=None):
        self.sent = (method, url, json)
        return self.resp


def sse(delta):
    return "data: " + json.dumps({"choices": [{"delta": delta}]})


ui = SimpleNamespace(send=lambda **k: None)
fake_a = SimpleNamespace(ui=ui, awaiting=True, cap_who=None, caption=lambda *x, **k: None, brains={}, active="backup",
                         client=None, quota_from="")
config.BACKUP_PROVIDER, config.BACKUP_API_KEY, config.BACKUP_MODEL = "groq", "test-key", "some-model"
config.BACKUP_BASE_URL, config.BACKUP_LABEL = "https://example.invalid/v1", "Groq"
b = BackupBrain(fake_a)
spoken = []
b.say = spoken.append
b.system = "sys"
b.history = [{"role": "user", "content": "open notes and say hi"}]
b.request_text = "open notes"
b.http = FakeHttp(FakeResp([
    sse({"content": "Opening notes now. "}),
    sse({"tool_calls": [{"index": 0, "function": {"name": "open_app", "arguments": '{"na'}}]}),
    sse({"tool_calls": [{"index": 0, "function": {"arguments": 'me": "notes"}'}}]}),
    sse({"content": "Done"}), "data: [DONE]"]))
text, calls = asyncio.run(b._generate())
check("the label is the provider's", b.label == "Groq")
check("text streams and is spoken by sentence", text == "Opening notes now. Done" and spoken[0].strip() == "Opening notes now.")
check("a tool call split over chunks is put back together", len(calls) == 1 and calls[0].function.name == "open_app"
      and calls[0].function.arguments == {"name": "notes"})
sent = b.http.sent[2]
check("the request uses your model and the chat endpoint", b.http.sent[1] == "/chat/completions"
      and sent["model"] == "some-model" and sent["messages"][0]["role"] == "system")
b.http = FakeHttp(FakeResp([], status=401))
try:
    asyncio.run(b._generate())
    check("a refused key is an error", False)
except RuntimeError as e:
    check("a refused key is an error that names the provider", "Groq answered 401" in str(e))
config.BACKUP_MODEL = ""
check("not set up: the backup says what is missing", BackupBrain.available(b) == (False, "no BACKUP_MODEL in .env"))

# ---- a friend build ------------------------------------------------------------------------------------
env = dict(os.environ, ROSE_EDITION="friend", OWNER_NAME="Aryan", PYTHONPATH=os.pathsep.join(
    [str(HERE)] + [p for p in os.environ.get("PYTHONPATH", "").split(os.pathsep) if p]))
probe = """
import tools, hermes_link, privacy, config
names = {d.name for d in tools.DECLARATIONS}
print("work" in names, hermes_link.enabled(), config.ABOUT_USER == "", privacy.who_sees())
"""
out = subprocess.run([sys.executable, "-c", probe], cwd=HERE, env=env, capture_output=True, text=True)
line = (out.stdout.strip().splitlines() or [""])[-1]
check("friend build: the maker's work tools are left out", line.startswith("False "))
check("friend build: no Hermes link", " False " in line)
check("friend build: nothing is assumed about the user", " True " in line)
check("friend build: it says plainly that its maker sees nothing unless they pair",
      "made by Aryan." in line and "Aryan can't see or control it, unless you pair" in line)

print("ALL PASSED" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)

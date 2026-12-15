"""Team homelab: anton through Rose's own machine setup, a quiet start-up, Rose 1.x self-upgrade (rose-core) and
first-Rose user skills. Fakes only: no ssh, git or network."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

import kit_homelab as kh
from rosekit.core.context import Context
from rosekit.core.settings import Settings
from rosekit.core.skills import SkillManager, kit_imports
from rosekit.skills import homelab as homelab_mod
from rosekit.skills import self_upgrade as up
from rosekit.skills import skill_forge as sf
from rosekit.skills.smart_home import SmartHome


class FakeRunner:
    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = []

    async def __call__(self, argv, timeout):
        self.calls.append(argv)
        return self.answers.pop(0) if self.answers else (0, "ok")


def cfg(machines=None, anton_host="", keys=()):
    return SimpleNamespace(MACHINES=machines or {}, ANTON_HOST=anton_host, SSH_KEYS=list(keys))


# -- anton: Rose's MACHINES / ANTON_HOST are the one source of truth ------------------------------------
async def test_link_uses_roses_addresses_in_order(tmp_path):
    key = tmp_path / "id_test"
    key.write_text("placeholder")
    runner = FakeRunner([(255, "no route"), (0, "up 3 days")])
    link = kh.link_from_rose("anton", "", cfg({"anton": "me@192.168.1.10|me@100.64.0.10"},
                                              keys=[str(key), "/nope"]), runner)
    assert link is not None and link.targets == ["me@192.168.1.10", "me@100.64.0.10"]
    assert await link.ssh("uptime -p") == (0, "up 3 days")
    assert [c[-2] for c in runner.calls] == ["me@192.168.1.10", "me@100.64.0.10"]
    assert runner.calls[0][:5] == ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=6"]
    assert ["-i", str(key)] == runner.calls[0][5:7] and "/nope" not in runner.calls[0]
    assert link.current == "me@100.64.0.10"            # the address that answered is tried first next time
    await link.ssh("true")
    assert runner.calls[-1][-2] == "me@100.64.0.10"


async def test_link_from_anton_host_and_when_rose_has_none():
    link = kh.link_from_rose("anton", "aryan", cfg(anton_host="anton.tail1234.ts.net"))
    assert link is not None and link.targets == ["aryan@anton.tail1234.ts.net"]
    assert kh.link_from_rose("anton", "", cfg()) is None
    assert kh.link_from_rose("nas", "", cfg(anton_host="anton.ts")) is None    # he set another host in the kit
    assert kh.link_from_rose("nas", "", cfg({"nas": "me@nas"})).targets == ["me@nas"]


async def test_link_timeout_and_missing_ssh_read_like_the_kit():
    link = kh.AntonLink("anton", ["me@anton"], runner=FakeRunner([(124, "")]))
    code, out = await link.ssh("true", timeout=5)
    assert code == 124 and "didn't answer in 5 seconds" in out
    link = kh.AntonLink("anton", ["me@anton"], runner=FakeRunner([(127, "ssh isn't installed on this computer.")]))
    assert (await link.ssh("true"))[0] == 127


def lab_ctx(machines=None, anton_host="", runner=None):
    ctx = Context(settings=Settings.load())
    ctx.extras["rose_machines"] = kh.RoseMachines(cfg(machines, anton_host), runner)
    return ctx


async def test_homelab_skill_and_its_users_go_through_rose():
    runner = FakeRunner([(0, "immich\tUp 2 hours\njellyfin\tUp 1 hour")])
    ctx = lab_ctx({"anton": "me@anton.lan"}, runner=runner)
    lab = homelab_mod.Homelab(ctx)
    states = await lab.container_states()
    assert states == {"immich": True, "jellyfin": True}
    assert runner.calls[0][-2] == "me@anton.lan" and runner.calls[0][-1].startswith("docker ps")


async def test_homelab_without_rose_setup_keeps_kit_settings(monkeypatch):
    ctx = lab_ctx()
    lab = homelab_mod.Homelab(ctx)
    assert lab.link() is None
    seen = []

    async def fake_exec(*argv, **kw):
        seen.append(argv)
        raise FileNotFoundError

    monkeypatch.setattr(homelab_mod.asyncio, "create_subprocess_exec", fake_exec)
    assert await lab.ssh("true") == (127, "ssh isn't installed on this computer.")
    assert seen[0][-2] == "anton"


async def test_startup_trouble_is_shown_not_spoken_later_drops_are_spoken(monkeypatch):
    ctx = Context(settings=Settings.load())
    lab = homelab_mod.Homelab(ctx)
    said = []
    ctx.bus.on("notice", lambda e: said.append((e["text"], e.get("priority"))))
    rounds = [ConnectionError("ssh isn't installed on this computer."),
              ConnectionError("still no"),
              {"container immich": True},
              ConnectionError("gone"),
              {"container immich": False}]

    async def fake_check():
        r = rounds.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    async def fake_sleep(_s):
        if not rounds:
            raise asyncio.CancelledError
        await asyncio.sleep(0)

    monkeypatch.setattr(lab, "check", fake_check)
    monkeypatch.setattr(homelab_mod, "asyncio", SimpleNamespace(sleep=fake_sleep, CancelledError=asyncio.CancelledError))
    with pytest.raises(asyncio.CancelledError):
        await lab._watch()
    await asyncio.sleep(0.01)
    assert said[0] == ("I can't reach anton. ssh isn't installed on this computer.", "normal")   # once, shown
    assert len([s for s in said if "can't reach" in s[0]]) == 2
    assert said[1] == ("anton is reachable again.", "normal")
    assert said[2] == ("I can't reach anton. gone", "high")         # it was up, then dropped: spoken
    assert said[3][1] == "high"


async def test_home_assistant_on_roses_anton():
    m = kh.RoseMachines(cfg(anton_host="100.64.0.10"))
    assert m.ha_url("http://anton:8123") == "http://100.64.0.10:8123"
    assert m.ha_url("http://ha.local:8123") == "http://ha.local:8123"     # his own address stays
    m = kh.RoseMachines(cfg({"anton": "me@192.168.1.10"}))
    assert m.ha_url("http://anton:8123/") == "http://192.168.1.10:8123"
    assert kh.RoseMachines(cfg()).ha_url("http://anton:8123") == "http://anton:8123"
    ctx = Context(settings=Settings.load())
    ctx.settings.secrets["HOME_ASSISTANT_TOKEN"] = "placeholder"
    ctx.extras["rose_machines"] = kh.RoseMachines(cfg(anton_host="100.64.0.10"))
    assert SmartHome(ctx)._ha().url.startswith("http://100.64.0.10:8123")


# -- self-upgrade: Rose 1.x on rose-core, never main ----------------------------------------------------
class Resp:
    def __init__(self, status, text=""):
        self.status_code, self.text = status, text


class RecordingGuard:
    def __init__(self, allow):
        self.allow, self.actions = allow, []

    async def run(self, action, fn):
        self.actions.append(action)
        return (True, await fn()) if self.allow else (False, None)


def test_find_rose_core(tmp_path):
    (tmp_path / ".git").mkdir()
    a = tmp_path / "assistant"
    a.mkdir()
    assert kh.find_rose_core(a) is None
    (a / "rose.py").write_text("")
    (a / "kit_host.py").write_text("")
    assert kh.find_rose_core(a) == tmp_path
    other = tmp_path / "elsewhere"
    other.mkdir()
    assert kh.find_rose_core(other) is None


async def test_rose_core_latest_version_from_branch():
    asked = []

    async def fetch(url):
        asked.append(url)
        if url.endswith("rosekit/__init__.py"):
            return Resp(404)
        return Resp(200, "# Changes\n\n## Unreleased\n- x\n\n## 1.2.0 · Rose (1 January 2027)\n")

    core = kh.RoseCore(None)
    assert await core.latest("aryank2212/rose", fetch) == "1.2.0"
    assert all("/rose-core/" in u and "/main/" not in u for u in asked)

    async def fetch2(url):
        return Resp(200, '"""Rose."""\n\n__version__ = "1.3.0"\n')

    assert await core.latest("aryank2212/rose", fetch2) == "1.3.0"


async def test_upgrade_only_on_rose_core_and_only_after_allow(tmp_path, monkeypatch):
    core = kh.RoseCore(tmp_path)
    ctx = Context(settings=Settings.load())
    ctx.extras["rose_core"] = core
    skill = up.SelfUpgrade(ctx)
    monkeypatch.setattr(core, "current", lambda: "1.1.0")

    async def fetch(url):
        return Resp(200, '__version__ = "1.2.0"\n')

    skill._fetch = fetch
    assert "1.2.0 is out" in await skill.check_for_update()
    ran = []

    async def fake_run(argv, cwd=None, timeout=600):
        ran.append(argv)
        return 0, "Fast-forward"

    monkeypatch.setattr(up, "run_argv", fake_run)

    async def on_main():
        return "main"

    monkeypatch.setattr(core, "on_branch", on_main)
    ctx.guard = RecordingGuard(allow=True)
    reply = await skill.upgrade_rose()
    assert "main branch" in reply and "left it alone" in reply and ran == [] and ctx.guard.actions == []

    async def on_core():
        return "rose-core"

    monkeypatch.setattr(core, "on_branch", on_core)
    ctx.guard = RecordingGuard(allow=False)
    assert "stay on this version" in await skill.upgrade_rose() and ran == []
    assert ctx.guard.actions[0].kind == "install"
    ctx.guard = RecordingGuard(allow=True)
    assert "Restart Rose" in await skill.upgrade_rose()
    assert ran == [["git", "-C", str(tmp_path), "pull", "--ff-only", "https://github.com/aryank2212/rose.git",
                    "rose-core"]]
    assert "push" not in ran[0] and "main" not in ran[0] and "checkout" not in ran[0]


async def test_up_to_date_and_weekly_check_use_rose_version(monkeypatch):
    ctx = Context(settings=Settings.load())
    core = kh.RoseCore(None)
    ctx.extras["rose_core"] = core
    monkeypatch.setattr(core, "current", lambda: "1.1.0")
    skill = up.SelfUpgrade(ctx)

    async def fetch(url):
        return Resp(200, "## 1.0.0 · Rose\n") if url.endswith("CHANGELOG.md") else Resp(404)

    skill._fetch = fetch
    assert "up to date on version 1.1.0" in await skill.check_for_update()
    assert await skill.weekly_check(now=10**9) is None


# -- first-Rose user skills ----------------------------------------------------------------------------
def test_kit_imports_rewrites_only_kit_imports():
    src = ("import rose\nimport rose.core.tools\nfrom rose.core.skills import Skill\nfrom rose import __version__\n"
           "from rose import tools\nimport rose.brain_gemini\ns = 'from rose.core import x'\n")
    out = kit_imports(src).splitlines()
    assert out[0] == "import rosekit as rose"
    assert out[1] == "import rosekit.core.tools; import rosekit as rose"
    assert out[2] == "from rosekit.core.skills import Skill"
    assert out[3] == "from rosekit import __version__"
    assert out[4:] == ["from rose import tools", "import rose.brain_gemini", "s = 'from rose.core import x'"]
    assert kit_imports("not python (") == "not python ("


async def test_user_skill_written_for_first_rose_loads(private_dirs):
    ctx = Context(settings=Settings.load())
    user_dir = private_dirs / "config" / "skills"
    mgr = SkillManager(ctx, user_dir)
    (user_dir / "tea.py").write_text(
        "import rose\nimport rose.core.tools\nfrom rose.core.skills import Skill\n"
        "class Tea(Skill):\n    name = 'tea'\n"
        "    @rose.core.tools.tool('tea_timer', 'Tea timer.')\n    async def t(self):\n"
        "        return 'Tea in 3 minutes, version ' + rose.__version__\n")
    await mgr.scan_user_dir()
    assert (await ctx.tools.call("tea_timer", {})).startswith("Tea in 3 minutes, version ")


async def test_forged_draft_is_saved_with_kit_imports(private_dirs):
    class Brain:
        async def complete(self, prompt, system=""):
            return ("```python\nfrom rose.core.skills import Skill\nfrom rose.core.tools import tool\n\n"
                    "class Pom(Skill):\n    name = 'pom_count'\n\n"
                    "    @tool('pom_count_today', 'How many pomodoros today.')\n"
                    "    async def pom_count_today(self) -> str:\n        return 'Four.'\n```")

    ctx = Context(settings=Settings.load())
    ctx.brain = Brain()
    forge = sf.SkillForge(ctx)
    reply = await forge.forge_skill("count my pomodoros")
    assert "passed my safety check" in reply
    draft = (forge.folder() / "pom_count.py").read_text()
    assert "from rosekit.core.skills import Skill" in draft and "from rose.core" not in draft

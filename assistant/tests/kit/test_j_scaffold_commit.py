"""Team j: project scaffolder and commit writer."""

from __future__ import annotations

import ast
import json
import shutil
import subprocess
import tomllib

import pytest

from rosekit.core.context import Context
from rosekit.core.settings import Settings
from rosekit.skills import commit_writer as cw
from rosekit.skills import scaffolder as sc

from conftest import FakeBrain


class RecordingGuard:
    def __init__(self, allow: bool = True) -> None:
        self.allow = allow
        self.actions = []

    async def run(self, action, fn):
        self.actions.append(action)
        if not self.allow:
            return False, None
        return True, await fn()


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("USERPROFILE", str(h))
    for k, v in {"GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
                 "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.invalid",
                 "GIT_CONFIG_NOSYSTEM": "1"}.items():
        monkeypatch.setenv(k, v)
    return h


def make_ctx(brain=None) -> Context:
    ctx = Context(settings=Settings.load())
    ctx.brain = brain
    ctx.guard = RecordingGuard()
    return ctx


# -- scaffolder: pure ----------------------------------------------------------------------
def test_sanitize_name():
    assert sc.sanitize_name("  Weather API!! v2 ") == "weather-api-v2"
    assert sc.sanitize_name("../../etc/passwd") == "etc-passwd"
    with pytest.raises(ValueError):
        sc.sanitize_name("!!!")
    assert sc.package_name("weather-api") == "weather_api"
    assert sc.package_name("3d-tool") == "p_3d_tool"


def test_normalize_kind():
    assert sc.normalize_kind("JS") == "node"
    assert sc.normalize_kind("api") == "fastapi"
    with pytest.raises(ValueError):
        sc.normalize_kind("cobol")


@pytest.mark.parametrize("kind", sc.KINDS)
def test_templates_are_valid(kind):
    files = sc.templates("my-proj", kind)
    assert "README.md" in files and ".gitignore" in files
    for rel, text in files.items():
        assert not rel.startswith("/") and ".." not in rel
        if rel.endswith(".py"):
            ast.parse(text)
        if rel == "pyproject.toml":
            data = tomllib.loads(text)
            assert data["project"]["name"] == "my-proj"
        if rel == "package.json":
            assert json.loads(text)["name"] == "my-proj"
    if kind in sc.PY_KINDS:
        assert "src/my_proj/__init__.py" in files
        assert any(r.startswith("tests/") for r in files)
        assert ".venv/" in files[".gitignore"]
    assert sc.install_hint(kind) or kind == "web"


def test_cli_template_runs(tmp_path, monkeypatch, capsys):
    sc.write_files(tmp_path, sc.templates("hello-cli", "cli"))
    monkeypatch.syspath_prepend(str(tmp_path / "src"))
    import importlib

    mod = importlib.import_module("hello_cli.cli")
    assert mod.main(["x"]) == 0
    assert "Hello, x!" in capsys.readouterr().out


# -- scaffolder: tool ----------------------------------------------------------------------
@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
async def test_scaffold_creates_project_and_commit(home):
    ctx = make_ctx()
    ctx.settings.set("scaffold", "make_venv", False)
    skill = sc.Scaffolder(ctx)
    reply = await skill.scaffold_project("Demo Tool", "python")
    target = home / "code" / "demo-tool"
    assert "Created the python project demo-tool" in reply
    assert "pip install" in reply  # says the command, doesn't run it
    assert (target / "src" / "demo_tool" / "core.py").exists()
    log = subprocess.run(["git", "log", "--oneline"], cwd=target, capture_output=True, text=True).stdout
    assert "Start demo-tool" in log
    assert ctx.guard.actions == []  # inside home: no question
    assert ctx.extras["project"] == str(target)


async def test_scaffold_refuses_non_empty_folder(home):
    ctx = make_ctx()
    target = home / "code" / "busy"
    target.mkdir(parents=True)
    (target / "keep.txt").write_text("mine")
    reply = await sc.Scaffolder(ctx).scaffold_project("busy", "web")
    assert "isn't empty" in reply
    assert sorted(p.name for p in target.iterdir()) == ["keep.txt"]


async def test_scaffold_outside_home_asks(home, tmp_path):
    ctx = make_ctx()
    ctx.guard = RecordingGuard(allow=False)
    outside = tmp_path / "elsewhere"
    reply = await sc.Scaffolder(ctx).scaffold_project("site", "web", str(outside))
    assert ctx.guard.actions[0].kind == "write_file_outside_home"
    assert "didn't create" in reply
    assert not (outside / "site").exists()


# -- commit writer: pure -------------------------------------------------------------------
def test_cap_diff():
    small, cut = cw.cap_diff("a\nb\n")
    assert small == "a\nb\n" and not cut
    big = "\n".join("+line %d" % i for i in range(5000))
    capped, cut = cw.cap_diff(big)
    assert cut and len(capped.encode()) <= cw.DIFF_CAP + 30 and capped.endswith("[diff cut here]")


def test_clean_commit_message():
    raw = "Commit message:\n```\nfeat(voice): add wake word sensitivity setting\n\n- new key\n```"
    msg = cw.clean_commit_message(raw)
    assert msg.splitlines()[0] == "feat(voice): add wake word sensitivity setting"
    assert "- new key" in msg
    assert cw.is_conventional(msg)
    assert not cw.is_conventional("Updated stuff")
    long = cw.clean_commit_message('"fix: ' + "word " * 30 + '"')
    assert len(long.splitlines()[0]) <= 72 and not long.startswith('"')


def test_fallback_and_release_groups():
    assert cw.fallback_message(" README.md | 2 +-\n 1 file changed") == "docs: update README.md"
    assert cw.fallback_message(" a.py | 2 +\n b.py | 1 +\n") == "chore: update 2 files"
    groups = cw.group_log(["feat: add CI announcer", "fix(ui): badge colour", "chore: bump", "Merge things"])
    assert groups["Features"] == ["Add CI announcer"]
    assert groups["Fixes"] == ["Badge colour"]
    assert len(groups["Other changes"]) == 2
    md = cw.notes_markdown("Changes since v0.2.0", groups)
    assert md.startswith("## Changes since v0.2.0") and "### Fixes" in md
    assert cw.merge_notes("old notes\n", "new\n").startswith("new")


# -- commit writer: tools against a real temporary repo ------------------------------------
@pytest.fixture
def repo(home):
    r = home / "proj"
    r.mkdir()
    for args in (["init", "-q"], ["config", "user.name", "T"], ["config", "user.email", "t@example.invalid"]):
        subprocess.run(["git", *args], cwd=r, check=True)
    (r / "app.py").write_text("print('hi')\n")
    subprocess.run(["git", "add", "-A"], cwd=r, check=True)
    subprocess.run(["git", "commit", "-qm", "feat: first"], cwd=r, check=True)
    subprocess.run(["git", "tag", "v0.1.0"], cwd=r, check=True)
    return r


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
async def test_commit_flow_staged(repo):
    brain = FakeBrain(reply="```\nfix(app): greet politely\n```")
    ctx = make_ctx(brain)
    skill = cw.CommitWriter(ctx)
    (repo / "app.py").write_text("print('hello there')\n")
    subprocess.run(["git", "add", "app.py"], cwd=repo, check=True)
    reply = await skill.write_commit_message(str(repo))
    assert "fix(app): greet politely" in reply and "unstaged" not in reply
    assert "DATA" in brain.prompts[0] and "hello there" in brain.prompts[0]
    reply = await skill.commit_with_draft()
    assert ctx.guard.actions[-1].kind == "apply_code"
    assert ctx.guard.actions[-1].summary.startswith("Commit with this message: fix(app)")
    assert "Committed" in reply and "didn't push" in reply
    log = subprocess.run(["git", "log", "-1", "--pretty=%s"], cwd=repo, capture_output=True, text=True).stdout
    assert log.strip() == "fix(app): greet politely"


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
async def test_commit_unstaged_says_so_and_denied_does_nothing(repo):
    ctx = make_ctx(None)
    ctx.guard = RecordingGuard(allow=False)
    skill = cw.CommitWriter(ctx)
    (repo / "app.py").write_text("print('changed')\n")
    reply = await skill.write_commit_message(str(repo))
    assert "Nothing was staged" in reply
    reply = await skill.commit_with_draft()
    assert "didn't commit" in reply
    head = subprocess.run(["git", "log", "--oneline"], cwd=repo, capture_output=True, text=True).stdout
    assert len(head.strip().splitlines()) == 1


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
async def test_commit_refuses_when_changes_moved(repo):
    ctx = make_ctx(None)
    skill = cw.CommitWriter(ctx)
    (repo / "app.py").write_text("print('one')\n")
    await skill.write_commit_message(str(repo))
    (repo / "app.py").write_text("print('two')\n")
    assert "moved" in await skill.commit_with_draft()
    assert ctx.guard.actions == []


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
async def test_release_notes_saved_only_on_request(repo):
    ctx = make_ctx(None)
    skill = cw.CommitWriter(ctx)
    for msg in ("feat: dark mode", "fix: crash on start"):
        (repo / "app.py").write_text(f"# {msg}\n")
        subprocess.run(["git", "commit", "-qam", msg], cwd=repo, check=True)
    (repo / "CHANGELOG.md").write_text("keep me\n")
    reply = await skill.release_notes(path=str(repo))
    assert "2 commits since v0.1.0" in reply
    assert not (repo / "RELEASE_NOTES.md").exists()
    reply = await skill.save_release_notes()
    text = (repo / "RELEASE_NOTES.md").read_text()
    assert "Dark mode" in text and "Crash on start" in text
    assert (repo / "CHANGELOG.md").read_text() == "keep me\n"
    assert "CHANGELOG" in reply
    assert "doesn't look like" in await skill.release_notes(since="--output=/tmp/x", path=str(repo))

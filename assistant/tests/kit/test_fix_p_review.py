"""Fixer P regressions: shell allowlist, undo_last, run_tests, downloads, homelab tunnels."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from rosekit.core.context import Context
from rosekit.core.guard import Action, Risk, classify
from rosekit.core.settings import Settings
from rosekit.core.skills import SkillManager


def _risk(cmd: str) -> Risk:
    return classify(Action("shell", "", {"command": cmd}))


# -- 1. shell commands are SAFE only on a strict read-only allowlist ------------------
@pytest.mark.parametrize("cmd", [
    "/bin/rm -r x", "\\rm x", "/usr/bin/rm x", "python3 -c 'import os; os.remove(\"x\")'", "find . -delete",
    "mv a b", "cp a b", "echo $(rm x)", "echo `rm x`", "ls > f", "cat < f", "ls | sh", "ls || rm x",
    "ls\nrm x", "ls & rm x", "ls; rm x", "./ls", "/tmp/ls", "X=1 ls", "ip link set eth0 down",
    "git branch -D main", "git log --output=x", "hostname evil", "date -s 2020-01-01", "nvidia-smi -pl 100",
    "cat ~/.ssh/id_rsa", "systemctl restart nginx", "docker rm web", "touch x", "perl -e 1", "",
])
def test_shell_not_on_allowlist_asks(cmd):
    assert _risk(cmd) is Risk.ASK, cmd


@pytest.mark.parametrize("cmd", [
    "ls -la", "/bin/ls", "\\ls", "pwd", "df -h", "free -m", "uptime", "cat /etc/hostname", "ls && pwd",
    "uname -a; whoami", "systemctl status nginx", "systemctl is-active sshd", "git status", "git log -3",
    "docker ps", "docker inspect web", "docker stats --no-stream", "top -bn1", "ip a", "nvidia-smi",
    "echo hello",
])
def test_read_only_shell_is_safe(cmd):
    assert _risk(cmd) is Risk.SAFE, cmd


def test_never_and_code_rules_still_first():
    assert _risk("rm -rf ~") is Risk.NEVER
    assert classify(Action("shell", "", {"command": "ls", "code": "print(1)"})) is Risk.ASK


# -- 2 & 3. undo_last is registered; one run_tests that stores its output ------------------
@pytest.fixture
async def loaded(private_dirs):
    ctx = Context(settings=Settings.load())
    mgr = SkillManager(ctx, private_dirs / "config" / "skills")
    await mgr.load_builtin()
    yield ctx
    for name in list(mgr.skills):
        await mgr.remove(name)


async def test_undo_last_registered_and_works(loaded):
    ctx = loaded
    assert "undo_last" in ctx.tools.names
    done = []

    async def revert() -> None:
        done.append(1)

    ctx.undo.push("the test change", revert)
    reply = await ctx.tools.call("undo_last", {})
    assert done == [1] and "Undone" in reply


async def test_run_tests_stores_output_for_code_help(loaded, tmp_path: Path, monkeypatch):
    from rosekit.skills import project

    class FakeProc:
        returncode = 1

        async def communicate(self):  # noqa: ANN202
            return b"FAILED tests/test_one.py::test_fails - assert 1 == 2", b""

    async def fake_exec(*argv, **kw):  # noqa: ANN002, ANN003, ANN202
        return FakeProc()

    monkeypatch.setattr(project.asyncio, "create_subprocess_exec", fake_exec)
    ctx = loaded

    async def allow(action):  # noqa: ANN001, ANN202 - run_tests now always asks (it runs project code)
        return True

    ctx.guard.add_approver(allow)
    assert ctx.tools.get("run_tests").owner_skill == "project"
    assert "run_test_command" in ctx.tools.names
    proj = tmp_path / "proj"
    (proj / "tests").mkdir(parents=True)
    (proj / "pyproject.toml").write_text("[project]\nname='p'\n")
    reply = await ctx.tools.call("run_tests", {"folder": str(proj)})
    assert "failed" in reply
    assert "assert 1 == 2" in ctx.extras["last_test_output"]


# -- 4. downloads: no two files planned to one destination; never a permanent delete ------
def test_plan_moves_tracks_planned_names(tmp_path: Path):
    from rosekit.skills.downloads import plan_moves

    (tmp_path / "Documents").mkdir()
    (tmp_path / "Documents" / "a.pdf").write_text("old")
    (tmp_path / "a.pdf").write_text("new")
    (tmp_path / "a (1).pdf").write_text("other")
    dests = [d for _, d in plan_moves(tmp_path)]
    assert len(dests) == len(set(dests)) == 2
    assert not any(d.exists() for d in dests)


def test_to_trash_never_unlinks(tmp_path: Path, monkeypatch):
    import builtins

    from rosekit.skills import downloads

    real_import = builtins.__import__

    def no_send2trash(name, *a, **k):  # noqa: ANN001, ANN002, ANN003, ANN202
        if name == "send2trash":
            raise ImportError
        return real_import(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", no_send2trash)
    monkeypatch.setattr(downloads.shutil, "which", lambda _n: None)
    f = tmp_path / "old.deb"
    f.write_text("x")
    assert downloads.to_trash(f) is False
    assert f.exists()


async def test_clear_old_installers_reports_kept(tmp_path: Path, monkeypatch):
    from rosekit.skills import downloads

    f = tmp_path / "old.deb"
    f.write_text("x")
    monkeypatch.setattr(downloads, "to_trash", lambda p: False)
    skill = downloads.Downloads.__new__(downloads.Downloads)
    monkeypatch.setattr(skill, "old_installers", lambda: [f], raising=False)
    reply = await skill.clear_old_installers()
    assert f.exists() and "left 1" in reply and "old.deb" in reply


# -- 5. homelab: a Docker tunnel after an inactive systemd check reads as up -------------
async def test_docker_tunnel_reads_up(monkeypatch):
    from rosekit.skills.homelab import Homelab

    lab = Homelab.__new__(Homelab)
    cfg = {"tunnels": ["cf=cloudflared", "ssh=autossh", "gone=nothere"], "host": "anton", "ssh_user": ""}
    monkeypatch.setattr(lab, "_cfg", lambda k: cfg[k], raising=False)
    outputs = {"cloudflared": (0, "inactive\ntrue"), "autossh": (0, "active"), "nothere": (1, "inactive")}

    async def fake_ssh(command: str, timeout: float = 20):  # noqa: ANN202
        return next(v for k, v in outputs.items() if k in command)

    monkeypatch.setattr(lab, "ssh", fake_ssh, raising=False)
    assert await lab.tunnel_states() == {"cf": True, "ssh": True, "gone": False}

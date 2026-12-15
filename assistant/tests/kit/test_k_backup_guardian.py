"""Backup guardian (team k): check parsing, output parsers, age evaluation, scheduling."""

from __future__ import annotations

import datetime as dt
import json
import os
import time
from types import SimpleNamespace

from rosekit.core.context import Context
from rosekit.core.settings import Settings
from rosekit.skills.backup_guardian import (
    BackupCheck, BackupGuardian, describe, evaluate, human_age, local_mtime, notice_text, parse_check,
    parse_epoch, parse_restic, parse_timestamp, remote_command, seconds_until,
)


def test_parse_check():
    c, err = parse_check("Photos|file|/srv/backup/last.ok|26")
    assert c == BackupCheck("Photos", "file", "/srv/backup/last.ok", 26.0) and not err
    c, _ = parse_check("DB|command|cat /var/log/db.log | tail -1|12")
    assert c.target == "cat /var/log/db.log | tail -1" and c.max_age_hours == 12
    c, _ = parse_check("Repo|restic||30")
    assert c.kind == "restic" and c.target == ""
    assert parse_check("x|ftp|/a|1")[0] is None
    assert parse_check("x|file|/a|soon")[0] is None
    assert parse_check("x|file|/a|-1")[0] is None
    assert parse_check("onlyname")[0] is None
    assert parse_check("Docs|local|~/Docs")[0].max_age_hours == 26


def test_remote_commands_are_quoted():
    assert remote_command(BackupCheck("a", "file", "/x y/$(reboot)", 1)) == "stat -c %Y '/x y/$(reboot)'"
    assert remote_command(BackupCheck("a", "dir", "/srv/b", 1)).startswith("find /srv/b -type f -printf")
    assert remote_command(BackupCheck("a", "restic", "", 1)) == "restic snapshots --latest 1 --json --no-lock"
    assert "-r /mnt/repo" in remote_command(BackupCheck("a", "restic", "/mnt/repo", 1))


def test_output_parsers():
    assert parse_epoch("1765600000\n") == 1765600000
    assert parse_epoch("1765600000.1234567890") == 1765600000.1234567890
    assert parse_epoch("stat: cannot stat") is None
    assert parse_timestamp("Last backup:\n2026-12-13T03:00:00Z") == dt.datetime(
        2026, 12, 13, 3, tzinfo=dt.timezone.utc).timestamp()
    assert parse_timestamp("1765600000123") == 1765600000.123
    assert parse_timestamp("finished at 2026-12-13 03:00:00+05:30 ok") == dt.datetime(
        2026, 12, 12, 21, 30, tzinfo=dt.timezone.utc).timestamp()
    assert parse_timestamp("nothing here") is None
    snaps = json.dumps([{"time": "2026-12-13T03:00:01.123456789+05:30", "id": "a"},
                        {"time": "2026-12-10T03:00:00Z", "id": "b"}])
    assert parse_restic(snaps) == dt.datetime(2026, 12, 12, 21, 30, 1, 123456, tzinfo=dt.timezone.utc).timestamp()
    assert parse_restic("null") is None and parse_restic("Fatal: wrong password") is None


def test_evaluate_and_words():
    c = BackupCheck("Photos", "file", "/x", 26)
    now = 1_000_000.0
    ok = evaluate(c, now - 5 * 3600, now)
    late = evaluate(c, now - 72 * 3600, now)
    bad = evaluate(c, None, now, "the file is missing")
    assert ok.state == "ok" and late.state == "late" and bad.state == "error"
    assert evaluate(c, now + 7200, now).state == "error"
    assert describe(ok) == "Photos: last ran 5 hours ago, fine."
    assert describe(late) == "Photos: late, last ran 3 days ago, limit 26 hours."
    assert describe(bad) == "Photos: couldn't check, the file is missing."
    assert notice_text([ok]) == "" and "A backup needs a look" in notice_text([ok, late])
    assert human_age(0.01) == "just now" and human_age(0.5) == "30 minutes ago" and human_age(1) == "1 hour ago"


def test_seconds_until():
    now = dt.datetime(2026, 12, 13, 8, 30)
    assert seconds_until("09:00", now) == 1800
    assert seconds_until("08:00", now) == 23.5 * 3600
    assert seconds_until("bad", now) == 1800  # falls back to 09:00


def test_local_mtime(tmp_path):
    assert local_mtime(str(tmp_path / "missing")) is None
    (tmp_path / "a").write_text("x")
    sub = tmp_path / "s"
    sub.mkdir()
    (sub / "b").write_text("y")
    os.utime(sub / "b", (2_000_000_000, 2_000_000_000))
    assert local_mtime(str(tmp_path)) == 2_000_000_000


class FakeHomelab:
    def __init__(self, now: float) -> None:
        self.now = now
        self.cmds: list[str] = []

    async def ssh(self, cmd: str, timeout: float = 20):
        self.cmds.append(cmd)
        if cmd.startswith("stat"):
            return 0, str(int(self.now - 3600))
        if cmd.startswith("restic"):
            return 1, "Fatal: unable to open config file"
        if cmd == "immich-last":
            return 0, str(int(self.now - 100 * 3600))
        return 127, "bash: nope: command not found"


async def test_backup_check_tool_and_immich(tmp_path):
    s = Settings.load()
    s.values["backup"]["checks"] = ["Photos|file|/srv/p.ok|26", "Repo|restic||26", "Broken|ftp|x|1",
                                    f"Docs|local|{tmp_path}|26"]
    s.values["homelab"]["immich_backup_cmd"] = "immich-last"
    s.values["backup"]["include_immich"] = True  # off by default, since that command may run a backup
    ctx = Context(settings=s)
    hl = FakeHomelab(time.time())
    ctx.extras["skill_manager"] = SimpleNamespace(skills={"homelab": hl})
    (tmp_path / "f").write_text("x")
    g = BackupGuardian(ctx)
    reply = await g.backup_check()
    assert "Photos: last ran 1 hour ago, fine." in reply
    assert "Repo: couldn't check, no backup time in its output." in reply
    assert "Immich photos: late, last ran 4 days ago, limit 26 hours." in reply
    assert "Docs: last ran just now, fine." in reply
    assert "unknown kind ftp" in reply
    assert "immich-last" in hl.cmds and not any("backup" in c and "run" in c for c in hl.cmds)


async def test_nothing_configured_and_no_homelab():
    ctx = Context(settings=Settings.load())
    assert "No backups are set up" in await BackupGuardian(ctx).backup_check()
    ctx.settings.values["backup"]["checks"] = ["P|file|/x|2"]
    assert "homelab skill isn't loaded" in await BackupGuardian(ctx).backup_check()


async def test_daily_notice_only_when_something_is_wrong():
    s = Settings.load()
    s.values["backup"]["checks"] = ["Photos|file|/srv/p.ok|26"]
    ctx = Context(settings=s)
    hl = FakeHomelab(time.time())
    ctx.extras["skill_manager"] = SimpleNamespace(skills={"homelab": hl})
    heard = []

    async def on_notice(event):
        heard.append(event.data)

    ctx.bus.on("notice", on_notice)
    g = BackupGuardian(ctx)
    assert await g.daily_once() == "" and not heard
    s.values["backup"]["checks"] = ["Photos|file|/srv/p.ok|0.5"]
    text = await g.daily_once()
    assert "late" in text and heard and heard[0]["priority"] == "high"
    await g.start()
    assert g.task is not None
    await g.stop()

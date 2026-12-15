"""Docker deck (team k): parsers, resolver and guarded restarts, with ssh faked."""

from __future__ import annotations

import json
from types import SimpleNamespace

from rosekit.core.context import Context
from rosekit.core.settings import Settings
from rosekit.skills._anton import resolve_name, split_names
from rosekit.skills.docker_deck import (
    DockerDeck, build_rows, format_table, parse_percent, parse_status, select_targets, summarize,
)

PS = "\n".join(json.dumps(x) for x in [
    {"Names": "immich_server", "State": "running", "Status": "Up 3 hours (unhealthy)", "Image": "immich"},
    {"Names": "immich_ml", "State": "running", "Status": "Up 3 hours (healthy)", "Image": "ml"},
    {"Names": "jellyfin", "State": "running", "Status": "Up About an hour", "Image": "jf"},
    {"Names": "backup-job", "State": "exited", "Status": "Exited (137) 2 days ago", "Image": "bk"},
])
STATS = "\n".join(json.dumps(x) for x in [
    {"Name": "immich_server", "CPUPerc": "1.50%", "MemUsage": "512MiB / 7.6GiB", "MemPerc": "6.5%"},
    {"Name": "immich_ml", "CPUPerc": "45.20%", "MemUsage": "1.2GiB / 7.6GiB", "MemPerc": "15.0%"},
    {"Name": "jellyfin", "CPUPerc": "0.10%", "MemUsage": "200MiB / 7.6GiB", "MemPerc": "2.5%"},
])


def test_parse_status_and_percent():
    assert parse_status("Up 3 hours (healthy)") == ("running", "healthy", "3 hours", None)
    assert parse_status("Up 5 minutes (health: starting)")[1] == "starting"
    assert parse_status("Exited (137) 2 days ago") == ("exited", "", "", 137)
    assert parse_status("Up 2 days (Paused)")[0] == "paused"
    assert parse_percent("45.20%") == 45.2 and parse_percent("--") is None


def test_build_rows_joins_stats_and_puts_problems_first():
    rows = build_rows(PS + "\nnot json\n", STATS)
    assert [r.name for r in rows[:2]] == ["backup-job", "immich_server"]
    ml = next(r for r in rows if r.name == "immich_ml")
    assert ml.cpu == 45.2 and ml.mem == "1.2GiB" and ml.health == "healthy"
    bk = next(r for r in rows if r.name == "backup-job")
    assert bk.cpu is None and bk.exit_code == 137
    table = format_table(rows)
    assert table.splitlines()[0].startswith("NAME") and "exited (137)" in table
    spoken = summarize(rows, "anton")
    assert "4 containers" in spoken and "unhealthy (immich_server)" in spoken and "immich_ml at 45" in spoken


def test_resolver_is_exact_or_nothing():
    known = ["immich_server", "immich_ml", "jellyfin", "pihole"]
    assert resolve_name("jellyfin", known) == ("jellyfin", [])
    assert resolve_name("immich server", known) == ("immich_server", [])
    assert resolve_name("Pi Hole", known) == ("pihole", [])
    assert resolve_name("jelyfin", known)[0] == "jellyfin"
    name, cands = resolve_name("immich", known)
    assert name is None and set(cands) == {"immich_server", "immich_ml"}
    for bad in ("jellyfin; rm -rf /", "$(reboot)", "jelly`id`", "a|b", "x && y", ""):
        assert resolve_name(bad, known)[0] is None
    assert split_names("immich ml, jellyfin and pihole") == ["immich ml", "jellyfin", "pihole"]


def test_select_targets_keywords_and_problems():
    rows = build_rows(PS, STATS)
    assert select_targets("unhealthy", rows) == (["immich_server"], [])
    assert select_targets("exited", rows) == (["backup-job"], [])
    assert select_targets("jellyfin and immich ml", rows) == (["jellyfin", "immich_ml"], [])
    names, problems = select_targets("jellyfin, nosuch", rows)
    assert problems and "nosuch" in problems[0]


class FakeHomelab:
    def __init__(self) -> None:
        self.cmds: list[str] = []

    async def ssh(self, cmd: str, timeout: float = 20):
        self.cmds.append(cmd)
        if cmd.startswith("docker ps -a"):
            return 0, PS + ("\n@@ROSE_STATS@@\n" + STATS if "stats" in cmd else "")
        if cmd.startswith("docker logs"):
            return 0, "\x1b[32mstarted\x1b[0m\nERROR: db timeout\nok"
        return 0, ""


def make(allow: bool):
    ctx = Context(settings=Settings.load())
    hl = FakeHomelab()
    ctx.extras["skill_manager"] = SimpleNamespace(skills={"homelab": hl})
    asked = []

    async def approver(action):
        asked.append(action)
        return allow

    ctx.guard.add_approver(approver)
    shown = []
    ctx.set_screen(lambda kind, text: shown.append((kind, text)))
    return ctx, hl, asked, shown


async def test_restart_many_asks_once_then_restarts_each():
    ctx, hl, asked, _ = make(True)
    deck = DockerDeck(ctx)
    reply = await deck.docker_restart_many("jellyfin, immich ml")
    assert len(asked) == 1 and asked[0].kind == "restart_service"
    assert asked[0].summary == "Restart jellyfin, immich_ml on anton"
    assert "docker restart jellyfin" in hl.cmds and "docker restart immich_ml" in hl.cmds
    assert "Restarted jellyfin, immich_ml" in reply
    from rosekit.core.jobs import get_jobs

    snap = get_jobs(ctx).snapshot()
    assert snap and snap[0]["status"] == "done" and "Restarting 2 containers" in snap[0]["title"]


async def test_denied_or_unknown_restarts_nothing():
    ctx, hl, asked, _ = make(False)
    deck = DockerDeck(ctx)
    assert "left them alone" in await deck.docker_restart_many("unhealthy")
    assert not any(c.startswith("docker restart") for c in hl.cmds)
    reply = await deck.docker_stop("jellyfin; reboot")
    assert "didn't do anything" in reply and len(asked) == 1


async def test_start_exited_and_deck_and_logs():
    ctx, hl, asked, shown = make(True)
    deck = DockerDeck(ctx)
    assert "Started backup-job" in await deck.docker_start("exited")
    assert asked[-1].summary == "Start backup-job on anton"
    spoken = await deck.docker_deck()
    assert "4 containers" in spoken and any(k == "docker_deck" for k, _ in shown)
    from rosekit.core.pages import get_pages

    state = get_pages(ctx).state("deck")
    assert state["host"] == "anton" and len(state["rows"]) == 4
    reply = await deck.docker_logs_tail("jellyfin", lines=5000)
    assert "docker logs --tail 200 jellyfin 2>&1" in hl.cmds
    panel = [t for k, t in shown if k == "docker_logs"][-1]
    assert "\x1b" not in panel and "1 of them mention errors" in reply


async def test_no_homelab_is_a_clear_message():
    ctx = Context(settings=Settings.load())
    deck = DockerDeck(ctx)
    assert "homelab skill isn't loaded" in await deck.docker_deck()

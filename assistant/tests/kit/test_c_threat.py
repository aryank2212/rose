"""Threat board: parsers, traffic flag, and the read-only check with a fake homelab."""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace

from rosekit.core.context import Context
from rosekit.core.settings import Settings
from rosekit.skills import threat_board as tb

AUTH = """\
Invalid user admin from 203.0.113.5 port 51122
Failed password for invalid user admin from 203.0.113.5 port 51122 ssh2
Failed password for root from 203.0.113.5 port 51130 ssh2
Failed password for root from 198.51.100.7 port 40000 ssh2
Invalid user oracle from 198.51.100.9 port 22
Accepted publickey for me from 192.168.1.20 port 5555 ssh2
message repeated 3 times: [ Failed password for root from 198.51.100.7 port 40001 ssh2]
"""


def test_failed_logins_pairs_invalid_user_lines_once():
    counts = tb.parse_failed_logins(AUTH)
    assert counts == {"203.0.113.5": 2, "198.51.100.7": 4, "198.51.100.9": 1}


def test_failed_logins_skips_old_syslog_lines_and_reads_iso():
    now = datetime(2026, 12, 13, 10, 30, 0)
    text = ("Dec 13 09:00:00 anton sshd[1]: Failed password for root from 1.1.1.1 port 1 ssh2\n"
            "Dec 13 10:25:00 anton sshd[1]: Failed password for root from 2.2.2.2 port 1 ssh2\n"
            "2026-12-13T10:29:59.123+05:30 anton sshd[2]: Invalid user x from 3.3.3.3 port 2\n")
    since = datetime(2026, 12, 13, 10, 20, 0)
    assert tb.parse_failed_logins(text, since=since, now=now) == {"2.2.2.2": 1, "3.3.3.3": 1}


def test_line_time_rolls_back_a_year_in_january():
    ts = tb.line_time("Dec 31 23:59:00 host sshd: x", datetime(2027, 1, 1, 0, 5))
    assert ts.year == 2026


SS = """\
LISTEN 0      4096         0.0.0.0:22        0.0.0.0:*
LISTEN 0      511        127.0.0.1:6379      0.0.0.0:*
LISTEN 0      4096            [::]:22           [::]:*
LISTEN 0      128    127.0.0.53%lo:53        0.0.0.0:*
LISTEN 0      4096               *:8080            *:*
"""


def test_parse_listening():
    ports = tb.parse_listening(SS)
    assert ports == ["*:22", "127.0.0.53:53", "127.0.0.1:6379", "*:8080"]
    assert tb.describe_port("127.0.0.1:6379") == "port 6379 on this machine only"
    assert tb.describe_port("*:8080") == "port 8080 on all addresses"
    assert tb.new_ports(["*:22"], ports) == ["127.0.0.53:53", "127.0.0.1:6379", "*:8080"]


NET = """\
Inter-|   Receive                                                |  Transmit
 face |bytes    packets errs drop fifo frame compressed multicast|bytes    packets errs drop fifo colls carrier compressed
    lo: 5000      10    0    0    0     0          0         0     5000      10    0    0    0     0       0          0
  eth0: 1000000   900    0    0    0     0          0         0   200000     500    0    0    0     0       0          0
docker0: 99999    1    0    0    0     0          0         0   99999       1    0    0    0     0       0          0
"""


def test_net_dev_and_totals_skip_loopback_and_docker():
    c = tb.parse_net_dev(NET)
    assert c["eth0"] == (1000000, 200000)
    assert tb.total_bytes(c) == 1200000


def test_traffic_flag():
    assert not tb.traffic_odd([100_000.0] * 2, 9_000_000)  # too few samples
    assert tb.traffic_odd([100_000.0] * 4, 600_000)
    assert not tb.traffic_odd([100_000.0] * 4, 400_000)
    assert not tb.traffic_odd([1_000.0] * 4, 100_000)  # tiny numbers aren't odd
    assert "megabytes" in tb.human_rate(2_500_000)


def test_split_sections():
    parts = tb.split_sections("@@NOW\n2026-12-13T10:00:00\n@@AUTH\nsource=journal\nx\n@@PORTS\ny\n")
    assert parts["auth"] == "source=journal\nx" and parts["ports"] == "y"
    assert tb.log_source(parts["auth"]) == "journal"
    assert tb.remote_now(parts["now"]) == datetime(2026, 12, 13, 10, 0, 0)


class FakeHomelab:
    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.commands = []

    async def ssh(self, command, timeout=20):
        self.commands.append(command)
        return 0, self.outputs.pop(0)


def _out(auth, ss, net=NET):
    return f"@@NOW\n2026-12-13T10:30:00\n@@AUTH\nsource=journal\n{auth}\n@@PORTS\n{ss}\n@@NET\n{net}"


def _ctx(homelab):
    ctx = Context(settings=Settings.load())
    ctx.extras["skill_manager"] = SimpleNamespace(skills={"homelab": homelab})
    notices = []

    async def grab(e):
        notices.append((e["text"], e["priority"]))

    ctx.bus.on("notice", grab)
    return ctx, notices


async def test_board_saves_baseline_then_flags_new_port():
    many = "\n".join(f"Failed password for root from 203.0.113.{i % 3} port 1 ssh2" for i in range(25))
    hl = FakeHomelab([_out("", "LISTEN 0 1 0.0.0.0:22 0.0.0.0:*"),
                      _out(many, "LISTEN 0 1 0.0.0.0:22 0.0.0.0:*\nLISTEN 0 1 0.0.0.0:4444 0.0.0.0:*")])
    ctx, notices = _ctx(hl)
    skill = tb.ThreatBoard(ctx)
    first = await skill.threat_board()
    assert "normal set" in first and "no failed" in first.lower()
    report = await skill.check()
    assert report["new_ports"] == ["*:4444"]
    await skill._raise_notices(report)
    texts = [t for t, _ in notices]
    assert any("25 failed SSH logins" in t for t in texts)
    assert any("port 4444" in t for t in texts)
    assert all(p == "high" for _, p in notices)
    # Only read-only commands went over ssh.
    for cmd in hl.commands:
        for bad in ("kill", "iptables", "ufw", "fail2ban-client", "rm ", "systemctl stop"):
            assert bad not in cmd


async def test_new_port_announced_once_and_reset_accepts_it():
    two = "LISTEN 0 1 0.0.0.0:22 0.0.0.0:*\nLISTEN 0 1 0.0.0.0:4444 0.0.0.0:*"
    hl = FakeHomelab([_out("", "LISTEN 0 1 0.0.0.0:22 0.0.0.0:*"), _out("", two), _out("", two), _out("", two)])
    ctx, notices = _ctx(hl)
    skill = tb.ThreatBoard(ctx)
    await skill.check()
    await skill._raise_notices(await skill.check())
    await skill._raise_notices(await skill.check())
    assert sum("4444" in t for t, _ in notices) == 1
    said = await skill.threat_baseline_reset()
    assert "2 ports" in said
    assert skill.store.load()["ports"] == ["*:22", "*:4444"]


async def test_board_without_homelab_or_logs():
    ctx = Context(settings=Settings.load())
    assert "homelab skill" in await tb.ThreatBoard(ctx).threat_board()
    hl = FakeHomelab(["@@NOW\nx\n@@AUTH\nsource=none\n@@PORTS\n\n@@NET\n"])
    ctx2, _ = _ctx(hl)
    said = await tb.ThreatBoard(ctx2).threat_board()
    assert "can't read its SSH logs" in said


async def test_unreachable_host_is_reported_not_raised():
    class Down:
        async def ssh(self, command, timeout=20):
            return 255, "ssh: connect to host anton port 22: No route to host"

    ctx, _ = _ctx(Down())
    assert "No route" in await tb.ThreatBoard(ctx).threat_board()

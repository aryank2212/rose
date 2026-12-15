"""Team b: full diagnostic (pure grading, parsing and a mocked sweep)."""

from __future__ import annotations

import asyncio

from rosekit.core.context import Context
from rosekit.core.jobs import get_jobs
from rosekit.core.settings import Settings
from rosekit.skills import diagnostic as d
from rosekit.skills.diagnostic import Diagnostic, Finding

ANTON_OUT = """@@up
 10:01:02 up 12 days,  3:04,  1 user,  load average: 0.52, 0.40, 0.31
@@cpus
4
@@df
/dev/sda1  100000 91000 9000 91% /
@@failed
2
@@docker
jellyfin Exited (1) 2 hours ago
backup Restarting (1) 5 seconds ago
"""


def test_parse_anton():
    info = d.parse_anton(ANTON_OUT)
    assert info["load1"] == 0.52 and info["cpus"] == 4
    assert info["disk_pct"] == 91
    assert info["failed_units"] == 2
    assert info["stopped"] == ["jellyfin", "backup"]
    assert info["up_for"] == "12 days, 3:04" or info["up_for"].startswith("12 days")
    found = {f.name: f for f in d.grade_anton(info)}
    assert found["disk"].level == "warn"
    assert found["services"].level == "warn" and "2 failed" in found["services"].detail
    assert "jellyfin" in found["containers"].detail
    assert found["load"].level == "ok"


def test_parse_anton_clean():
    out = "@@up\n up 3 days, load average: 0.10, 0.1, 0.1\n@@df\nx 1 1 1 40% /\n@@failed\n0\n@@docker\n"
    found = {f.name: f.level for f in d.grade_anton(d.parse_anton(out))}
    assert found == {"reachable": "ok", "disk": "ok", "load": "ok", "services": "ok", "containers": "ok"}


def test_proc_route_gateway():
    text = ("Iface\tDestination\tGateway\tFlags\n"
            "wlan0\t0000A8C0\t00000000\t0001\n"
            "wlan0\t00000000\t0101A8C0\t0003\n")
    assert d.parse_proc_route(text) == "192.168.1.1"
    assert d.parse_proc_route("Iface\tDestination\tGateway\n") is None


def test_grades():
    assert d.grade_battery(None, None).level == "ok"
    assert d.grade_battery(8, False).level == "bad"
    assert d.grade_battery(20, False).level == "warn"
    assert d.grade_battery(20, True).level == "ok"
    assert d.grade_temperature(None).level == "unknown"
    assert d.grade_temperature(92).level == "bad"
    assert d.grade_load(9, 4).level == "bad"
    assert d.grade_latency(None).level == "bad"
    assert d.grade_latency(400).level == "warn"
    assert d.grade_dns({"a": False, "b": False}).level == "bad"
    assert d.grade_dns({"a": True, "b": False}).level == "warn"
    assert d.grade_percent("disk", "laptop", 96, 85, 95, "disk").level == "bad"


def test_spoken_report_order_and_all_green():
    ok = [Finding("laptop", "disk", "ok", "disk 20% used"), Finding("anton", "x", "unknown", "?")]
    assert d.spoken_report(ok).startswith("All green")
    mixed = ok + [Finding("anton", "containers", "warn", "1 container(s) not running: jellyfin"),
                  Finding("network", "internet", "bad", "can't reach 1.1.1.1"),
                  Finding("laptop", "memory", "warn", "memory 90% used"),
                  Finding("laptop", "cpu", "warn", "CPU 90% used")]
    text = d.spoken_report(mixed)
    assert text.startswith("4 problems. network: can't reach 1.1.1.1;")
    assert "1 more on the panel" in text
    panel = d.panel_text(mixed)
    assert panel.index("LAPTOP") < panel.index("ANTON") < panel.index("NETWORK")
    assert "BAD  internet" in panel


async def test_full_diagnostic_mocked(monkeypatch):
    ctx = Context(settings=Settings.load())
    shown = []
    ctx.set_screen(lambda kind, text: shown.append((kind, text)))
    diag = Diagnostic(ctx)

    async def laptop():
        return [Finding("laptop", "disk", "ok", "disk 10% used")]

    async def network():
        return [Finding("network", "internet", "ok", "latency 20 ms")]

    class FakeHomelab:
        async def ssh(self, cmd, timeout=20):
            assert "systemctl --failed --no-legend" in cmd and "docker ps -a" in cmd
            return 0, ANTON_OUT

    class SM:
        skills = {"homelab": FakeHomelab()}

    ctx.extras["skill_manager"] = SM()
    ctx.settings.set("homelab", "host", "anton.lan")
    monkeypatch.setattr(diag, "check_laptop", laptop)
    monkeypatch.setattr(diag, "check_network", network)
    report = await diag.full_diagnostic()
    assert report.startswith("3 problems.")
    assert shown and shown[-1][0] == "diagnostic" and "jellyfin" in shown[-1][1]
    job = get_jobs(ctx).recent(1)[0]
    assert job.title == "Full diagnostic" and job.status == "done"


async def test_anton_unknown_without_homelab_and_timeouts(monkeypatch):
    ctx = Context(settings=Settings.load())
    diag = Diagnostic(ctx)
    found = await diag.check_anton()
    assert found[0].level == "unknown"

    async def slow():
        await asyncio.sleep(5)
        return []

    out = await diag._guarded("network", slow(), 0.05)
    assert out[0].level == "warn" and "longer" in out[0].detail

    async def broken():
        raise RuntimeError("boom")

    out = await diag._guarded("laptop", broken(), 1)
    assert out[0].level == "unknown"


async def test_anton_unreachable():
    ctx = Context(settings=Settings.load())
    ctx.settings.set("homelab", "host", "anton.lan")

    class FakeHomelab:
        async def ssh(self, cmd, timeout=20):
            return 255, "ssh: connect to host anton.lan port 22: No route to host"

    class SM:
        skills = {"homelab": FakeHomelab()}

    ctx.extras["skill_manager"] = SM()
    found = await Diagnostic(ctx).check_anton()
    assert found[0].level == "bad" and "No route" in found[0].detail


async def test_laptop_without_psutil(monkeypatch):
    import builtins

    real = builtins.__import__

    def fake_import(name, *a, **k):
        if name == "psutil":
            raise ImportError
        return real(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    found = await Diagnostic(Context(settings=Settings.load())).check_laptop()
    names = {f.name for f in found}
    assert "disk" in names and any("psutil" in f.detail for f in found)


async def test_network_mocked(monkeypatch):
    diag = Diagnostic(Context(settings=Settings.load()))

    async def resolve(host):
        return host != "pypi.org"

    async def tcp(host, port, timeout=3):
        return 33.0

    async def gw_ok(gw):
        return True

    monkeypatch.setattr(diag, "_resolve", resolve)
    monkeypatch.setattr(diag, "_tcp_ms", tcp)
    monkeypatch.setattr(diag, "_gateway", lambda: "192.168.1.1")
    monkeypatch.setattr(diag, "_gateway_ok", gw_ok)
    found = {f.name: f for f in await diag.check_network()}
    assert found["dns"].level == "warn" and "pypi.org" in found["dns"].detail
    assert found["internet"].level == "ok"
    assert found["gateway"].level == "ok"

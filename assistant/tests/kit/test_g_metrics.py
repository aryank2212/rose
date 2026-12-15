"""Team g: metrics CSV, voice charts, power bill and battery forecast."""

from __future__ import annotations

import sqlite3
import time
from datetime import datetime, timedelta

import pytest

from rosekit.core.context import Context
from rosekit.core.settings import Settings
from rosekit.skills import _metrics as m
from rosekit.skills._chart_svg import chart_page, svg_line_chart
from conftest import FakeDesktop


# -- CSV store ----------------------------------------------------------------------------
def test_row_round_trip_and_rotation(tmp_path):
    path = tmp_path / "metrics.csv"
    now = time.time()
    m.append_sample({"ts": now - 40 * 86400, "cpu": 10, "battery": 50, "plugged": False}, path)
    m.append_sample({"ts": now, "cpu": 12.345, "ram": 40, "gpu_temp": None, "battery": 80, "plugged": True,
                     "laptop_w": 9.95, "anton_w": 31}, path)
    rows = m.load_rows(path=path)
    assert len(rows) == 2
    assert rows[1]["cpu"] == 12.3 and rows[1]["gpu_temp"] is None and rows[1]["plugged"] == 1
    assert m.rotate(30, path, now) == 1
    rows = m.load_rows(path=path)
    assert len(rows) == 1 and rows[0]["anton_w"] == 31
    assert path.read_text().startswith("ts,cpu")


def test_format_row_is_compact():
    assert m.format_row({"ts": 100.7, "cpu": 5.0, "plugged": False}) == "100,5,,,,0,,,"


# -- parsers --------------------------------------------------------------------------------
def test_proc_stat_and_meminfo():
    a = m.parse_proc_stat("cpu  100 0 100 800 0 0 0 0 0 0\ncpu0 1 2 3 4")
    b = m.parse_proc_stat("cpu  150 0 150 850 0 0 0 0 0 0\n")
    assert m.cpu_percent_between(a, b) == pytest.approx(66.7, abs=0.1)
    assert m.parse_meminfo("MemTotal: 1000 kB\nMemFree: 100 kB\nMemAvailable: 250 kB\n") == 75.0
    assert m.parse_meminfo("nothing") is None


def test_watts_from_supply():
    assert m.watts_from_supply(power_now="12500000") == 12.5
    assert m.watts_from_supply(current_now="1000000", voltage_now="12000000") == 12.0
    assert m.watts_from_supply() is None
    assert m.estimate_watts(0, 35) == 10.5 and m.estimate_watts(100, 35) == 35.0


def test_anton_power_parse_and_rapl():
    info = m.parse_anton_power("E=5000000\nM=262143328850\nL=2.00 8\n")
    assert info == {"energy_uj": 5000000, "max_uj": 262143328850, "load": 25.0}
    assert m.parse_anton_power("E=\nM=\nL=0.5 2\n")["energy_uj"] is None
    assert m.rapl_watts((0.0, 0), (10.0, 300_000_000)) == 30.0
    assert m.rapl_watts((0.0, 990_000_000), (10.0, 10_000_000), max_uj=1_000_000_000) == 2.0
    assert m.rapl_watts(None, (1.0, 5)) is None
    assert m.rapl_watts((0.0, 100), (10.0, 50)) is None  # wrapped with no known range


# -- energy ---------------------------------------------------------------------------------
def test_integrate_kwh_skips_gaps():
    pts = [(0, 100), (3600, 100), (3600 * 10, 100), (3600 * 11, 100)]
    kwh, covered = m.integrate_kwh(pts, max_gap=1800 * 3)
    assert kwh == pytest.approx(0.2) and covered == 7200


def test_project_month_laptop_and_server():
    month = 30 * 86400
    # laptop: 3 kWh in 10 days -> 9 kWh in 30
    assert m.project_month(3, 5 * 86400, 10 * 86400, month, always_on=False) == (3, pytest.approx(9))
    # server: 50 W average while measured -> fills gaps
    so_far, total = m.project_month(0.05, 3600, 10 * 86400, month, always_on=True)
    assert so_far == pytest.approx(12.0) and total == pytest.approx(36.0)


def test_money_words():
    assert m.money_words(1234.4, "₹") == "1,234 rupees"
    assert m.money_words(5, "$") == "5 dollars"


def test_bill_summary_projection():
    from rosekit.skills.power_bill import bill_summary

    now = datetime(2026, 12, 11)  # 10 days into a 31-day month
    start = datetime(2026, 12, 1).timestamp()
    rows = [{"ts": start + i * 300, "laptop_w": 20.0, "anton_w": 50.0} for i in range(0, 10 * 288)]
    text, nums = bill_summary(rows, now, rate=8.0, currency="₹")
    assert nums["anton_w"]["month"] == pytest.approx(50 * 24 * 31 / 1000, rel=0.01)
    assert nums["laptop_w"]["month"] == pytest.approx(20 * 24 * 31 / 1000, rel=0.01)
    assert "rupees" in text and "₹" not in text
    assert nums["total"]["cost"] == pytest.approx((nums["anton_w"]["month"] + nums["laptop_w"]["month"]) * 8)


def test_bill_summary_without_data():
    from rosekit.skills.power_bill import bill_summary

    text, nums = bill_summary([], datetime(2026, 12, 11), 8.0, "₹")
    assert "enough" in text and nums == {}


# -- battery --------------------------------------------------------------------------------
def test_discharge_slope_and_run():
    pts = [(0, 80), (1800, 75), (3600, 70)]
    assert m.discharge_slope(pts) == pytest.approx(-10)
    assert m.discharge_slope([(0, 70), (3600, 80)]) is None
    assert m.discharge_slope([(0, 70)]) is None
    rows = [{"ts": 0, "battery": 90, "plugged": 0}, {"ts": 300, "battery": 91, "plugged": 1},
            {"ts": 600, "battery": 90, "plugged": 0}, {"ts": 900, "battery": 89, "plugged": 0}]
    assert m.recent_discharge(rows, now=1000) == [(600, 90), (900, 89)]


def test_hours_words():
    assert m.hours_words(2.5) == "2 hours 30 minutes"
    assert m.hours_words(1) == "1 hour"
    assert m.hours_words(0.25) == "15 minutes"


def test_forecast_text():
    from rosekit.skills.battery_forecast import forecast_text

    assert "can't find a battery" in forecast_text(None, None, [], False)
    t = forecast_text({"battery": 60, "plugged": False, "secsleft": None}, -20.0, [("firefox", 30.0)], False)
    assert "3 hours" in t and "firefox at 30 percent CPU" in t
    assert "plugged in" in forecast_text({"battery": 60, "plugged": True}, None, [], False)
    assert "1 hour" in forecast_text({"battery": 60, "plugged": False, "secsleft": 3600}, None, [], False)
    assert "megabytes" in forecast_text({"battery": 60, "plugged": True}, None, [("chrome", 900.0)], True)


def test_parse_ps_and_tasklist():
    ps = "firefox 12.0\nfirefox 3.0\nWeb Content 8.5\nbash 0.0\n"
    assert m.parse_ps(ps, 2) == [("firefox", 15.0), ("Web Content", 8.5)]
    tl = ('"chrome.exe","1234","Console","1","204,800 K"\n'
          '"chrome.exe","1235","Console","1","102,400 K"\n'
          '"Code.exe","99","Console","1","153 600 K"\n')
    assert m.parse_tasklist(tl, 2) == [("chrome", 300.0), ("Code", 150.0)]


POWERCFG = """Existing Power Schemes (* Active)
-----------------------------------
Power Scheme GUID: 381b4222-f694-41f0-9685-ff5bb260df2e  (Balanced) *
Power Scheme GUID: 8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c  (High performance)
Power Scheme GUID: a1841308-3541-4fab-bc81-f71556f20b4a  (Power saver)
"""


def test_parse_powercfg_list_and_pick():
    plans = m.parse_powercfg_list(POWERCFG)
    assert [p.name for p in plans] == ["Balanced", "High performance", "Power saver"]
    assert plans[0].active and not plans[2].active
    assert m.pick_plan(plans, saver=True).name == "Power saver"
    assert m.pick_plan(plans, saver=False).name == "Balanced"
    assert m.pick_plan(plans[:2], saver=True) is None


# -- periods and metrics ----------------------------------------------------------------------
NOW = datetime(2026, 12, 10, 15, 30)  # a Thursday


@pytest.mark.parametrize("phrase,start,label", [
    ("today", datetime(2026, 12, 10), "today"),
    ("this week", datetime(2026, 12, 7), "this week"),
    ("last 3 days", NOW - timedelta(days=3), "the last 3 days"),
    ("past two weeks", NOW - timedelta(weeks=2), "the last 2 weeks"),
    ("this month", datetime(2026, 12, 1), "this month"),
    ("yesterday", datetime(2026, 12, 9), "yesterday"),
    ("last week", NOW - timedelta(weeks=1), "the last week"),
    ("", datetime(2026, 12, 10), "today"),
])
def test_parse_period(phrase, start, label):
    s, e, lab = m.parse_period(phrase, NOW)
    assert s == start and lab == label


@pytest.mark.parametrize("what,key", [
    ("my GPU temperature", "gpu_temp"), ("graph my spending", "spending"), ("CPU load", "cpu"),
    ("memory", "ram"), ("battery", "battery"), ("anton power", "anton_w"), ("power draw", "laptop_w"),
    ("the weather", None),
])
def test_pick_metric(what, key):
    assert m.pick_metric(what) == key


def test_daily_totals_fill_zero_days():
    start, end = datetime(2026, 12, 1), datetime(2026, 12, 3, 12)
    items = [(datetime(2026, 12, 1, 9).timestamp(), 100.0), (datetime(2026, 12, 1, 20).timestamp(), 50.0),
             (datetime(2026, 12, 3, 8).timestamp(), 20.0)]
    assert [v for _, v in m.daily_totals(items, start, end)] == [150.0, 0.0, 20.0]


# -- svg ----------------------------------------------------------------------------------------
def test_svg_line_chart():
    pts = [(1_700_000_000 + i * 300, 40 + i) for i in range(10)]
    svg = svg_line_chart(pts, "GPU <temp>", "degrees")
    assert svg.startswith("<svg") and svg.endswith("</svg>")
    assert "GPU &lt;temp&gt;" in svg and "<path d=\"M" in svg
    assert "No data" in svg_line_chart([], "x")
    assert "<circle" in svg_line_chart([(1.0, 5.0)], "one")
    page = chart_page(svg, "t", "low 40")
    assert "<!doctype html>" in page and "low 40" in page


# -- the skills with fakes ---------------------------------------------------------------------
async def test_voice_chart_metric_uses_svg_without_matplotlib(monkeypatch):
    from rosekit.skills import voice_charts as vc

    opened = []
    monkeypatch.setattr(vc, "open_target", lambda t: opened.append(t))
    monkeypatch.setattr(vc, "render_png", lambda *a: False)
    now = time.time()
    for i in range(5):
        m.append_sample({"ts": now - 600 + i * 60, "gpu_temp": 50 + i})
    out = await vc.VoiceCharts(Context(settings=Settings.load())).voice_chart("GPU temperature", "today")
    assert "low 50 degrees" in out and "high 54 degrees" in out and "average 52 degrees" in out
    assert opened and str(opened[0]).endswith(".html")


async def test_voice_chart_spending_reads_expenses_read_only(monkeypatch):
    from rosekit.core.paths import data_dir
    from rosekit.skills import voice_charts as vc

    db = sqlite3.connect(data_dir() / "expenses.sqlite3")
    db.execute("create table spent(at real, amount real, what text, category text, source text)")
    db.execute("insert into spent values (?,?,?,?,?)", (time.time() - 60, 300.0, "lunch", "food", "voice"))
    db.commit()
    db.close()
    monkeypatch.setattr(vc, "open_target", lambda t: None)
    monkeypatch.setattr(vc, "render_png", lambda *a: False)
    out = await vc.VoiceCharts(Context(settings=Settings.load())).voice_chart("my spending", "this month")
    assert "You spent 300 rupees this month" in out
    with pytest.raises(sqlite3.OperationalError):
        ro = sqlite3.connect(f"{(data_dir() / 'expenses.sqlite3').as_uri()}?mode=ro", uri=True)
        ro.execute("insert into spent values (1,1,'x','x','x')")


async def test_voice_chart_no_data_and_unknown():
    from rosekit.skills.voice_charts import VoiceCharts

    sk = VoiceCharts(Context(settings=Settings.load()))
    assert "don't have any" in await sk.voice_chart("battery", "today")
    assert "I can chart" in await sk.voice_chart("the weather")
    assert "logged spending" in await sk.voice_chart("spending")


async def test_power_saver_linux_profiles_with_undo(monkeypatch):
    from rosekit.skills import battery_forecast as bf

    calls = []

    async def fake_run(*cmd, timeout=5.0, input_text=None):
        calls.append(cmd)
        return (0, "balanced", "") if cmd[1] == "get" else (0, "", "")

    monkeypatch.setattr(bf, "run", fake_run)
    monkeypatch.setattr(bf.m, "has", lambda c: c == "powerprofilesctl")
    ctx = Context(settings=Settings.load())
    ctx.platform = "linux"
    assert await bf.BatteryForecast(ctx).power_saver(True) == "Power saver is on."
    assert ("powerprofilesctl", "set", "power-saver") in calls
    assert "Undone" in await ctx.undo.undo()
    assert calls[-1] == ("powerprofilesctl", "set", "balanced")


async def test_power_saver_falls_back_to_brightness(monkeypatch):
    from rosekit.skills import battery_forecast as bf

    monkeypatch.setattr(bf.m, "has", lambda c: False)
    ctx = Context(settings=Settings.load())
    ctx.platform = "linux"
    ctx.desktop = FakeDesktop()
    out = await bf.BatteryForecast(ctx).power_saver(True)
    assert "dimmed" in out and ("brightness", 40, None) in ctx.desktop.done
    await ctx.undo.undo()
    assert ctx.desktop.done[-1] == ("brightness", 70, None)


async def test_power_saver_windows(monkeypatch):
    from rosekit.skills import battery_forecast as bf

    calls = []

    async def fake_run(*cmd, timeout=5.0, input_text=None):
        calls.append(cmd)
        return (0, POWERCFG, "") if cmd[1] == "/list" else (0, "", "")

    monkeypatch.setattr(bf, "run", fake_run)
    ctx = Context(settings=Settings.load())
    ctx.platform = "windows"
    out = await bf.BatteryForecast(ctx).power_saver(True)
    assert "Power saver" in out
    assert ("powercfg", "/setactive", m.SAVER_GUID) in calls
    await ctx.undo.undo()
    assert calls[-1] == ("powercfg", "/setactive", m.BALANCED_GUID)


async def test_battery_forecast_from_csv_slope(monkeypatch):
    from rosekit.skills import battery_forecast as bf
    from rosekit.skills._sampler import get_sampler

    ctx = Context(settings=Settings.load())
    ctx.platform = "linux"
    sampler = get_sampler(ctx)
    monkeypatch.setattr(sampler, "battery", lambda: {"battery": 50, "plugged": False, "watts": 10.0,
                                                      "secsleft": None})
    now = time.time()
    for i, pct in enumerate([60, 57.5, 55, 52.5]):
        m.append_sample({"ts": now - 3600 + i * 900, "battery": pct, "plugged": False})

    async def fake_top(self, n=3):
        return [("python", 40.0)], False

    monkeypatch.setattr(bf.BatteryForecast, "top_programs", fake_top)
    out = await bf.BatteryForecast(ctx).battery_forecast()
    assert "50 percent" in out and "falling about 10 percent an hour" in out and "5 hours" in out
    assert "python at 40 percent CPU" in out


async def test_sampler_anton_rapl_and_estimate(monkeypatch):
    from rosekit.skills._sampler import Sampler

    class HL:
        def __init__(self):
            self.replies = ["E=1000000\nM=\nL=1.0 4\n", "E=301000000\nM=\nL=1.0 4\n"]

        async def ssh(self, cmd, timeout=20):
            return 0, self.replies.pop(0)

    class SM:
        skills = {"homelab": HL()}

    ctx = Context(settings=Settings.load())
    ctx.settings.values["homelab"]["host"] = "anton"
    ctx.extras["skill_manager"] = SM()
    s = Sampler(ctx)
    first = await s.anton_watts()  # no previous RAPL reading: load estimate
    assert first == m.estimate_watts(25.0, 60.0)
    s._last_rapl = (time.time() - 10, 1000000)  # noqa: SLF001
    second = await s.anton_watts()
    assert second == pytest.approx(30.0, rel=0.05)


async def test_power_bill_tool_reads_csv():
    from rosekit.skills.power_bill import PowerBill

    now = time.time()
    for i in range(24):
        m.append_sample({"ts": now - 7200 + i * 300, "laptop_w": 20, "anton_w": 40})
    out = await PowerBill(Context(settings=Settings.load())).power_bill()
    assert "kilowatt hours" in out and "rupees" in out

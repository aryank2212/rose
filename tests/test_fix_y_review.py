"""Fixer Y: regressions for the 0.3.0 review findings (idea removal, OCR, metrics,
CPU temperature, workbench sample, knowledge graph subscriptions, launch brief)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from rose.core.context import Context
from rose.core.paths import data_dir
from rose.core.settings import Settings
from rose.skills import _idea_tree as T
from rose.skills import _metrics as m
from rose.skills import _ocr, _page_open


@pytest.fixture(autouse=True)
def no_browser(monkeypatch):
    monkeypatch.setattr(_page_open, "opener", lambda url: None)


def board():
    t = T.new_tree()
    T.add(t, "Rose", now=1)
    T.add(t, "offline speech model", under="rose", now=2)
    T.add(t, "wake word tuning", under="Rose", now=3)
    T.add(t, "Rosetta notes", now=4)
    T.add(t, "NASA wallpaper", under="Bonjourr", now=5)
    return t


# 1. idea removal ---------------------------------------------------------------------------
def test_remove_needs_exact_or_near_exact_name():
    t = board()
    # Containment and loose fuzzy matches no longer delete anything.
    assert T.remove(t, "speech") is None
    assert T.remove(t, "rosy") is None
    assert T.size(t) == 6
    # A near-exact name of a branch with ideas under it is refused too.
    assert T.removal_target(t, "bonjour") is not None and T.remove(t, "bonjour") is None
    assert T.size(t) == 6
    # Case, spaces and a trailing "idea" don't matter for an exact name.
    assert T.remove(t, "WakeWord tuning idea") == ("Wake word tuning", 1)
    # A near-exact leaf can go.
    assert T.remove(t, "Rosetta note") == ("Rosetta notes", 1)
    assert T.remove(t, "rose") == ("Rose", 2)


def test_restore_puts_back_nodes_and_links_and_keeps_new_ones():
    t = board()
    T.link(t, "offline speech model", "rosetta notes")
    _, n, removed = T.remove_id(t, T.find(t, "rose"))
    assert n == 3 and t["links"] == []
    T.add(t, "new thing", now=9)
    assert T.restore(t, removed) == 3
    assert T.size(t) == 7 and len(t["links"]) == 1
    assert T.find(t, "new thing") is not None


async def test_idea_remove_skill_refuses_fuzzy_branch_and_can_undo():
    from rose.skills.idea_board import IdeaBoard

    ctx = Context(settings=Settings.load())
    ib = IdeaBoard(ctx)
    await ib.start()
    await ib.idea_add("Rose")
    await ib.idea_add("gesture control", under="Rose")
    await ib.idea_add("wake word", under="Rose")
    await ib.idea_add("NASA wallpaper", under="Bonjourr")
    out = await ib.idea_remove("bonjour")
    assert out.startswith("The closest idea is Bonjourr, with 1 idea under it") and T.size(ib.tree) == 5
    out = await ib.idea_remove("gesture")
    assert "didn't remove" in out and "Gesture control" in out and T.size(ib.tree) == 5
    assert "Removed Rose and the 2 ideas under it." == await ib.idea_remove("rose")
    assert T.size(ib.tree) == 2
    backups = list(data_dir().glob("ideas.backup-*.json"))
    assert backups and T.size(json.loads(backups[0].read_text())) == 5
    assert (await ctx.undo.undo()).startswith("Undone: removing Rose")
    assert T.size(ib.tree) == 5
    assert T.size(json.loads((data_dir() / "ideas.json").read_text())) == 5


# 2. OCR: Tesseract's answer stands, even empty -----------------------------------------------
async def test_ocr_never_uploads_when_tesseract_ran(monkeypatch, tmp_path):
    sent = []

    async def vision(ctx, path):
        sent.append(path)
        return "cloud text"

    monkeypatch.setattr(_ocr, "_vision", vision)
    monkeypatch.setattr(_ocr, "_tesseract", lambda path, lang="eng": "   \n")
    img = tmp_path / "s.png"
    img.write_bytes(b"x")
    assert await _ocr.read_text(None, img) == ("", "tesseract")
    assert await _ocr.read_text(None, img, prefer_vision=True) == ("", "tesseract")
    assert sent == []
    monkeypatch.setattr(_ocr, "_tesseract", lambda path, lang="eng": None)  # not installed
    assert await _ocr.read_text(None, img) == ("cloud text", "vision")
    assert len(sent) == 1

    async def no_vision(ctx, path):
        return None

    monkeypatch.setattr(_ocr, "_vision", no_vision)
    with pytest.raises(_ocr.OcrError):
        await _ocr.read_text(None, img)


async def test_screen_ocr_says_no_text_when_tesseract_finds_none(monkeypatch):
    from tests.conftest import FakeBrain, FakeDesktop

    from rose.skills.screen_ocr import ScreenOcr

    ctx = Context(settings=Settings.load(), desktop=FakeDesktop(), brain=FakeBrain(reply="x"))

    async def see(*a, **k):
        raise AssertionError("the screenshot must not be uploaded")

    ctx.brain.see = see
    monkeypatch.setattr(_ocr, "_tesseract", lambda path, lang="eng": "")
    assert await ScreenOcr(ctx).screen_ocr("full") == "I didn't find any text there."


# 3. daily totals: exclusive end -------------------------------------------------------------
def test_daily_totals_period_ending_at_midnight_has_no_extra_day():
    now = datetime(2026, 12, 10, 15, 0)
    start, end, label = m.parse_period("yesterday", now)
    items = [(datetime(2026, 12, 9, 12).timestamp(), 40.0)]
    pts = m.daily_totals(items, start, end)
    assert label == "yesterday" and [v for _, v in pts] == [40.0]
    start, end, _ = m.parse_period("today", now)
    assert len(m.daily_totals([], start, end)) == 1
    start, end, _ = m.parse_period("this week", now)  # Monday 7th to now (Thursday)
    assert len(m.daily_totals([], start, end)) == 4


# 4. CPU temperature ----------------------------------------------------------------------------
@pytest.mark.parametrize("what,key", [
    ("cpu temperature", "cpu_temp"), ("CPU temp", "cpu_temp"), ("processor temperature", "cpu_temp"),
    ("temperature", "gpu_temp"), ("gpu temperature", "gpu_temp"), ("cpu", "cpu"), ("cpu load", "cpu"),
])
def test_pick_metric_cpu_temperature(what, key):
    assert m.pick_metric(what) == key


def test_pick_cpu_temp_and_thermal_zones(tmp_path):
    e = SimpleNamespace
    temps = {"nvme": [e(label="Composite", current=40.0)],
             "coretemp": [e(label="Core 0", current=55.0), e(label="Package id 0", current=61.0)]}
    assert m.pick_cpu_temp(temps) == 61.0
    assert m.pick_cpu_temp({"k10temp": [e(label="", current=48.5)]}) == 48.5
    assert m.pick_cpu_temp({"acpitz": [e(label="", current=30.0)]}) is None
    for i, (kind, milli) in enumerate([("acpitz", "30000"), ("x86_pkg_temp", "57000"), ("cpu-thermal", "70000")]):
        z = tmp_path / f"thermal_zone{i}"
        z.mkdir()
        (z / "type").write_text(kind + "\n")
        (z / "temp").write_text(milli + "\n")
    assert m.thermal_zone_cpu_temp(str(tmp_path)) == 57.0
    assert m.thermal_zone_cpu_temp(str(tmp_path / "none")) is None


def test_csv_with_old_header_stays_readable(tmp_path):
    path = tmp_path / "metrics.csv"
    old = ["ts", "cpu", "ram", "gpu_temp", "battery", "plugged", "laptop_w", "anton_w"]
    path.write_text(",".join(old) + "\n100,5,,,,,,\n")
    m.append_sample({"ts": 200, "cpu": 7, "cpu_temp": 52.5}, path)
    rows = m.load_rows(path=path)
    assert rows[0]["cpu"] == 5 and rows[0].get("cpu_temp") is None
    assert rows[1]["cpu"] == 7 and rows[1]["cpu_temp"] == 52.5


def test_sampler_records_cpu_temp(monkeypatch):
    import sys

    from rose.skills._sampler import Sampler

    fake = SimpleNamespace(sensors_temperatures=lambda: {
        "coretemp": [SimpleNamespace(label="Package id 0", current=63.0)]})
    monkeypatch.setitem(sys.modules, "psutil", fake)
    assert Sampler(Context(settings=Settings.load())).cpu_temp() == 63.0
    monkeypatch.setitem(sys.modules, "psutil", SimpleNamespace(sensors_temperatures=lambda: {}))
    monkeypatch.setattr(m, "thermal_zone_cpu_temp", lambda base="/sys/class/thermal": 44.0)
    ctx = Context(settings=Settings.load())
    ctx.platform = "linux"
    assert Sampler(ctx).cpu_temp() == 44.0


async def test_voice_chart_temperature_falls_back_to_cpu(monkeypatch):
    import time

    from rose.skills import voice_charts as vc

    monkeypatch.setattr(vc, "open_target", lambda t: None)
    monkeypatch.setattr(vc, "render_png", lambda *a: False)
    skill = vc.VoiceCharts(Context(settings=Settings.load()))
    assert await skill.voice_chart("cpu temperature", "today") == "CPU temperature isn't recorded for today yet."
    now = time.time()
    for i in range(3):
        m.append_sample({"ts": now - 300 + i * 60, "cpu_temp": 50 + i})
    out = await skill.voice_chart("temperature", "today")
    assert out.startswith("Your CPU temperature today: low 50 degrees")
    assert "GPU temperature" in await skill.voice_chart("gpu temperature", "today")


# 5. workbench: his gear.stl beats the sample --------------------------------------------------
async def test_workbench_prefers_user_file_over_sample_words(tmp_path: Path):
    from rose.core.pages import get_pages
    from rose.skills._workbench_logic import is_sample_request, wants_sample
    from rose.skills.workbench import Workbench

    assert is_sample_request("sample") and is_sample_request("Demo") and is_sample_request("")
    assert not is_sample_request("gear") and wants_sample("gear")
    ctx = Context(settings=Settings.load())
    ctx.settings.values["workbench"]["search_roots"] = [str(tmp_path)]
    wb = Workbench(ctx)
    await wb.start()
    st = get_pages(ctx).state("workbench")
    assert "sample arc reactor" in await wb.workbench_open("gear")  # no file yet: the sample
    (tmp_path / "gear.stl").write_bytes(b"solid g\nendsolid g\n")
    out = await wb.workbench_open("gear")
    assert out.startswith("gear is on the workbench") and st["model"] == "file"
    assert "sample arc reactor" in await wb.workbench_open("sample")
    assert st["model"] == "sample"


# 6. knowledge graph subscribes once ---------------------------------------------------------
async def test_knowledge_graph_start_is_idempotent():
    from rose.core.pages import get_pages
    from rose.skills.knowledge_graph import PAGE, KnowledgeGraph

    ctx = Context(settings=Settings.load())
    ctx.settings.values["knowledge"]["folders"] = []
    k = KnowledgeGraph(ctx)
    await k.start()
    get_pages(ctx).pages.pop(PAGE)  # the tools call start() again when the page is missing
    await k.knowledge_map()
    get_pages(ctx).pages.pop(PAGE)
    await k.knowledge_map()
    assert ctx.bus._handlers["ideas.changed"].count(k._stale) == 1  # noqa: SLF001
    await k.stop()
    assert k._stale not in ctx.bus._handlers["ideas.changed"]  # noqa: SLF001
    await k.start()
    assert ctx.bus._handlers["ideas.changed"].count(k._stale) == 1  # noqa: SLF001


# 7. launch brief uses calendar dates --------------------------------------------------------
def test_launch_brief_says_today_or_tomorrow_by_local_date():
    from rose.skills import launch_control as lc

    local_tz = datetime.now().astimezone().tzinfo
    now = datetime(2026, 12, 13, 22, 0, tzinfo=local_tz)
    late = {"id": "a", "name": "Starlink", "net": (now + timedelta(hours=4)).astimezone(timezone.utc).isoformat(),
            "provider": "SpaceX", "pad": "", "status": "Go"}
    assert lc.brief_text([late], now).startswith("Launch tomorrow: SpaceX's Starlink")
    soon = dict(late, net=(now + timedelta(hours=1)).astimezone(timezone.utc).isoformat())
    assert lc.brief_text([soon], now).startswith("Launch today: ")
    far = dict(late, net=(now + timedelta(days=3)).astimezone(timezone.utc).isoformat())
    assert lc.brief_text([far], now) == ""
    assert lc.day_word(now + timedelta(days=3), now) == (now + timedelta(days=3)).strftime("%A")
    assert lc.brief_text([dict(late, net="soon")], now) == ""

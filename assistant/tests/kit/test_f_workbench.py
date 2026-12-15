"""Team f: holo workbench (pure helpers and the skill against a fake browser)."""

from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest

from rosekit.core.context import Context
from rosekit.core.pages import get_pages
from rosekit.core.settings import Settings
from rosekit.skills import _page_open
from rosekit.skills._workbench_logic import (
    find_models,
    inline_gltf,
    match_score,
    model_format,
    next_zoom,
    obj_parts,
    parse_amount,
    parse_speed,
    pick_model,
    wants_sample,
)
from rosekit.skills.workbench import Workbench


@pytest.fixture
def opened(monkeypatch):
    urls = []
    monkeypatch.setattr(_page_open, "opener", urls.append)
    return urls


def test_model_format_and_sample_words():
    assert model_format("a/Gear.STL") == "stl"
    assert model_format("x.glb") == "glb"
    assert model_format("x.png") is None
    assert wants_sample("") and wants_sample("sample") and wants_sample("arc reactor")
    assert not wants_sample("gear housing")


def test_speed_words():
    assert parse_speed("stop", 40) == 0
    assert parse_speed("slow") == 12
    assert parse_speed("fast") == 90
    assert parse_speed("45") == 45
    assert parse_speed("ninety") == 90
    assert parse_speed("faster", 30) == 60
    assert parse_speed("slower", 30) == 15
    assert parse_speed("reverse", 30) == -30
    assert parse_speed("1000") == 360
    assert parse_speed("", 20) == 20


def test_zoom_levels():
    assert next_zoom(1, "in") == 1.4
    assert next_zoom(1.4, "out") == 1.0
    assert next_zoom(1, "2") == 2
    assert next_zoom(1, "150 percent") == 1.5
    assert next_zoom(3, "fit") == 1
    assert next_zoom(7, "a lot closer") == 8  # capped
    assert next_zoom(0.25, "out") == 0.2


def test_explode_amounts():
    assert parse_amount("apart") == 1
    assert parse_amount("half way") == 0.5
    assert parse_amount("30 percent") == 0.3
    assert parse_amount("0.4") == 0.4
    assert parse_amount("put it together") == 0
    assert parse_amount("a bit") == 0.25
    assert parse_amount("banana") is None


def test_find_and_pick_models(tmp_path: Path):
    (tmp_path / "cad" / "parts").mkdir(parents=True)
    (tmp_path / "cad" / "parts" / "gear_housing.stl").write_bytes(b"solid x")
    (tmp_path / "cad" / "drone-frame.glb").write_bytes(b"glTF")
    (tmp_path / ".hidden").mkdir()
    (tmp_path / ".hidden" / "gear.stl").write_bytes(b"x")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "gear.obj").write_bytes(b"x")
    found = find_models([tmp_path], max_depth=4)
    names = sorted(p.name for p in found)
    assert names == ["drone-frame.glb", "gear_housing.stl"]
    assert find_models([tmp_path], max_depth=1) == [tmp_path / "cad" / "drone-frame.glb"]
    assert pick_model("gear housing", found).name == "gear_housing.stl"
    assert pick_model("the drone frame model", found).name == "drone-frame.glb"
    assert pick_model("spaceship", found) is None
    assert match_score("gear", "gear.stl") == 1.0


def test_inline_gltf_packs_side_files(tmp_path: Path):
    (tmp_path / "m.bin").write_bytes(b"\x00\x01")
    (tmp_path / "secret.txt").write_text("no")
    doc = {"buffers": [{"uri": "m.bin"}, {"uri": "../secret.txt"}, {"uri": "https://x.example/a.bin"}],
           "images": [{"uri": "missing.png"}]}
    out = json.loads(inline_gltf(json.dumps(doc).encode(), tmp_path))
    assert out["buffers"][0]["uri"] == "data:application/octet-stream;base64," + base64.b64encode(b"\x00\x01").decode()
    assert out["buffers"][1]["uri"] == "../secret.txt"
    assert out["buffers"][2]["uri"].startswith("https://")
    assert out["images"][0]["uri"] == "missing.png"
    with pytest.raises(ValueError):
        inline_gltf(json.dumps(doc).encode(), tmp_path, max_bytes=10)


def test_obj_parts():
    assert obj_parts("o a\nv 1 2 3\no b\n") == 2


async def test_workbench_sample_and_commands(opened):
    ctx = Context(settings=Settings.load())
    wb = Workbench(ctx)
    await wb.start()
    st = get_pages(ctx).state("workbench")
    # A command before opening opens the sample first.
    out = await wb.workbench_spin("slow")
    assert "sample" in out and st["model"] == "sample" and st["spin"] == 12
    assert opened and opened[0].endswith("/p/workbench")
    rev = st["rev"]
    assert "Zoom 1.4" in await wb.workbench_zoom("in")
    assert "apart" in await wb.workbench_explode("apart") and st["explode"] == 1
    assert "together" in await wb.workbench_explode("together") and st["explode"] == 0
    assert "Wireframe" in await wb.workbench_wireframe(True) and st["wireframe"] is True
    reset = st["reset"]
    assert await wb.workbench_reset() == "View reset."
    assert st["reset"] == reset + 1 and st["spin"] == 0 and st["zoom"] == 1
    assert st["rev"] == rev  # commands don't reload the model
    assert "Stopped" in await wb.workbench_spin("stop")


async def test_workbench_opens_a_named_file(tmp_path: Path, opened, monkeypatch):
    ctx = Context(settings=Settings.load())
    ctx.settings.values["workbench"]["search_roots"] = [str(tmp_path)]
    (tmp_path / "models").mkdir()
    data = b"o body\nv 0 0 0\no lid\nv 1 1 1\n"
    (tmp_path / "models" / "robot_arm.obj").write_bytes(data)
    wb = Workbench(ctx)
    await wb.start()
    out = await wb.workbench_open("robot arm")
    assert "robot_arm is on the workbench" in out
    pages = get_pages(ctx)
    st = pages.state("workbench")
    assert st["format"] == "obj" and st["model"] == "file"
    assert base64.b64decode(pages.pages["workbench_model"].html) == data
    assert "model_b64" not in st and len(json.dumps(st)) < 500  # the state stays small
    assert "couldn't find" in await wb.workbench_open("spaceship")


async def test_workbench_size_limit(tmp_path: Path, opened):
    ctx = Context(settings=Settings.load())
    ctx.settings.values["workbench"]["max_mb"] = 1
    big = tmp_path / "huge.stl"
    big.write_bytes(b"0" * 1_500_000)
    wb = Workbench(ctx)
    out = await wb.workbench_open(str(big))
    assert "limit" in out
    stl = tmp_path / "bracket.stl"
    stl.write_bytes(b"solid bracket\nendsolid\n")
    assert "one solid piece" in await wb.workbench_open(str(stl))
    assert "nothing to take apart" in await wb.workbench_explode("apart")

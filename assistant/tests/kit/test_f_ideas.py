"""Team f: idea board tree operations and the skill."""

from __future__ import annotations

import json
import math

import pytest

from rosekit.core.context import Context
from rosekit.core.pages import get_pages
from rosekit.core.paths import data_dir
from rosekit.core.settings import Settings
from rosekit.skills import _idea_tree as T
from rosekit.skills import _page_open
from rosekit.skills.idea_board import IdeaBoard


@pytest.fixture(autouse=True)
def no_browser(monkeypatch):
    monkeypatch.setattr(_page_open, "opener", lambda url: None)


def board():
    t = T.new_tree()
    T.add(t, "Rose", now=1)
    T.add(t, "offline speech model", under="rose", now=2)
    T.add(t, "wake word tuning", under="Rose", now=3)
    T.add(t, "Screenshot redaction", now=4)
    T.add(t, "fine tune small model", under="screenshot redaction", now=5)
    return t


def test_add_and_fuzzy_parent():
    t = board()
    assert T.size(t) == 5
    rose = T.find(t, "rose")
    assert [t["nodes"][k]["text"] for k in T.children(t, rose)] == ["Offline speech model", "Wake word tuning"]
    res = T.add(t, "noise filter", under="the wake-word tunning")  # typo, fuzzy match
    assert res["parent_text"] == "Wake word tuning" and not res["new_parent"]
    res = T.add(t, "Hyprland widget", under="desktop stuff")  # unknown parent becomes a branch
    assert res["new_parent"] and t["nodes"][res["parent"]]["parent"] == T.ROOT
    assert T.add(t, "offline speech model", under="Rose")["duplicate"]
    with pytest.raises(ValueError):
        T.add(t, "   ")


def test_find_prefers_exact_then_contains():
    t = board()
    assert t["nodes"][T.find(t, "speech model")]["text"] == "Offline speech model"
    assert T.find(t, "quantum banana") is None
    assert T.find(t, "Ideas") == T.ROOT
    assert T.find(t, "Ideas", include_root=False) is None


def test_remove_subtree_and_links():
    t = board()
    assert T.link(t, "offline speech", "fine tune") is not None
    assert len(t["links"]) == 1
    assert T.link(t, "offline speech", "fine tune small model") is not None
    assert len(t["links"]) == 1  # no duplicate link
    text, n = T.remove(t, "rose")
    assert text == "Rose" and n == 3
    assert t["links"] == []
    assert T.size(t) == 2
    assert T.remove(t, "nothing like it") is None
    assert T.link(t, "nope", "screenshot") is None


def test_radial_layout():
    t = board()
    lay = T.radial_layout(t, ring=100)
    by = {n["id"]: n for n in lay["nodes"]}
    assert by[T.ROOT]["x"] == 0 and by[T.ROOT]["y"] == 0
    for n in lay["nodes"]:
        r = math.hypot(n["x"], n["y"])
        assert abs(r - 100 * n["depth"]) < 0.5
    assert len(lay["edges"]) == 5
    branches = {n["branch"] for n in lay["nodes"] if n["depth"] == 1}
    assert branches == {0, 1}
    assert T.outline(t)[0] == "- Rose"


async def test_skill_roundtrip():
    ctx = Context(settings=Settings.load())
    ib = IdeaBoard(ctx)
    await ib.start()
    assert "Added Rose" in await ib.idea_add("Rose")
    assert "under Rose" in await ib.idea_add("gesture control", under="rose")
    assert "new branch" in await ib.idea_add("NASA wallpaper", under="Bonjourr")
    assert "already" in await ib.idea_add("gesture control", under="Rose")
    assert "Linked" in await ib.idea_link("gesture control", "nasa wallpaper")
    st = get_pages(ctx).state("ideas")
    assert len(st["layout"]["nodes"]) == 5 and len(st["layout"]["links"]) == 1
    saved = json.loads((data_dir() / "ideas.json").read_text())
    assert T.size(saved) == 4
    assert "4 ideas" in await ib.idea_board_show()
    assert "Removed Bonjourr and the 1" in await ib.idea_remove("bonjourr")
    assert "Cleared 2 ideas" in await ib.idea_board_clear()
    assert list(data_dir().glob("ideas.backup-*.json"))
    assert "empty" in await ib.idea_board_show()
    assert "already empty" in await ib.idea_board_clear()

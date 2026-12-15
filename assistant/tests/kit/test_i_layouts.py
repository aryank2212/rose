"""Window choreography: parsing, rectangles, matching, the skill with a fake mover, and the parsers."""

from __future__ import annotations

import pytest

from rosekit.core.context import Context
from rosekit.core.settings import Settings
from rosekit.desktop.base import Window
from rosekit.skills import _winctl
from rosekit.skills._winctl import Placed, Unsupported
from rosekit.skills.window_layouts import (
    WindowLayouts, frac_rect, layout_name_in, match_window, parse_arrangement, parse_presets, rect_to_frac,
    slot_rect,
)


# -- parsing -----------------------------------------------------------------------------
@pytest.mark.parametrize("text,expected", [
    ("Put Firefox on the left and VS Code on the right", [("firefox", "left"), ("vs code", "right")]),
    ("terminal in the top right corner, spotify bottom-right", [("terminal", "top right"), ("spotify", "bottom right")]),
    ("put this full screen", [("this", "full")]),
    ("left half", [("", "left")]),
    ("firefox and code side by side", [("firefox", "left"), ("code", "right")]),
    ("obsidian on the left third then chrome on the right two thirds",
     [("obsidian", "left third"), ("chrome", "right two thirds")]),
    ("move discord to the middle", [("discord", "center")]),
    ("kitty in the upper left, firefox lower right", [("kitty", "top left"), ("firefox", "bottom right")]),
    ("firefox please", [("firefox", None)]),
])
def test_parse_arrangement(text, expected):
    assert parse_arrangement(text) == expected


def test_slot_rects_tile_the_screen_exactly():
    area = (0, 30, 1921, 1050)  # odd width on purpose
    left, right = slot_rect("left", area), slot_rect("right", area)
    assert left[0] == 0 and left[1] == 30 and left[3] == 1050
    assert left[0] + left[2] == right[0]
    assert right[0] + right[2] == 1921
    thirds = [slot_rect(s, area) for s in ("left third", "center third", "right third")]
    assert thirds[0][0] + thirds[0][2] == thirds[1][0]
    assert thirds[2][0] + thirds[2][2] == 1921
    assert slot_rect("full", area) == area
    assert slot_rect("bottom right", (100, 0, 1000, 800)) == (600, 400, 500, 400)


def test_slot_rect_gap_and_minimum():
    assert slot_rect("left", (0, 0, 1000, 800), gap=10) == (10, 10, 480, 780)
    assert frac_rect((0, 0, 0.01, 0.01), (0, 0, 100, 100)) == (0, 0, 50, 50)


def test_rect_fraction_round_trip():
    area = (0, 0, 1920, 1080)
    frac = rect_to_frac((960, 0, 960, 1080), area)
    assert frac == [0.5, 0.0, 0.5, 1.0]
    assert frac_rect(tuple(frac), (0, 0, 2560, 1440)) == (1280, 0, 1280, 1440)


def test_match_window_aliases_and_fuzzy():
    wins = [Window(title="Mozilla Firefox", app="firefox", id="a"),
            Window(title="main.py - Visual Studio Code", app="Code", id="b"),
            Window(title="~", app="kitty", id="c"),
            Window(title="Spotify Premium", app="Spotify", id="d")]
    assert match_window(wins, "firefox").id == "a"
    assert match_window(wins, "VS Code").id == "b"
    assert match_window(wins, "vscode").id == "b"
    assert match_window(wins, "terminal").id == "c"
    assert match_window(wins, "spotfy").id == "d"
    assert match_window(wins, "gimp") is None
    assert match_window(wins, "") is None


def test_layout_name_and_presets():
    assert layout_name_in("code layout", ["code", "study"]) == "code"
    assert layout_name_in("switch to my Study layout", ["code", "study"]) == "study"
    assert layout_name_in("put firefox on the left", ["code"]) is None
    presets = parse_presets(["code = code on the left and firefox on the right", "broken"])
    assert presets == {"code": "code on the left and firefox on the right"}


# -- backend choice and parsers --------------------------------------------------------------
def test_backend_name():
    assert _winctl.backend_name("windows", "windows", False) == "windows"
    assert _winctl.backend_name("linux", "hyprland", True) == "hyprland"
    assert _winctl.backend_name("linux", "gnome", True) == ""
    assert _winctl.backend_name("linux", "gnome", False) == "x11"
    assert _winctl.backend_name("linux", "kde", True) == "kde"
    assert _winctl.backend_name("linux", "x11", False) == "x11"


def test_gnome_wayland_says_why():
    with pytest.raises(Unsupported, match="GNOME"):
        _winctl.make_mover("linux", "gnome", wayland=True)


def test_hypr_work_area_scale_rotation_and_bars():
    mon = {"x": 0, "y": 0, "width": 2880, "height": 1800, "scale": 1.5, "transform": 0, "reserved": [0, 40, 0, 0]}
    assert _winctl.hypr_work_area(mon) == (0, 40, 1920, 1160)
    rotated = {"x": 1920, "y": 0, "width": 1920, "height": 1080, "scale": 1, "transform": 1, "reserved": [0, 0, 0, 0]}
    assert _winctl.hypr_work_area(rotated) == (1920, 0, 1080, 1920)


def test_x11_parsers():
    out = ("0x03a00003  0 1234   10   20   800  600 host Mozilla Firefox\n"
           "0x01200001 -1 999    0    0    1920 30   host panel\n")
    rows = _winctl.parse_wmctrl_lpg(out)
    assert rows[0][0].id == "0x03a00003" and rows[0][0].title == "Mozilla Firefox" and rows[0][1] == (10, 20, 800, 600)
    assert rows[1][0].workspace == "-1"
    desks = "0  * DG: 1920x1080  VP: 0,0  WA: 0,30 1920x1050  one\n1  - DG: 1920x1080  VP: N/A  WA: N/A  two"
    assert _winctl.parse_wmctrl_desktops(desks) == ("0", (0, 30, 1920, 1050))
    mons = "Monitors: 2\n 0: +*eDP-1 1920/344x1080/193+0+0  eDP-1\n 1: +HDMI-1 2560/597x1440/336+1920+0  HDMI-1"
    assert _winctl.parse_xrandr_monitors(mons) == [(0, 0, 1920, 1080), (1920, 0, 2560, 1440)]
    assert _winctl.monitor_for((2000, 100, 500, 500), _winctl.parse_xrandr_monitors(mons)) == (1920, 0, 2560, 1440)
    assert _winctl.parse_kdotool_geometry("Window 1\n  Position: 10,20\n  Geometry: 800x600") == (10, 20, 800, 600)


async def test_hyprland_mover_floats_then_moves(monkeypatch):
    calls = []

    async def fake_run(*cmd, timeout=5.0, input_text=None):
        calls.append(cmd)
        if cmd[:2] == ("hyprctl", "-j") and cmd[2] == "monitors":
            return 0, '[{"id": 0, "focused": true, "activeWorkspace": {"id": 1}, "x": 0, "y": 0,' \
                      ' "width": 1920, "height": 1080, "scale": 1, "reserved": [0, 0, 0, 0]}]', ""
        if cmd[:2] == ("hyprctl", "dispatch"):
            return 0, "ok", ""
        return 0, "[]", ""

    monkeypatch.setattr(_winctl, "run", fake_run)
    mover = _winctl.HyprlandMover()
    p = Placed(window=Window(title="t", app="firefox", id="0xabc"), rect=(0, 0, 500, 500), floating=False, workspace="1")
    await mover.move(p, (0, 0, 960, 1080))
    dispatched = [c[2:] for c in calls if c[:2] == ("hyprctl", "dispatch")]
    assert ("setfloating", "address:0xabc") in dispatched
    assert ("resizewindowpixel", "exact 960 1080,address:0xabc") in dispatched
    assert ("movewindowpixel", "exact 0 0,address:0xabc") in dispatched
    calls.clear()
    await mover.restore(p)
    assert ("settiled", "address:0xabc") in [c[2:] for c in calls if c[:2] == ("hyprctl", "dispatch")]


# -- the skill with a fake mover -------------------------------------------------------------
class FakeMover(_winctl.Mover):
    name = "fake"

    def __init__(self) -> None:
        self.items = [
            Placed(window=Window(title="Mozilla Firefox", app="firefox", id="1"), rect=(100, 100, 800, 600)),
            Placed(window=Window(title="main.py - Visual Studio Code", app="code", id="2"), rect=(0, 0, 1920, 1080)),
        ]
        self.moves: list[tuple[str, tuple]] = []

    async def windows(self, everywhere=False):
        return list(self.items)

    async def active(self):
        return self.items[1]

    async def area_for(self, p):
        return (0, 0, 1920, 1080)

    async def move(self, p, rect):
        self.moves.append((p.window.id, rect))
        p.rect = rect

    async def restore(self, p):
        self.moves.append((p.window.id, p.rect))


def make_skill():
    ctx = Context(settings=Settings.load())
    skill = WindowLayouts(ctx)
    skill._mover = FakeMover()
    return ctx, skill


async def test_arrange_windows_and_undo():
    ctx, skill = make_skill()
    reply = await skill.arrange_windows("Put Firefox on the left and VS Code on the right")
    assert reply == "Firefox on the left and VS Code on the right."
    assert skill._mover.moves == [("1", (0, 0, 960, 1080)), ("2", (960, 0, 960, 1080))]
    assert "Undone" in await ctx.undo.undo()
    assert skill._mover.moves[-2:] == [("1", (100, 100, 800, 600)), ("2", (0, 0, 1920, 1080))]


async def test_arrange_reports_missing_and_active_window():
    ctx, skill = make_skill()
    reply = await skill.arrange_windows("gimp on the left and this on the right")
    assert "couldn't find gimp" in reply
    assert skill._mover.moves == [("2", (960, 0, 960, 1080))]
    assert "Tell me where" in await skill.arrange_windows("hello there")


async def test_save_apply_list_forget_layout():
    ctx, skill = make_skill()
    assert "Saved the study layout with 2 windows" in await skill.save_layout("this layout as Study")
    skill._mover.items[0].rect = (0, 0, 10, 10)
    reply = await skill.apply_layout("study layout")
    assert "2 windows placed" in reply
    assert ("1", (100, 100, 800, 600)) in skill._mover.moves
    assert "study" in await skill.list_layouts()
    assert "code" in await skill.list_layouts()  # the preset from settings
    # A saved name also works through arrange_windows.
    assert "Study layout" in await skill.arrange_windows("study layout")
    assert "Forgot" in await skill.forget_layout("study")
    assert "don't have" in await skill.forget_layout("study")
    await ctx.undo.undo()
    assert "study" in await skill.list_layouts()


async def test_preset_layout_from_settings():
    ctx, skill = make_skill()
    reply = await skill.apply_layout("code")
    assert "left two thirds" in reply and "right third" in reply


async def test_unsupported_desktop_message():
    ctx = Context(settings=Settings.load())
    skill = WindowLayouts(ctx)

    def boom():
        raise Unsupported("Not here.")

    skill.mover = boom
    assert await skill.arrange_windows("firefox left") == "Not here."

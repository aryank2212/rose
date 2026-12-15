"""Regression tests for fixer W: sender-chosen names in the send approval and
the important flag; the Downloads tidy-up asks about the plan it then moves."""

from pathlib import Path

import pytest

from rosekit.core.context import Context
from rosekit.core.settings import Settings
from rosekit.messaging.hub import MessagingHub
from rosekit.messaging.store import Store
from rosekit.messaging.whatsapp import SendError


def hub_with(important=(), allow=False):
    ctx = Context(settings=Settings.load())
    ctx.settings.set("messaging", "important_contacts", list(important))
    asked = []

    async def approver(action):
        asked.append(action)
        return allow

    ctx.guard.add_approver(approver)
    return MessagingHub(ctx, Store()), asked


# -- 1. a stranger calling themselves "Mom" -------------------------------------------
async def test_sender_chosen_name_shows_end_of_number_in_allow():
    hub, asked = hub_with()
    stranger = hub.remember("whatsapp", "919999994821@s.whatsapp.net", name="Mom")
    with pytest.raises(SendError):
        await hub.send(stranger, "hi")
    first = asked[0].summary.splitlines()[0]
    assert first.startswith("Send to Mom (…4821) on Whatsapp")
    assert asked[0].details["to"] == "Mom (…4821)"
    assert asked[0].details["name_from"] == "them"


async def test_owner_given_name_stays_plain():
    hub, asked = hub_with()
    mom = hub.name_contact(hub.remember("whatsapp", "911111112222@s.whatsapp.net", name="x"), "Mom")
    with pytest.raises(SendError):
        await hub.send(mom, "hi")
    assert asked[0].summary.startswith("Send to Mom on Whatsapp")
    assert asked[0].details["name_from"] == "you"


def test_number_as_label_is_not_repeated():
    hub, _ = hub_with()
    c = hub.remember("whatsapp", "919876543210@s.whatsapp.net", name="919876543210")
    assert hub.recipient(c) == "919876543210"


def test_push_name_never_marks_important():
    hub, _ = hub_with(important=["Mom", "+91 98765 43210", "@riya.k"])
    stranger = hub.remember("whatsapp", "919999994821@s.whatsapp.net", name="Mom")
    assert not stranger.important
    mom = hub.name_contact(hub.remember("whatsapp", "911111112222@s.whatsapp.net", name="x"), "Mom")
    assert mom.important
    by_number = hub.remember("whatsapp", "919876543210@s.whatsapp.net", name="Anyone")
    assert by_number.important
    ig = hub.remember("instagram", "1777", name="riya.k", username="riya.k")
    assert ig.important
    ig_name_only = hub.remember("instagram", "1888", name="Mom", username="mom")
    assert not ig_name_only.important


# -- 2. downloads: ask about the current plan, move exactly it, never overwrite ----------
def downloads_skill(folder: Path, allow=True):
    from rosekit.skills.downloads import Downloads

    ctx = Context(settings=Settings.load())
    ctx.settings.set("downloads", "folder", str(folder))
    asked = []

    async def approver(action):
        asked.append(action)
        # Something appears after the plan was shown, before the move.
        (folder / "Documents").mkdir(exist_ok=True)
        (folder / "Documents" / "a.pdf").write_text("keep me")
        (folder / "late.pdf").write_text("late")
        return allow

    ctx.guard.add_approver(approver)
    return Downloads(ctx), ctx, asked


async def test_tidy_asks_with_fresh_plan_and_never_overwrites(tmp_path: Path):
    (tmp_path / "a.pdf").write_text("new")
    (tmp_path / "b.png").write_text("img")
    skill, ctx, asked = downloads_skill(tmp_path)
    # An old stored plan must not be what runs.
    skill.plan = [(tmp_path / "gone.pdf", tmp_path / "Documents" / "gone.pdf")]
    reply = await skill.tidy_downloads()
    assert len(asked) == 1
    assert "Move 2 files" in asked[0].summary and "a.pdf" in asked[0].summary
    assert asked[0].details["count"] == 2
    assert "Moved 2 files" in reply
    assert (tmp_path / "Documents" / "a.pdf").read_text() == "keep me"  # not overwritten
    moved = [p for p in (tmp_path / "Documents").iterdir() if p.read_text() == "new"]
    assert len(moved) == 1 and moved[0].name != "a.pdf"
    assert (tmp_path / "late.pdf").exists()  # not in the plan you allowed
    assert (tmp_path / "Pictures" / "b.png").exists()
    await ctx.undo.undo()
    assert (tmp_path / "a.pdf").read_text() == "new"
    assert (tmp_path / "b.png").exists()
    assert (tmp_path / "Documents" / "a.pdf").read_text() == "keep me"


async def test_tidy_denied_moves_nothing(tmp_path: Path):
    (tmp_path / "a.pdf").write_text("new")
    skill, _, asked = downloads_skill(tmp_path, allow=False)
    reply = await skill.tidy_downloads()
    assert asked and "didn't allow" in reply
    assert (tmp_path / "a.pdf").read_text() == "new"


def test_move_no_clobber_picks_free_name(tmp_path: Path):
    from rosekit.skills.downloads import move_no_clobber

    (tmp_path / "x.txt").write_text("src")
    (tmp_path / "d").mkdir()
    (tmp_path / "d" / "x.txt").write_text("there")
    out = move_no_clobber(tmp_path / "x.txt", tmp_path / "d" / "x.txt")
    assert out.name == "x (1).txt" and out.read_text() == "src"
    assert (tmp_path / "d" / "x.txt").read_text() == "there"

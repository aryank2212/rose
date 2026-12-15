"""Tests for the 0.2 features: the pure helpers and the safety rails."""

from __future__ import annotations

import base64
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pytest

from rosekit.core.guard import Action
from rosekit.core.settings import Settings
from rosekit.core.context import Context
from rosekit.core.tools import ToolView
from rosekit.core.undo import UndoLog


# -- undo ---------------------------------------------------------------------------------
async def test_undo_runs_newest_and_reports():
    log, seen = UndoLog(), []

    async def back(v):
        seen.append(v)

    log.push("first", lambda: back(1))
    log.push("second", lambda: back(2))
    assert await log.undo() == "Undone: second."
    assert seen == [2]
    assert len(log) == 1


async def test_undo_with_nothing():
    assert "nothing" in await UndoLog().undo()


async def test_undo_of_account_change_asks_the_guard():
    log, seen = UndoLog(), []

    async def back():
        seen.append("reverted")

    class NoGuard:
        async def run(self, action: Action, fn):
            assert action.kind == "calendar_change"
            return False, None

    log.push("adding gym", back, kind="calendar_change")
    assert "left it" in await log.undo(NoGuard())
    assert seen == []
    assert len(log) == 1  # still there to undo later


async def test_undo_expires_after_an_hour():
    log = UndoLog(max_age=0.0)

    async def back():
        return None

    log.push("old", back)
    log._items[0].at -= 10  # noqa: SLF001
    assert "nothing" in await log.undo()


# -- guest tool view ----------------------------------------------------------------------
async def test_toolview_hides_everything_else():
    ctx = Context(settings=Settings.load())
    from rosekit.core.skills import SkillManager

    mgr = SkillManager(ctx)
    await mgr.load_builtin(only={"basics", "messages"})
    view = ToolView(ctx.tools, {"current_time"})
    assert view.names == [n for n in ["current_time"] if n in ctx.tools.names]
    assert view.get("send_message") is None
    assert "isn't available" in await view.call("send_message", {"to": "x", "text": "hi"})
    for name in list(mgr.skills):
        await mgr.remove(name)


# -- voice ----------------------------------------------------------------------------------
def test_normalise_lifts_quiet_speech_but_not_loud():
    from rosekit.voice.vad import normalise

    quiet = np.full(1600, 0.05, dtype=np.float32)
    assert float(np.max(normalise(quiet))) == pytest.approx(0.4)  # capped at 8x
    loud = np.full(1600, 0.95, dtype=np.float32)
    assert normalise(loud) is loud
    assert normalise(np.zeros(10, dtype=np.float32)).max() == 0


def test_correction_within_window():
    from rosekit.voice.loop import VoiceLoop

    t = [100.0]
    loop = VoiceLoop.__new__(VoiceLoop)
    loop.clock = lambda: t[0]
    loop.last_request, loop.last_request_at = "", -1e9
    assert loop.apply_correction("open chrome") == "open chrome"
    t[0] += 5
    fixed = loop.apply_correction("no, I meant Firefox")
    assert "Correction" in fixed and "open chrome" in fixed and fixed.rstrip().find("Firefox") > 0
    t[0] += 100
    assert loop.apply_correction("actually play music") == "actually play music"


def test_orb_shapes_differ_by_state():
    from rosekit.ui.notch import orb_shape

    assert orb_shape("thinking", 0)[2] == 3
    assert orb_shape("listening", 0.2)[1] > 0
    assert orb_shape("asleep", 0)[0] < orb_shape("speaking", 0.1)[0] + 0.5


# -- clipboard, expenses, plugins ----------------------------------------------------------
@pytest.mark.parametrize("text", ["Hunter2!pass", "ghp_" + "a" * 36, "", "4111 1111 1111 1111"])
def test_secrets_are_not_kept(text):
    from rosekit.skills.clipboard_history import looks_secret

    assert looks_secret(text)


def test_ordinary_text_is_kept():
    from rosekit.skills.clipboard_history import kind_of, looks_secret

    assert not looks_secret("meet at the cafe at five")
    assert kind_of("https://example.com/x") == "link"
    assert kind_of("a@b.co") == "email"
    assert kind_of("def f():\n    return 1") == "code"


def test_parse_payment():
    from rosekit.skills.expenses import category_for, parse_payment

    amount, payee = parse_payment("Rs. 249.00 debited from A/c XX12 to SWIGGY on 12-12-26")
    assert amount == 249.0 and payee.lower().startswith("swiggy")
    assert category_for(payee) == "food"
    assert parse_payment("Rs 500 credited to your account") is None
    assert parse_payment("hello") is None


def test_plugin_check_refuses_dangerous_code():
    from rosekit.skills.plugin_store import check_source

    good = "from rosekit.core.skills import Skill\nclass A(Skill):\n    name='a'\n"
    assert check_source(good) == []
    bad = good + "import subprocess\nsubprocess.run(['ls'])\n"
    assert any("subprocess" in p for p in check_source(bad))
    assert any("secrets" in p for p in check_source(good + "x = open('secrets.env')\n"))
    assert any("socket" in p for p in check_source(good + "from socket import socket\n"))
    assert check_source("not python (") and "Rose skill" in " ".join(check_source("x = 1"))


# -- gestures --------------------------------------------------------------------------------
def _hand(up: list[bool], thumb_up: bool = False) -> list[tuple[float, float]]:
    pts = [(0.5, 0.9)] + [(0.5, 0.6)] * 20
    pts[3] = (0.4, 0.5)
    pts[4] = (0.4, 0.2 if thumb_up else 0.55)
    for tip, pip, u in zip((8, 12, 16, 20), (6, 10, 14, 18), up):
        pts[pip] = (0.5, 0.5)
        pts[tip] = (0.5, 0.3 if u else 0.6)
    return pts


def test_gesture_classify():
    from rosekit.skills.gestures import classify

    assert classify(_hand([True] * 4)) == "palm"
    assert classify(_hand([False] * 4)) == "fist"
    assert classify(_hand([False] * 4, thumb_up=True)) == "thumbs_up"
    assert classify(_hand([True, True, False, False])) == "victory"
    assert classify([]) == ""


async def test_gestures_need_both_owner_switches():
    ctx = Context(settings=Settings.load())
    from rosekit.skills.gestures import Gestures

    g = Gestures(ctx)
    assert not g.allowed


# -- days, sky, files, study ---------------------------------------------------------------
def test_day_from_words():
    from rosekit.skills.daily_log import day_from_words

    sun = date(2026, 12, 13)  # a Sunday
    assert day_from_words("yesterday", sun) == date(2026, 12, 12)
    assert day_from_words("on tuesday", sun) == date(2026, 12, 8)
    assert day_from_words("3 days ago", sun) == date(2026, 12, 10)
    assert day_from_words("today", sun) == sun


def test_meteor_showers():
    from rosekit.skills.sky import shower_tonight

    assert shower_tonight(date(2026, 12, 13))[0] == "Geminids"
    name, days, _ = shower_tonight(date(2026, 12, 30))
    assert name == "Quadrantids" and days == 4
    assert shower_tonight(date(2026, 3, 1)) is None


def test_plan_moves(tmp_path: Path):
    from rosekit.skills.downloads import plan_moves

    for n in ("a.pdf", "b.PNG", "c.exe", "d.part", "e.unknown", ".hidden.pdf"):
        (tmp_path / n).write_text("x")
    (tmp_path / "Documents").mkdir()
    (tmp_path / "Documents" / "a.pdf").write_text("old")
    moves = {src.name: dst for src, dst in plan_moves(tmp_path)}
    assert set(moves) == {"a.pdf", "b.PNG", "c.exe"}
    assert moves["a.pdf"].name == "a (1).pdf"
    assert moves["b.PNG"].parent.name == "Pictures" and moves["c.exe"].parent.name == "Installers"


def test_parse_roadmap():
    from rosekit.skills.study import STARTER, parse_roadmap

    items = parse_roadmap("- [x] Done one\n- [ ] Next one\nnot a task")
    assert items == [(True, "Done one"), (False, "Next one")]
    assert len(parse_roadmap(STARTER)) > 5


def test_small_parsers():
    from rosekit.skills.codepair import extract_patch
    from rosekit.skills.github_voice import resolve_repo
    from rosekit.skills.gsoc import parse_dates
    from rosekit.skills.moods import parse_mood

    assert resolve_repo("rose", ["rose=aryank2212/rose"], "me") == "aryank2212/rose"
    assert resolve_repo("tools", [], "me") == "me/tools"
    assert parse_mood("volume=30; music=lofi") == {"volume": "30", "music": "lofi"}
    assert parse_dates(["2027-03-16=Proposals open", "bad", "2027-02-01=Orgs"])[0][1] == "Orgs"
    patch = "```diff\n--- a/x\n+++ b/x\n@@ -1 +1 @@\n-a\n+b\n```"
    assert extract_patch(patch).startswith("--- a/x")
    assert extract_patch("no patch here") == ""


def test_chess_words():
    from rosekit.skills.chess_coach import spoken_san

    assert spoken_san("Nxf3+") == "knight takes f3, check"
    assert spoken_san("O-O-O") == "castles queenside"
    assert spoken_san("e8=Q#") == "e8 promotes to queen, checkmate"


def test_spoken_move_with_chess_installed():
    chess = pytest.importorskip("chess")
    from rosekit.skills.chess_coach import parse_spoken_move

    move = parse_spoken_move(chess.Board(), "knight f three")
    assert getattr(move, "uci", lambda: move)() == "g1f3"


# -- round four -----------------------------------------------------------------------------
def test_space_fact_changes_daily():
    from rosekit.skills.space import SPACE_FACTS, fact_for_day

    a, b = fact_for_day(date(2026, 12, 13)), fact_for_day(date(2026, 12, 14))
    assert a in SPACE_FACTS and b in SPACE_FACTS and a != b


async def test_habits_flow():
    ctx = Context(settings=Settings.load())
    from rosekit.skills.habits import Habits

    h = Habits(ctx)
    assert "Tracking" in await h.add_habit("run 3 km")
    assert "Habits left today: run 3 km" in await h.habits_today()
    assert await h.habit_done("run", yesterday=True) == "Nice, run 3 km done."
    assert await h.habit_done("Run 3km") == "Nice, run 3 km done. That's 2 days in a row."
    assert await h.habits_today() == "All habits done today."
    assert "2 of 7" in await h.habits_week()


def test_calendar_parsing():
    from rosekit.skills.calendar_voice import clock, minutes_from, parse_start, split_day

    sun = date(2026, 12, 13)
    assert split_day("friday at 6pm", sun)[0] == date(2026, 12, 18)
    assert split_day("tomorrow 9am", sun)[0] == date(2026, 12, 14)
    assert split_day("on the 20th 4pm", sun)[0] == date(2026, 12, 20)
    assert split_day("on the 5th 4pm", sun)[0] == date(2027, 1, 5)
    assert split_day("sunday 10am", sun)[0] == date(2026, 12, 20)  # the next one, not today
    assert parse_start("friday at 6pm", sun) == datetime(2026, 12, 18, 18, 0)
    assert parse_start("blah", sun) is None
    assert minutes_from("for 30 minutes") == 30 and minutes_from("2 hours") == 120
    assert clock(datetime(2026, 1, 1, 18, 0)) == "6 PM" and clock(datetime(2026, 1, 1, 9, 30)) == "9:30 AM"


def test_calendar_changes_ask_first():
    from rosekit.skills.calendar_voice import CalendarVoice

    ctx = Context(settings=Settings.load())
    from rosekit.core.tools import collect

    kinds = {t.name: t.action_kind for t in collect(CalendarVoice(ctx), owner_skill="calendar")}
    assert kinds["calendar_day"] is None
    assert {kinds["calendar_add"], kinds["calendar_move"], kinds["calendar_cancel"]} == {"calendar_change"}


def test_email_sorting_and_no_sending():
    import inspect

    from rosekit.skills import email_triage
    from rosekit.skills.email_triage import reply_subject, sender_name, sort_mail

    assert sort_mail({"From": "Bank <alerts@bank.in>", "Subject": "Your OTP is 1234"}) == "codes"
    assert sort_mail({"From": "Amazon <no-reply@amazon.in>", "Subject": "Your order receipt"}) == "money"
    assert sort_mail({"From": "News <news@site.com>", "Subject": "Weekly", "List-Unsubscribe": "<x>"}) == "newsletters"
    assert sort_mail({"From": "Priya <priya@gmail.com>", "Subject": "Lunch?"}) == "people"
    assert sender_name("Priya S <priya@gmail.com>") == "Priya S"
    assert reply_subject("Re: hi") == "Re: hi" and reply_subject("hi") == "Re: hi"
    src = inspect.getsource(email_triage)
    assert "messages/send" not in src and "drafts/send" not in src


def test_snapshot_helpers(tmp_path: Path):
    from rosekit.skills.snapshots import read_mozlz4, slug

    assert slug("Rose Work!") == "rose-work"
    lz4 = pytest.importorskip("lz4.block")
    data = b'{"windows": []}'
    f = tmp_path / "s.jsonlz4"
    f.write_bytes(b"mozLz40\0" + lz4.compress(data))
    assert read_mozlz4(f) == {"windows": []}


def test_weekly_review_schedule():
    from rosekit.skills.weekly_review import next_review

    sat = datetime(2026, 12, 12, 10, 0)
    assert next_review("Sun 19:00", sat) == datetime(2026, 12, 13, 19, 0)
    sun_late = datetime(2026, 12, 13, 20, 0)
    assert next_review("Sun 19:00", sun_late) == datetime(2026, 12, 20, 19, 0)
    assert next_review("", sat) is None and next_review("Funday 9:00", sat) is None


async def test_weekly_review_builds_from_local_data(tmp_path: Path):
    import subprocess

    from rosekit.core.paths import data_dir
    from rosekit.core.textio import JsonFile
    from rosekit.skills.weekly_review import WeeklyReview

    repo = tmp_path / "code" / "proj"
    repo.mkdir(parents=True)
    run = lambda *a: subprocess.run(["git", *a], cwd=repo, capture_output=True, check=True)  # noqa: E731
    run("init", "-q")
    run("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "first commit")
    (repo / "dirty.txt").write_text("x")
    JsonFile(data_dir() / "focus_log.json", {}).save({date.today().isoformat(): 50})
    ctx = Context(settings=Settings.load())
    ctx.settings.values["review"]["code_folders"] = [str(tmp_path / "code")]
    text, spoken = WeeklyReview(ctx).build()
    assert "first commit" in text and "Uncommitted changes in proj" in text and "50m" in text
    assert "1 commits" in spoken or "commit" in spoken


def test_save_secret_keeps_other_lines(tmp_path: Path):
    from rosekit.core.google import pkce_pair, save_secret

    f = tmp_path / "secrets.env"
    f.write_text("# keep me\nGEMINI_API_KEY=abc\nGOOGLE_REFRESH_TOKEN=old\n")
    save_secret("GOOGLE_REFRESH_TOKEN", "new", f)
    save_secret("GITHUB_TOKEN", "t", f)
    assert f.read_text().splitlines() == ["# keep me", "GEMINI_API_KEY=abc", "GOOGLE_REFRESH_TOKEN=new", "GITHUB_TOKEN=t"]
    v, c = pkce_pair()
    assert len(v) >= 43 and "=" not in c and base64.urlsafe_b64decode(c + "=")

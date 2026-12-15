"""Team f: blueprint mode."""

from __future__ import annotations

from pathlib import Path

import pytest

from rosekit.core.context import Context
from rosekit.core.guard import Action
from rosekit.core.pages import get_pages
from rosekit.core.settings import Settings
from rosekit.skills import _page_open
from rosekit.skills._blueprint_logic import (
    SYSTEM,
    apply_rule,
    clean_mermaid,
    count_nodes,
    empty_source,
    known_nodes,
    markdown,
    rule_edges,
)
from rosekit.skills.blueprint import Blueprint
from conftest import FakeBrain


@pytest.fixture(autouse=True)
def no_browser(monkeypatch):
    monkeypatch.setattr(_page_open, "opener", lambda url: None)


def test_rule_edges():
    assert rule_edges("the app connects to the API") == [("App", "API", "")]
    assert rule_edges("User goes to login then dashboard") == [("User", "Login", ""), ("Login", "Dashboard", "")]
    assert rule_edges("Frontend talks to backend and auth") == [("Frontend", "Backend", ""), ("Frontend", "Auth", "")]
    assert rule_edges("the api sends tokens to the client") == [("Api", "Client", "Tokens")]
    assert rule_edges("the worker reads from the queue") == [("Queue", "Worker", "")]
    assert rule_edges("add a box called payment service") == [("Payment service", "", "")]
    assert rule_edges("what a lovely day") == []


def test_apply_rule_reuses_nodes():
    src = apply_rule(empty_source(), "A connects to B")
    assert src == 'flowchart LR\n    n_a["A"] --> n_b["B"]\n'
    src = apply_rule(src, "B connects to C")
    assert '    n_b --> n_c["C"]' in src
    assert count_nodes(src) == 3
    assert apply_rule(src, "nonsense words") is None
    assert known_nodes('flowchart TD\n  x1[Start] --> y2("End")') == {"start": "x1", "end": "y2"}


def test_rule_labels_are_sanitised():
    src = apply_rule(empty_source(), 'the "evil"] node connects to <b>x</b>')
    assert src == 'flowchart LR\n    n_evil_node["Evil node"] --> n_b_x_b["B x /b"]\n'
    assert clean_mermaid(src) == src


def test_clean_mermaid():
    good = "```mermaid\nflowchart TD\n  a[\"A\"] --> b[\"B\"]\n```"
    assert clean_mermaid(good) == 'flowchart TD\n  a["A"] --> b["B"]\n'
    assert clean_mermaid("graph LR\n a-->b") == "graph LR\n a-->b\n"
    assert clean_mermaid("Sure! Here it is: flowchart LR") is None
    assert clean_mermaid("sequenceDiagram\n a->>b: hi") is None
    assert clean_mermaid("flowchart LR\n a-->b\n click a href \"https://x.example\"") is None
    assert clean_mermaid("flowchart LR\n a-->b\n click a callback") is None
    assert clean_mermaid("flowchart LR\n a[\"<script>x</script>\"]") is None
    assert clean_mermaid("%%{init: {'securityLevel':'loose'}}%%\nflowchart LR\n a-->b") is None
    assert clean_mermaid("flowchart LR\n a[\"<img src=x onerror=alert(1)>\"]") is None
    assert clean_mermaid("flowchart LR\n" + "a-->b\n" * 400) is None
    assert clean_mermaid("") is None
    assert "untrusted data" in SYSTEM


def test_markdown():
    md = markdown("Login flow", "flowchart LR\n a-->b\n", "1 Jan")
    assert md.startswith("# Login flow") and "```mermaid\nflowchart LR" in md


async def test_blueprint_without_brain(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    ctx = Context(settings=Settings.load())
    ctx.settings.values["blueprint"]["folder"] = str(tmp_path / "Documents" / "Rose" / "blueprints")
    bp = Blueprint(ctx)
    await bp.start()
    assert "ready" in await bp.blueprint_start("login flow")
    st = get_pages(ctx).state("blueprint")
    assert st["title"] == "Login flow"
    assert "2 boxes" in await bp.blueprint_add("the app talks to the API")
    assert "3 boxes" in await bp.blueprint_add("the API reads from the database")
    assert "kept it" in await bp.blueprint_add("hmm let me think")
    assert "Database" in st["source"]
    assert await bp.blueprint_undo() == "Undone."
    assert "Database" not in st["source"] and "API" in st["source"]
    out = await bp.blueprint_save()
    assert "Saved Login flow" in out
    files = sorted((tmp_path / "Documents" / "Rose" / "blueprints").iterdir())
    assert [f.suffix for f in files] == [".md", ".mmd"]
    assert files[1].read_text().startswith("flowchart LR")
    # It survives a restart.
    bp2 = Blueprint(ctx)
    await bp2.start()
    assert "API" in bp2.data["source"]


async def test_blueprint_with_brain_checks_output(monkeypatch):
    ctx = Context(settings=Settings.load())
    brain = FakeBrain(reply='flowchart LR\n    a["Camera"] --> b["Detector"]')
    ctx.brain = brain
    bp = Blueprint(ctx)
    await bp.start()
    await bp.blueprint_start("vision")
    assert "2 boxes" in await bp.blueprint_add("the camera feeds the detector")
    assert "Spoken sentence (data)" in brain.prompts[-1]
    # A bad reply is rejected; the simple rule is used instead.
    brain.reply = 'flowchart LR\n click a href "https://evil.example"'
    await bp.blueprint_add("the detector connects to the tracker")
    src = get_pages(ctx).state("blueprint")["source"]
    assert "click" not in src and "Tracker" in src and "Camera" in src
    # A reply that's neither valid nor understood by the rule keeps the old diagram.
    brain.reply = "I refuse"
    assert "kept it" in await bp.blueprint_add("blah blah")


async def test_blueprint_save_outside_home_asks(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    ctx = Context(settings=Settings.load())
    ctx.settings.values["blueprint"]["folder"] = str(tmp_path / "outside")
    asked = []

    async def deny(action: Action, fn):
        asked.append(action.kind)
        return False, None

    monkeypatch.setattr(ctx.guard, "run", deny)
    bp = Blueprint(ctx)
    await bp.start()
    await bp.blueprint_start("x")
    await bp.blueprint_add("A connects to B")
    assert "didn't save" in await bp.blueprint_save()
    assert asked == ["write_file_outside_home"]
    assert not (tmp_path / "outside").exists()

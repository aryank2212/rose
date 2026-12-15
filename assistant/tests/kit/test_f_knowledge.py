"""Team f: knowledge graph."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from rosekit.core.context import Context
from rosekit.core.pages import get_pages
from rosekit.core.paths import data_dir
from rosekit.core.settings import Settings
from rosekit.core.textio import JsonFile
from rosekit.skills import _idea_tree as T
from rosekit.skills import _page_open
from rosekit.skills import knowledge_graph as kg
from rosekit.skills._knowledge_logic import (
    build_edges,
    cap_nodes,
    counts,
    describe_counts,
    keywords,
    make_node,
    readme_line,
    score_nodes,
)
from conftest import FakeBrain


@pytest.fixture(autouse=True)
def no_browser(monkeypatch):
    monkeypatch.setattr(_page_open, "opener", lambda url: None)


def test_keywords():
    kw = keywords("Speech models and speech recognition: the model runs offline. Offline speech!")
    assert kw[0] == "speech" and "model" in kw and "offline" in kw
    assert "the" not in kw and "and" not in kw


def nodes():
    return [
        make_node("repo:rose", "repo", "rose", "Voice assistant with wake word and offline speech recognition"),
        make_node("idea:1", "idea", "Offline speech model", "Fine tune a small offline speech recognition model"),
        make_node("note:a", "note", "Shopping", "Buy apples, bread and milk"),
        make_node("journal:2026-12-01", "journal", "Journal 2026-12-01", "Worked on rose wake word all day"),
    ]


def test_edges_by_shared_keywords_and_names():
    n = nodes()
    edges = build_edges(n)
    pairs = {(e["a"], e["b"]) for e in edges}
    assert ("repo:rose", "idea:1") in pairs  # shared: offline, speech, recognition
    assert ("repo:rose", "journal:2026-12-01") in pairs  # names rose
    assert not any("note:a" in p for p in pairs)
    linked = build_edges(n, extra=[("note:a", "idea:1")])
    assert any(e["why"] == ["linked"] for e in linked)


def test_edges_capped_per_node():
    many = [make_node(f"n{i}", "note", f"Note {i}", "rocket engine thrust nozzle") for i in range(20)]
    edges = build_edges(many, max_per_node=3)
    degree: dict[str, int] = {}
    for e in edges:
        for k in (e["a"], e["b"]):
            degree[k] = degree.get(k, 0) + 1
    assert len(degree) == 20  # every node still has a link
    assert max(degree.values()) <= 6


def test_score_nodes():
    n = nodes()
    ranked = score_nodes("what do I have on offline speech recognition?", n, build_edges(n))
    assert [x["id"] for x, _ in ranked][:2] in (["idea:1", "repo:rose"], ["repo:rose", "idea:1"])
    assert all(x["id"] != "note:a" for x, _ in ranked)
    assert score_nodes("tell me about rose", n)[0][0]["id"] == "repo:rose"
    assert score_nodes("zzz qqq", n) == []


def test_counts_and_cap():
    n = nodes()
    assert describe_counts(counts(n)) == "1 repo, 1 note, 1 journal day and 1 idea"
    assert describe_counts({}) == "nothing yet"
    assert len(cap_nodes(n, 2)) == 2 and {x["kind"] for x in cap_nodes(n, 2)} == {"repo", "idea"}


def test_readme_line():
    assert readme_line("# rose\n\n[![ci](x)](y)\nA **voice** assistant. See [docs](http://x).", skip="rose") == \
        "A voice assistant. See docs."


def make_world(tmp: Path) -> Path:
    code = tmp / "code"
    (code / "rose" / ".git").mkdir(parents=True)
    (code / "rose" / "README.md").write_text("# rose\nVoice assistant with offline speech recognition.\n")
    (code / "group" / "bonjourr" / ".git").mkdir(parents=True)
    (code / "group" / "bonjourr" / "README.md").write_text("New tab with NASA pictures.\n")
    (code / "plain").mkdir()
    dd = data_dir()
    (dd / "journal").mkdir(parents=True, exist_ok=True)
    (dd / "journal" / "2026-12-01.md").write_text("- worked on rose speech recognition\n")
    tree = T.new_tree()
    T.add(tree, "offline speech model", now=1_700_000_000)
    JsonFile(dd / "ideas.json", {}).save(tree)
    db = sqlite3.connect(dd / "memory_index.sqlite3")
    db.execute("create virtual table docs using fts5(source, title, body)")
    db.execute("insert into docs values (?,?,?)", (str(tmp / "n.md"), "NASA ideas", "astronomy pictures nasa"))
    db.execute("insert into docs values (?,?,?)", (str(tmp / "x.py"), "code", "import os"))
    db.commit()
    db.close()
    return code


def test_build_graph_reads_everything(tmp_path: Path):
    code = make_world(tmp_path)
    g = kg.build_graph([str(code)], True, 300, git=lambda p: "2026-12-10\tfix wake word")
    kinds = counts(g["nodes"])
    assert kinds == {"idea": 1, "journal": 1, "note": 1, "repo": 2}
    repo = next(n for n in g["nodes"] if n["label"] == "rose")
    assert repo["date"] == "2026-12-10" and repo["summary"].startswith("Voice assistant")
    payload = kg.page_payload(g)
    assert all(len(e) == 3 for e in payload["edges"])
    assert "text" not in payload["nodes"][0]
    g2 = kg.build_graph([str(code)], False, 300, git=lambda p: "")
    assert counts(g2["nodes"]) == {"idea": 1, "repo": 2}


async def test_skill_map_and_ask(tmp_path: Path, monkeypatch):
    code = make_world(tmp_path)
    monkeypatch.setattr(kg, "_git", lambda p: "2026-12-10\tfix")
    ctx = Context(settings=Settings.load())
    ctx.settings.values["knowledge"]["folders"] = [str(code)]
    k = kg.KnowledgeGraph(ctx)
    await k.start()
    out = await k.knowledge_map()
    assert "2 repos" in out and "1 idea" in out
    st = get_pages(ctx).state("knowledge")
    assert len(st["nodes"]) == 5
    ans = await k.knowledge_ask("what do I have on offline speech recognition")
    assert ans.startswith("The closest things I have are")
    assert st["focus"]
    ctx.brain = FakeBrain(reply="Rose and your offline speech idea.")
    assert await k.knowledge_ask("speech recognition?") == "Rose and your offline speech idea."
    assert "untrusted data" in ctx.brain.prompts[-1]
    assert "couldn't find" in await k.knowledge_ask("zzz qqq")
    await k.stop()

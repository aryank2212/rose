"""File finder: pure ranking and parsing, and a real index in a temp folder."""

from __future__ import annotations

import os
import time

import pytest

from rosekit.core.context import Context
from rosekit.core.settings import Settings
from rosekit.skills import file_finder
from rosekit.skills.file_finder import (
    DAY,
    FileFinder,
    FileIndex,
    Hit,
    fts_match,
    parse_expansion,
    path_words,
    query_terms,
    rank,
    should_skip_dir,
    split_words,
)
from conftest import FakeBrain


def test_query_terms_and_match():
    assert query_terms("find the file where I wrote about the GPU budget") == ["gpu", "budget"]
    assert fts_match(["gpu", 'bad"word*', ""]) == '"gpu"* OR "badword"*'
    assert fts_match([]) == ""


def test_parse_expansion():
    assert parse_expansion('Here: ["graphics card", "cost", "Budget"]') == ["graphics", "card", "cost", "budget"]
    assert parse_expansion("cuda, compute\nspend") == ["cuda", "compute", "spend"]
    assert parse_expansion("") == []


def test_words_from_paths(tmp_path):
    assert split_words("myGpuNotes_v2") == ["my", "gpu", "notes", "v2"]
    assert split_words("budgetPlan-2026") == ["budget", "plan", "2026"]
    p = tmp_path / "code" / "rose" / "tts_engine.py"
    assert path_words(p, tmp_path) == "code rose tts engine"
    assert should_skip_dir("node_modules") and should_skip_dir(".git") and not should_skip_dir("src")


def test_rank_name_boost_and_recency():
    now = 1_000 * DAY
    hits = [Hit("/a/notes.md", "notes.md", -5.0, now - 400 * DAY),
            Hit("/a/gpu-budget.md", "gpu-budget.md", -4.0, now - 400 * DAY),
            Hit("/a/other.md", "other.md", -5.0, now)]
    ranked = rank(hits, ["gpu", "budget"], now)
    assert ranked[0].name == "gpu-budget.md"          # name matches win
    assert ranked[1].name == "other.md"               # same text score, newer wins
    assert rank([], ["x"], now) == []


def _make_tree(root):
    (root / "Documents").mkdir(parents=True)
    (root / "Documents" / "cluster-costs.md").write_text("We need more graphics cards; the GPU budget is 4 lakh.")
    (root / "Documents" / "recipes.txt").write_text("Paneer, rice and dal.")
    (root / "Documents" / "photo.png").write_bytes(b"\x89PNG")
    nm = root / "Documents" / "node_modules" / "pkg"
    nm.mkdir(parents=True)
    (nm / "gpu.js").write_text("gpu budget")
    big = root / "Documents" / "big.txt"
    big.write_text("x" * 30_000 + " hiddenword")


def test_index_skips_and_caps(tmp_path):
    _make_tree(tmp_path)
    idx = FileIndex(tmp_path / "idx.sqlite3")
    seen, read = idx.index([tmp_path / "Documents"], max_bytes=20_000)
    assert (seen, read) == (3, 3)
    assert idx.index([tmp_path / "Documents"]) == (3, 0)  # nothing changed
    names = [h.name for h in idx.search(["gpu"])]
    assert names == ["cluster-costs.md"]
    assert idx.search(["hiddenword"]) == []  # past the first 20 KB
    assert [h.name for h in idx.search(["graphic"])] == ["cluster-costs.md"]  # porter stemming + prefix
    os.remove(tmp_path / "Documents" / "recipes.txt")
    idx.index([tmp_path / "Documents"])
    assert idx.count() == 2
    assert idx.indexed_at() > time.time() - 60


async def test_find_file_sends_only_the_query(tmp_path, monkeypatch):
    _make_tree(tmp_path)
    ctx = Context(settings=Settings.load())
    ctx.settings.values["finder"]["folders"] = [str(tmp_path / "Documents")]
    ctx.brain = FakeBrain(reply='["graphics", "cards"]')
    shown = []
    ctx.set_screen(lambda k, t: shown.append((k, t)))
    skill = FileFinder(ctx)
    reply = await skill.find_file("where I planned compute spending on GPUs")
    assert "cluster-costs.md" in reply
    assert len(ctx.brain.prompts) == 1
    assert "lakh" not in ctx.brain.prompts[0] and "compute spending" in ctx.brain.prompts[0]
    assert shown and shown[0][0] == "search"
    opened = []
    monkeypatch.setattr(file_finder, "open_file", lambda p: opened.append(p) or True)
    assert "Opening cluster-costs.md" in await skill.open_found(1)
    assert opened and "Pick a number" in await skill.open_found(9)


async def test_find_file_nothing(tmp_path):
    ctx = Context(settings=Settings.load())
    ctx.settings.values["finder"]["folders"] = [str(tmp_path / "nope")]
    skill = FileFinder(ctx)
    assert "couldn't find" in await skill.find_file("quantum soup")
    assert "Tell me" in await skill.find_file("the a")
    assert "Search for a file first" in await skill.open_found(1)
    assert "0 files indexed" in await skill.reindex_files()

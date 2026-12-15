"""Pure tree operations for the idea board (a mind map), plus a radial layout.

The tree is a plain dict that saves as JSON::

    {"nodes": {"root": {"text": "Ideas", "parent": None, "at": 0}, "n1": {...}},
     "links": [["n1", "n4"]], "next": 2}
"""

from __future__ import annotations

import difflib
import math
import re
import time
from typing import Any

Tree = dict[str, Any]
ROOT = "root"


def new_tree(title: str = "Ideas") -> Tree:
    return {"nodes": {ROOT: {"text": title, "parent": None, "at": 0}}, "links": [], "next": 1}


def valid(tree: Any) -> bool:
    return isinstance(tree, dict) and isinstance(tree.get("nodes"), dict) and ROOT in tree["nodes"]


def clean_text(text: str) -> str:
    t = re.sub(r"\s+", " ", str(text or "")).strip(" .,!?;:\"'")
    return t[:1].upper() + t[1:120] if t else ""


def _key(text: str) -> str:
    t = re.sub(r"[^a-z0-9 ]+", " ", text.lower())
    t = re.sub(r"^(the|a|an|my|idea|ideas)\s+", "", t.strip())
    return re.sub(r"\s+", " ", t).strip()


def children(tree: Tree, nid: str) -> list[str]:
    kids = [k for k, v in tree["nodes"].items() if v.get("parent") == nid]
    return sorted(kids, key=lambda k: (tree["nodes"][k].get("at", 0), k))


def depth(tree: Tree, nid: str) -> int:
    d, cur = 0, tree["nodes"][nid].get("parent")
    while cur is not None and d < 1000:
        d += 1
        cur = tree["nodes"].get(cur, {}).get("parent")
    return d


def find(tree: Tree, name: str, cutoff: float = 0.6, include_root: bool = True) -> str | None:
    """Best node id for a spoken name: exact, then whole-word containment, then fuzzy (difflib)."""
    want = _key(name)
    if not want:
        return None
    ids = [k for k in tree["nodes"] if include_root or k != ROOT]
    keys = {k: _key(tree["nodes"][k]["text"]) for k in ids}
    exact = [k for k in ids if keys[k] == want]
    if exact:
        return exact[0]
    contain = [k for k in ids if keys[k] and (re.search(rf"\b{re.escape(want)}\b", keys[k])
                                               or re.search(rf"\b{re.escape(keys[k])}\b", want))]
    if contain:
        return min(contain, key=lambda k: abs(len(keys[k]) - len(want)))
    by_key: dict[str, str] = {}
    for k in ids:
        by_key.setdefault(keys[k], k)
    close = difflib.get_close_matches(want, list(by_key), n=1, cutoff=cutoff)
    return by_key[close[0]] if close else None


def _new_id(tree: Tree) -> str:
    n = int(tree.get("next", 1))
    while f"n{n}" in tree["nodes"]:
        n += 1
    tree["next"] = n + 1
    return f"n{n}"


def add(tree: Tree, idea: str, under: str = "", now: float | None = None) -> dict[str, Any]:
    """Add an idea. Returns {"id", "parent", "parent_text", "new_parent", "duplicate"}."""
    text = clean_text(idea)
    if not text:
        raise ValueError("empty idea")
    now = time.time() if now is None else now
    parent, new_parent = ROOT, False
    if under and under.strip():
        found = find(tree, under)
        if found is None:
            parent = _new_id(tree)
            tree["nodes"][parent] = {"text": clean_text(under), "parent": ROOT, "at": now}
            new_parent = True
        else:
            parent = found
    for k in children(tree, parent):
        if _key(tree["nodes"][k]["text"]) == _key(text):
            return {"id": k, "parent": parent, "parent_text": tree["nodes"][parent]["text"],
                    "new_parent": new_parent, "duplicate": True}
    nid = _new_id(tree)
    tree["nodes"][nid] = {"text": text, "parent": parent, "at": now}
    return {"id": nid, "parent": parent, "parent_text": tree["nodes"][parent]["text"],
            "new_parent": new_parent, "duplicate": False}


def subtree(tree: Tree, nid: str) -> list[str]:
    out, stack = [], [nid]
    while stack:
        cur = stack.pop()
        out.append(cur)
        stack.extend(children(tree, cur))
    return out


def _squash(text: str) -> str:
    return text.replace(" ", "")


def removal_target(tree: Tree, name: str, near: float = 0.9) -> tuple[str, bool] | None:
    """The idea a removal may touch: (id, exact). Exact means the same name ignoring case,
    spaces and punctuation; otherwise only a near-exact name (difflib ratio >= ``near``)
    counts. Containment and loose fuzzy matches never pick a node to delete."""
    want = _key(name)
    if not want:
        return None
    wants = {_squash(want), _squash(re.sub(r"\s+ideas?$", "", want))} - {""}
    ids = [k for k in tree["nodes"] if k != ROOT]
    keys = {k: _key(tree["nodes"][k]["text"]) for k in ids}
    for k in ids:
        if _squash(keys[k]) in wants:
            return k, True
    best, score = None, 0.0
    for k in ids:
        for w in wants:
            r = difflib.SequenceMatcher(None, w, _squash(keys[k])).ratio()
            if r > score:
                best, score = k, r
    return (best, False) if best is not None and score >= near else None


def remove_id(tree: Tree, nid: str) -> tuple[str, int, dict[str, Any]]:
    """Remove a node and everything under it. Returns (text, count, removed) where
    ``removed`` holds the nodes and links taken out, for restore()."""
    gone = set(subtree(tree, nid))
    text = tree["nodes"][nid]["text"]
    removed: dict[str, Any] = {"root": nid, "nodes": {k: dict(tree["nodes"][k]) for k in gone},
                               "links": [list(l) for l in tree.get("links", []) if l[0] in gone or l[1] in gone]}
    for k in gone:
        tree["nodes"].pop(k, None)
    tree["links"] = [l for l in tree.get("links", []) if l[0] not in gone and l[1] not in gone]
    return text, len(gone), removed


def restore(tree: Tree, removed: dict[str, Any]) -> int:
    """Put back what remove_id took out, keeping anything added since. Returns the count."""
    nodes = removed.get("nodes", {})
    for k, v in nodes.items():
        tree["nodes"].setdefault(k, dict(v))
    top = tree["nodes"].get(removed.get("root", ""))
    if top is not None and top.get("parent") not in tree["nodes"]:
        top["parent"] = ROOT  # its old parent went away meanwhile
    links = tree.setdefault("links", [])
    for l in removed.get("links", []):
        if l[0] in tree["nodes"] and l[1] in tree["nodes"] and sorted(l) not in [sorted(x) for x in links]:
            links.append(list(l))
    return len(nodes)


def remove(tree: Tree, name: str) -> tuple[str, int] | None:
    """Remove the idea with this exact (or near-exact) name and everything under it.

    A near-exact name that has ideas under it is not removed (None), so a slip of the
    tongue can't delete a whole branch. Returns (text, count) or None."""
    target = removal_target(tree, name)
    if target is None:
        return None
    nid, exact = target
    if not exact and children(tree, nid):
        return None
    text, count, _ = remove_id(tree, nid)
    return text, count


def link(tree: Tree, a: str, b: str) -> tuple[str, str] | None:
    """Link two ideas across branches. Returns their texts, or None when either isn't found."""
    ia, ib = find(tree, a), find(tree, b)
    if ia is None or ib is None or ia == ib:
        return None
    pair = sorted([ia, ib])
    if pair not in [sorted(l) for l in tree.setdefault("links", [])]:
        tree["links"].append(pair)
    return tree["nodes"][ia]["text"], tree["nodes"][ib]["text"]


def size(tree: Tree) -> int:
    return len(tree["nodes"]) - 1


def _leaves(tree: Tree, nid: str, memo: dict[str, int]) -> int:
    if nid not in memo:
        kids = children(tree, nid)
        memo[nid] = sum(_leaves(tree, k, memo) for k in kids) if kids else 1
    return memo[nid]


def radial_layout(tree: Tree, ring: float = 160.0) -> dict[str, Any]:
    """Positions for a radial mind map: root in the middle, each level on a ring,
    each branch given an angle range in proportion to its leaves."""
    memo: dict[str, int] = {}
    nodes: list[dict[str, Any]] = []
    edges: list[list[str]] = []

    def place(nid: str, lo: float, hi: float, d: int, branch: int) -> None:
        mid = (lo + hi) / 2
        r = 0.0 if d == 0 else ring * d
        nodes.append({"id": nid, "text": tree["nodes"][nid]["text"], "x": round(r * math.cos(mid), 1),
                      "y": round(r * math.sin(mid), 1), "depth": d, "branch": branch})
        kids = children(tree, nid)
        total = sum(_leaves(tree, k, memo) for k in kids) or 1
        start = lo
        for i, k in enumerate(kids):
            span = (hi - lo) * _leaves(tree, k, memo) / total
            edges.append([nid, k])
            place(k, start, start + span, d + 1, i if d == 0 else branch)
            start += span

    place(ROOT, -math.pi / 2, 3 * math.pi / 2, 0, -1)
    ids = {n["id"] for n in nodes}
    links = [l for l in tree.get("links", []) if l[0] in ids and l[1] in ids]
    return {"nodes": nodes, "edges": edges, "links": links}


def outline(tree: Tree, limit: int = 40) -> list[str]:
    """Indented lines, for a text view or the knowledge graph."""
    out: list[str] = []

    def walk(nid: str, d: int) -> None:
        if len(out) >= limit:
            return
        if nid != ROOT:
            out.append("  " * (d - 1) + "- " + tree["nodes"][nid]["text"])
        for k in children(tree, nid):
            walk(k, d + 1)

    walk(ROOT, 0)
    return out

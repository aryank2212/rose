"""Pure helpers for the knowledge graph: keywords, edges by keyword
co-occurrence and name mentions, and a scorer that finds the items most
related to a question."""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

STOP = set("""
about above after again against all also always among and another any anything are around because been before
being below between both but can cannot could did does doing done down during each either else even ever every
few for from further get gets getting going gone got had has have having her here hers him his how however
into its it's itself just keep kept know last later least less let like made make makes making many may maybe
might more most much must need needs never new next nice none nor not note notes nothing now off often old once
one only onto other others our ours out over own per put quite rather really same see seem seems she should
since some something still such sure take than that the their theirs them then there these they thing things
think this those though through thus till today together too took toward under until upon use used uses using
very want was way week well went were what whatever when where whether which while who whom whose why will with
within without work worked working would yes yet you your yours day days time times good great lot lots
readme project projects file files http https www com org html md
monday tuesday wednesday thursday friday saturday sunday january february march april june july august
september october november december
""".split())

KIND_WORDS = {"repo": "repos", "note": "notes", "idea": "ideas", "meeting": "meetings", "journal": "journal days"}


def tokens(text: str) -> list[str]:
    out = []
    for w in re.findall(r"[a-z][a-z0-9+#]{2,}", text.lower()):
        if len(w) > 4 and w.endswith("ies"):
            w = w[:-3] + "y"
        elif len(w) > 4 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        if len(w) >= 4 and w not in STOP:
            out.append(w)
    return out


def keywords(text: str, top: int = 12) -> list[str]:
    counts = Counter(tokens(text))
    return [w for w, _ in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:top]]


def make_node(nid: str, kind: str, label: str, text: str = "", date: str = "", top: int = 12) -> dict[str, Any]:
    label = re.sub(r"\s+", " ", label).strip()[:80] or nid
    body = re.sub(r"\s+", " ", text).strip()[:4000]
    kw = keywords(f"{label} {label} {body}", top)
    return {"id": nid, "kind": kind, "label": label, "text": body, "date": date, "kw": kw}


def _name_key(label: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", label.lower()).strip()


def build_edges(nodes: list[dict[str, Any]], min_shared: int = 2, max_per_node: int = 6,
                extra: list[tuple[str, str]] | None = None) -> list[dict[str, Any]]:
    """Edges between nodes that share keywords or name each other.

    Weight: shared keywords, plus 3 when one node's name appears in the other's
    text, plus 5 for explicit links (an idea under another, an idea link)."""
    by_id = {n["id"]: n for n in nodes}
    kw = {n["id"]: set(n.get("kw", [])) for n in nodes}
    names = {n["id"]: _name_key(n["label"]) for n in nodes}
    hay = {n["id"]: " " + _name_key(n["label"] + " " + n.get("text", "")) + " " for n in nodes}
    found: dict[tuple[str, str], dict[str, Any]] = {}
    ids = [n["id"] for n in nodes]
    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            shared = kw[a] & kw[b]
            w = len(shared) if len(shared) >= min_shared else 0
            why = sorted(shared)[:4] if w else []
            for x, y in ((a, b), (b, a)):
                nm = names[x]
                if len(nm) >= 4 and f" {nm} " in hay[y] and nm not in STOP:
                    w += 3
                    why = why or [by_id[x]["label"]]
                    break
            if w:
                found[(a, b)] = {"a": a, "b": b, "w": w, "why": why}
    for a, b in extra or []:
        if a in by_id and b in by_id and a != b:
            key = (a, b) if ids.index(a) < ids.index(b) else (b, a)
            e = found.setdefault(key, {"a": key[0], "b": key[1], "w": 0, "why": ["linked"]})
            e["w"] += 5
    # Keep each node's strongest few, so the map stays readable.
    ranked = sorted(found.values(), key=lambda e: (-e["w"], e["a"], e["b"]))
    per: Counter[str] = Counter()
    kept = []
    for e in ranked:
        roomy = per[e["a"]] < max_per_node and per[e["b"]] < max_per_node
        lonely = (per[e["a"]] == 0 or per[e["b"]] == 0) and max(per[e["a"]], per[e["b"]]) < 2 * max_per_node
        if roomy or lonely or "linked" in e["why"]:
            kept.append(e)
            per[e["a"]] += 1
            per[e["b"]] += 1
    return kept


def score_nodes(question: str, nodes: list[dict[str, Any]], edges: list[dict[str, Any]] | None = None,
                top: int = 6) -> list[tuple[dict[str, Any], float]]:
    """The nodes most related to a question, best first."""
    q = set(tokens(question))
    qkey = " " + _name_key(question) + " "
    if not q and not qkey.strip():
        return []
    scores: dict[str, float] = {}
    for n in nodes:
        kw = set(n.get("kw", []))
        text_tokens = set(tokens(n["label"] + " " + n.get("text", "")[:1500]))
        s = 2.0 * len(q & kw) + 0.5 * len(q & (text_tokens - kw))
        nm = _name_key(n["label"])
        if len(nm) >= 3 and f" {nm} " in qkey:
            s += 6.0
        if s:
            scores[n["id"]] = s
    # A little credit for being next to strong matches.
    bonus: Counter[str] = Counter()
    for e in edges or []:
        for x, y in ((e["a"], e["b"]), (e["b"], e["a"])):
            if scores.get(x, 0) >= 4:
                bonus[y] += min(1.5, 0.25 * e["w"])
    for k, v in bonus.items():
        if k in scores:
            scores[k] += v
    by_id = {n["id"]: n for n in nodes}
    ranked = sorted(scores.items(), key=lambda kv: (-kv[1], by_id[kv[0]]["label"]))
    return [(by_id[k], round(v, 2)) for k, v in ranked[:top]]


def counts(nodes: list[dict[str, Any]]) -> dict[str, int]:
    return dict(Counter(n["kind"] for n in nodes))


def describe_counts(c: dict[str, int]) -> str:
    parts = []
    for kind in ("repo", "note", "journal", "meeting", "idea"):
        if c.get(kind):
            n = c[kind]
            word = KIND_WORDS[kind] if n != 1 else {"journal": "journal day"}.get(kind, kind)
            parts.append(f"{n} {word}")
    if not parts:
        return "nothing yet"
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]


def cap_nodes(nodes: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    """Keep at most ``limit`` nodes: all repos and ideas first, then the newest notes."""
    if len(nodes) <= limit:
        return nodes
    first = [n for n in nodes if n["kind"] in ("repo", "idea")]
    rest = sorted((n for n in nodes if n["kind"] not in ("repo", "idea")), key=lambda n: n.get("date", ""),
                  reverse=True)
    return (first + rest)[:limit]


def context_block(items: list[dict[str, Any]], per_item: int = 600) -> str:
    lines = []
    for n in items:
        when = f" ({n['date']})" if n.get("date") else ""
        lines.append(f"[{n['kind']}] {n['label']}{when}: {n.get('text', '')[:per_item]}")
    return "\n".join(lines)


def readme_line(text: str, skip: str = "") -> str:
    """The first useful line of a README: skips badges, HTML, blank lines and a bare title equal to ``skip``."""
    for raw in text.splitlines():
        ln = raw.strip()
        if not ln or ln.startswith(("<", "[![", "![", "---", "===", "```")):
            continue
        ln = re.sub(r"^#+\s*", "", ln)
        ln = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", ln)
        ln = re.sub(r"[*_`]", "", ln).strip()
        if ln and _name_key(ln) != _name_key(skip):
            return ln[:200]
    return ""

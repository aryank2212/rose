"""Projects and their tasks, by voice: "start a project RedClove launch", "add 'pricing page' to RedClove launch, due
Friday", "break pricing page into design, copy, build", "pricing page copy is done", "how far is RedClove launch?".

A project has tasks; a task can have steps (subtasks), a due date and a status (todo, doing, done). Progress counts the
steps. Due and overdue tasks go into the morning briefing. The quick to-do list (memory.py) stays as it is, for
one-off things. In ~/.local/share/rose/projects.json.
"""
import datetime
import json
import os
import re
import threading
import time
from pathlib import Path

import config

PATH = Path(os.environ.get("ROSE_PROJECTS") or config.DATA_DIR / "projects.json")
STATUSES = ("todo", "doing", "done")
_lock = threading.Lock()


def _load() -> dict:
    try:
        d = json.loads(PATH.read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(d: dict):
    PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1))
    tmp.replace(PATH)


def _key(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s-]", "", (s or "").lower())).strip()[:60]


def _clean(s: str, n: int = 120) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()[:n]


def parse_due(text: str, today: datetime.date | None = None) -> str:
    """'friday', 'tomorrow', 'in 3 days', '2026-12-02', '5 dec' -> YYYY-MM-DD; '' if none or unknown."""
    today = today or datetime.date.today()
    t = (text or "").strip().lower()
    if not t:
        return ""
    if t in ("today", "aaj"):
        return today.isoformat()
    if t in ("tomorrow", "kal"):
        return (today + datetime.timedelta(days=1)).isoformat()
    m = re.fullmatch(r"in (\d+) (day|days|week|weeks)", t)
    if m:
        n = int(m.group(1)) * (7 if m.group(2).startswith("week") else 1)
        return (today + datetime.timedelta(days=n)).isoformat()
    days = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
    w = t.replace("next ", "").replace("this ", "")
    for i, d in enumerate(days):
        if w in (d, d[:3]):
            ahead = (i - today.weekday()) % 7 or 7
            return (today + datetime.timedelta(days=ahead + (7 if t.startswith("next ") and ahead < 7 else 0))).isoformat()
    try:
        return datetime.date.fromisoformat(t).isoformat()
    except ValueError:
        pass
    for fmt in ("%d %b", "%d %B", "%b %d", "%B %d"):
        try:
            d = datetime.datetime.strptime(t, fmt).date().replace(year=today.year)
            return (d if d >= today else d.replace(year=today.year + 1)).isoformat()
        except ValueError:
            continue
    return ""


def _find_project(d: dict, name: str) -> str | None:
    k = _key(name)
    if k in d:
        return k
    hits = [x for x in d if k and (k in x or x in k)]
    return hits[0] if len(hits) == 1 else None


def _find_task(p: dict, text: str):
    """(task, step or None) matching the words: a task's title, or one of its steps."""
    k = _key(text)
    for t in p["tasks"]:
        if _key(t["title"]) == k:
            return t, None
    for t in p["tasks"]:
        for s in t["steps"]:
            if _key(s["title"]) == k or _key(f"{t['title']} {s['title']}") == k:
                return t, s
    hits = [(t, None) for t in p["tasks"] if k and k in _key(t["title"])]
    hits += [(t, s) for t in p["tasks"] for s in t["steps"] if k and k in _key(s["title"])]
    return hits[0] if len(hits) == 1 else (None, None)


def project(name: str, goal: str = "") -> str:
    name = _clean(name, 60)
    if not _key(name):
        return "error: what's the project called?"
    with _lock:
        d = _load()
        k = _key(name)
        new = k not in d
        d.setdefault(k, {"name": name, "goal": "", "tasks": [], "made": time.time(), "done": False})
        if goal:
            d[k]["goal"] = _clean(goal, 200)
        _save(d)
    return f"{'Started' if new else 'Updated'} the project \"{name}\"."


def add_task(proj: str, title: str, due: str = "", steps: str = "") -> str:
    title = _clean(title)
    if not title:
        return "error: what's the task?"
    with _lock:
        d = _load()
        k = _find_project(d, proj)
        if not k:
            return f"error: no project called {proj}" + (f"; projects: {', '.join(v['name'] for v in d.values())}" if d else "")
        p = d[k]
        when = parse_due(due)
        if due and not when:
            return f"error: I didn't get the date \"{due}\" (say like friday, tomorrow, in 3 days or 2 Dec)"
        t = next((x for x in p["tasks"] if _key(x["title"]) == _key(title)), None)
        if t is None:
            t = {"title": title, "due": when, "status": "todo", "steps": [], "made": time.time()}
            p["tasks"].append(t)
        elif when:
            t["due"] = when
        for s in [x.strip() for x in re.split(r"[,;\n]| and then | then ", steps or "") if x.strip()]:
            if not any(_key(y["title"]) == _key(s) for y in t["steps"]):
                t["steps"].append({"title": _clean(s), "done": False})
        _save(d)
    return f"Added \"{title}\" to {p['name']}" + (f", due {_nice(when)}" if when else "") + \
        (f", in {len(t['steps'])} steps" if t["steps"] else "") + "."


def _nice(day: str) -> str:
    try:
        return datetime.date.fromisoformat(day).strftime("%a %d %b")
    except ValueError:
        return day


def set_status(proj: str, text: str, status: str = "done") -> str:
    if status not in STATUSES:
        return f"error: status is one of {', '.join(STATUSES)}"
    with _lock:
        d = _load()
        k = _find_project(d, proj) if proj else None
        projects = [k] if k else list(d)
        for pk in projects:
            t, s = _find_task(d[pk], text)
            if t is None:
                continue
            if s is not None:
                s["done"] = status == "done"
                if t["steps"] and all(x["done"] for x in t["steps"]):
                    t["status"] = "done"
                elif t["status"] == "todo":
                    t["status"] = "doing"
                what = f"step \"{s['title']}\" of {t['title']}"
            else:
                t["status"] = status
                if status == "done":
                    for x in t["steps"]:
                        x["done"] = True
                what = f"\"{t['title']}\""
            _save(d)
            return f"Marked {what} {status} in {d[pk]['name']}. " + _progress_line(d[pk])
    return f"error: no task or step called \"{text}\"" + (f" in {proj}" if proj else "")


def _progress(p: dict) -> tuple[int, int]:
    done = total = 0
    for t in p["tasks"]:
        if t["steps"]:
            total += len(t["steps"])
            done += sum(1 for s in t["steps"] if s["done"])
        else:
            total += 1
            done += t["status"] == "done"
    return done, total


def _progress_line(p: dict) -> str:
    done, total = _progress(p)
    return f"{p['name']}: {done}/{total} done ({round(100 * done / total) if total else 0}%)."


def show(proj: str = "") -> str:
    d = _load()
    if not d:
        return "No projects yet. Say \"start a project …\"."
    if not proj:
        return "Projects: " + " ".join(_progress_line(p) for p in d.values() if not p.get("done"))
    k = _find_project(d, proj)
    if not k:
        return f"error: no project called {proj}"
    p = d[k]
    rows = []
    for t in p["tasks"]:
        steps = (" [" + ", ".join(("✓ " if s["done"] else "") + s["title"] for s in t["steps"]) + "]") if t["steps"] else ""
        rows.append(f"{t['title']} ({t['status']}{', due ' + _nice(t['due']) if t['due'] else ''}){steps}")
    nxt = next((t for t in p["tasks"] if t["status"] != "done"), None)
    return (_progress_line(p) + (f" Goal: {p['goal']}." if p["goal"] else "") + " Tasks: " + ("; ".join(rows) or "none")
            + (f". Next: {nxt['title']}." if nxt else ". All done."))


def remove(proj: str, task: str = "") -> str:
    with _lock:
        d = _load()
        k = _find_project(d, proj)
        if not k:
            return f"error: no project called {proj}"
        if not task:
            d[k]["done"] = True                              # archived, not lost
            _save(d)
            return f"Closed the project \"{d[k]['name']}\"."
        t, s = _find_task(d[k], task)
        if t is None:
            return f"error: no task called {task} in {d[k]['name']}"
        if s is not None:
            t["steps"].remove(s)
        else:
            d[k]["tasks"].remove(t)
        _save(d)
    return f"Removed \"{(s or t)['title']}\" from {d[k]['name']}."


def due(today: datetime.date | None = None) -> list[str]:
    """Open tasks due today or overdue, for the morning briefing."""
    today = (today or datetime.date.today()).isoformat()
    out = []
    for p in _load().values():
        if p.get("done"):
            continue
        for t in p["tasks"]:
            if t["status"] != "done" and t["due"] and t["due"] <= today:
                out.append(f"{t['title']} ({p['name']}" + (", overdue" if t["due"] < today else "") + ")")
    return out

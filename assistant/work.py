"""RedClove and his work: leads, the money tally, a GitHub digest, meeting action items, portfolio drafts, events.
In ~/.local/share/rose/work.json (mode 600). Portfolio drafts go to ~/Documents/ROSE/portfolio-drafts.md for him to
edit and publish himself; ROSE never publishes or pays anything.

- Leads: people who might become clients (added by him, or noticed: a message asking about a website, automation, a
  quote), with a status; pitches are drafted in his tone and shown to him.
- Money: "Arjun paid 2k for hosting" -> a shared tally: in, out, who put in what, and the way to the first ₹5-10k.
- GitHub (gh, read only): new stars, open issues, failed CI on default branches, pull requests waiting on him; a line
  in the morning briefing.
- Meetings: a call's transcript -> decisions and his action items, which go on his to-do list.
- Events: hackathons, GDG meetups and fests near Delhi, looked up on Saturday mornings; deadlines to his calendar
  only on his yes.
- What moved: the week's leads, money and repos, for the weekly review.
"""
import asyncio
import datetime
import json
import logging
import os
import re
import subprocess
import threading
import time
from pathlib import Path

import config

log = logging.getLogger("rose.work")
PATH = Path(os.environ.get("ROSE_WORK") or config.DATA_DIR / "work.json")
DRAFTS = Path(os.environ.get("ROSE_PORTFOLIO") or Path.home() / "Documents/ROSE/portfolio-drafts.md")
GOALS = (5000, 10000, 50000)
STATUSES = ("new", "talking", "proposal", "won", "lost")
LEAD_WORDS = re.compile(r"\b(website|web ?site|landing page|app (?:for|banana)|automation|automate|chatbot|bot for|"
                        r"quote|pricing|how much (?:for|will|would)|charges?|budget|freelanc\w*|project for|"
                        r"can you (?:make|build)|need (?:a|an) (?:site|app|website|developer)|kitna (?:lega|loge|charge))\b", re.I)
_lock = threading.Lock()


def _load() -> dict:
    try:
        d = json.loads(PATH.read_text())
        if isinstance(d, dict):
            return d
    except (OSError, ValueError):
        pass
    return {}


def _save(d: dict):
    PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1))
    os.chmod(tmp, 0o600)
    tmp.replace(PATH)


def _update(fn):
    with _lock:
        d = _load()
        out = fn(d)
        _save(d)
        return out


def _clean(s, n=200) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()[:n]


# ---- leads ---------------------------------------------------------------------------------------------------------------
def lead(name: str, need: str = "", contact: str = "", status: str = "") -> str:
    name = _clean(name, 50)
    if not name:
        return "error: who is the lead?"
    status = (status or "").lower()
    if status and status not in STATUSES:
        return f"error: status is one of {', '.join(STATUSES)}"

    def f(d):
        L = d.setdefault("leads", {})
        x = L.setdefault(name.lower(), {"name": name, "need": "", "contact": "", "status": "new", "ts": time.time(), "log": []})
        if need:
            x["need"] = _clean(need, 200)
        if contact:
            x["contact"] = _clean(contact, 80)
        if status and status != x["status"]:
            x["log"].append({"ts": time.time(), "from": x["status"], "to": status})
            x["status"] = status
        d.setdefault("candidates", {}).pop(name.lower(), None)
        return x
    x = _update(f)
    return f"Lead {x['name']}: {x['status']}" + (f", needs {x['need']}" if x["need"] else "") + "."


def leads(status: str = "") -> str:
    L = list(_load().get("leads", {}).values())
    if status:
        L = [x for x in L if x["status"] == status]
    c = list(_load().get("candidates", {}).values())
    out = ("Leads: " + "; ".join(f"{x['name']} ({x['status']}{', ' + x['need'] if x['need'] else ''})"
                                 for x in sorted(L, key=lambda x: STATUSES.index(x["status"])))) if L else "No leads yet."
    if c:
        out += " Maybe leads (from messages): " + "; ".join(f"{x['name']}: \"{x['text'][:80]}\"" for x in c[-5:])
    return out


def maybe_lead(sender: str, text: str) -> bool:
    """A message that asks about work he could do: kept as a maybe-lead for him to look at (never contacted)."""
    if not sender or not LEAD_WORDS.search(text or ""):
        return False
    k = sender.lower()
    d = _load()
    if k in d.get("leads", {}) or k in d.get("candidates", {}):
        return False
    _update(lambda x: x.setdefault("candidates", {}).__setitem__(k, {"name": sender, "text": _clean(text, 300), "ts": time.time()}))
    log.info("maybe a lead: %s", sender)
    return True


def pitch_brief(name: str) -> str:
    x = _load().get("leads", {}).get(_clean(name, 50).lower())
    if not x:
        return f"error: {name} isn't a lead; add them first"
    return (f"Draft a short pitch for {x['name']}" + (f", who needs {x['need']}" if x["need"] else "") +
            ". In his tone: plain, honest, friendly English; what RedClove (AI automation and websites, him and Arjun) "
            "would build, a rough timeline, and an offer to talk; no prices unless he gives one, no promises he didn't "
            "make. Show it to him (draft_message can send it in his voice, only on his yes).")


# ---- money ---------------------------------------------------------------------------------------------------------------
def _amount(s) -> float | None:
    t = str(s or "").lower().replace(",", "").replace("₹", "").replace("rs", "").strip()
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(k|thousand|hazaar|l|lakh)?", t)
    if not m:
        return None
    return float(m.group(1)) * {"k": 1e3, "thousand": 1e3, "hazaar": 1e3, "l": 1e5, "lakh": 1e5}.get(m.group(2) or "", 1)


def money(amount, who: str = "", what: str = "", kind: str = "out") -> str:
    v = _amount(amount)
    if v is None or v <= 0:
        return "error: how much? (like 2000 or 2k)"
    if kind not in ("in", "out"):
        return "error: in (earned) or out (spent)"
    row = {"ts": time.time(), "amount": v, "who": _clean(who, 30) or "RedClove", "what": _clean(what, 120), "kind": kind}
    _update(lambda d: d.setdefault("money", []).append(row))
    return f"Noted: ₹{v:,.0f} {'earned' if kind == 'in' else 'spent'}" + (f" by {row['who']}" if who else "") + \
        (f" for {row['what']}" if what else "") + ". " + tally()


def tally() -> str:
    rows = _load().get("money", [])
    if not rows:
        return "No money logged yet."
    earned = sum(r["amount"] for r in rows if r["kind"] == "in")
    spent = sum(r["amount"] for r in rows if r["kind"] == "out")
    by: dict[str, float] = {}
    for r in rows:
        if r["kind"] == "out":
            by[r["who"]] = by.get(r["who"], 0) + r["amount"]
    goal = next((g for g in GOALS if earned < g), None)
    return (f"Earned ₹{earned:,.0f}, spent ₹{spent:,.0f}" + (f" (put in: {', '.join(f'{k} ₹{v:,.0f}' for k, v in by.items())})" if by else "")
            + (f"; ₹{goal - earned:,.0f} to the ₹{goal:,} goal." if goal else "; past every goal."))


# ---- GitHub (read only) --------------------------------------------------------------------------------------------------
def _gh(*args, timeout=25) -> str:
    try:
        r = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=timeout)
        return r.stdout if r.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def github_digest() -> str:
    out = []
    repos = json.loads(_gh("repo", "list", "--limit", "30", "--json", "name,stargazerCount,nameWithOwner,isArchived") or "[]")
    repos = [r for r in repos if not r.get("isArchived")]
    if not repos:
        return "GitHub: couldn't read your repos (is gh signed in?)."
    stars_now = {r["nameWithOwner"]: r["stargazerCount"] for r in repos}
    before = _load().get("stars", {})
    new = {k: v - before.get(k, v) for k, v in stars_now.items() if v > before.get(k, v)}
    _update(lambda d: d.__setitem__("stars", stars_now))
    if new:
        out.append("new stars: " + ", ".join(f"{k.split('/')[-1]} +{v}" for k, v in new.items()))
    prs = json.loads(_gh("search", "prs", "--review-requested=@me", "--state=open", "--json", "title,repository") or "[]")
    if prs:
        out.append("PRs waiting on you: " + "; ".join(f"{p['repository']['name']}: {p['title'][:50]}" for p in prs[:5]))
    issues = json.loads(_gh("search", "issues", "--owner=@me", "--state=open", "--json", "title,repository") or "[]")
    if issues:
        out.append(f"{len(issues)} open issues (" + "; ".join(f"{i['repository']['name']}: {i['title'][:40]}" for i in issues[:3]) + ")")
    failed = []
    for r in sorted(repos, key=lambda r: -r["stargazerCount"])[:5]:
        runs = json.loads(_gh("run", "list", "-R", r["nameWithOwner"], "--limit", "1", "--json", "conclusion,workflowName,headBranch",
                              timeout=10) or "[]")
        if runs and runs[0].get("conclusion") == "failure":
            failed.append(f"{r['name']} ({runs[0].get('workflowName', 'CI')} on {runs[0].get('headBranch', '?')})")
    if failed:
        out.append("CI failing: " + ", ".join(failed))
    return "GitHub: " + ("; ".join(out) if out else "all quiet") + "."


# ---- meetings -> his to-dos ----------------------------------------------------------------------------------------------
MEETING_PROMPT = """From this meeting or call transcript, write JSON only:
{"decisions": ["..."], "mine": ["action items for {user}, each starting with a verb"], "others": ["who: what"]}
Only what was actually said. At most 8 of each."""


def last_call_transcript() -> str:
    import memory
    with memory._lock:
        r = memory._conn().execute("SELECT full FROM research WHERE kind='call' ORDER BY ts DESC LIMIT 1").fetchone()
    return r["full"] if r else ""


def _json(client, models: list[str], prompt: str):
    """The first model that answers with JSON (the same way coach.py asks)."""
    import privacy
    if client is None or privacy.offline():
        return None
    privacy.record("gemini-text", "meeting")
    from google.genai import types
    cfg = types.GenerateContentConfig(response_mime_type="application/json", temperature=0.2)
    for m in models:
        try:
            return json.loads(client.models.generate_content(model=m, contents=prompt, config=cfg).text or "null")
        except Exception:                                            # noqa: BLE001
            continue
    return None


def meeting_actions(client, models: list[str], transcript: str) -> str:
    import memory
    text = (transcript or "").strip() or last_call_transcript()
    if len(text) < 40:
        return "error: no transcript to read (give me the text, or have a call first)"
    data = _json(client, models, MEETING_PROMPT.replace("{user}", config.USER_NAME or "him") + "\n\n" + text[:20000])
    if not isinstance(data, dict):
        return "error: couldn't read the meeting"
    mine = [m.strip()[:200] for m in data.get("mine", []) if isinstance(m, str) and m.strip()][:8]
    if mine:
        memory.todo_add(mine, source="meeting")
    dec = [x for x in data.get("decisions", []) if isinstance(x, str)][:8]
    oth = [x for x in data.get("others", []) if isinstance(x, str)][:8]
    return ("Decided: " + ("; ".join(dec) or "nothing clear") + ". Yours (on your to-do list now): " + ("; ".join(mine) or "none")
            + (". Others: " + "; ".join(oth) if oth else "") + ".")


# ---- portfolio drafts ----------------------------------------------------------------------------------------------------
def portfolio_facts(project: str) -> str:
    root = Path(config.PROJECTS_DIR or Path.home() / "Projects")
    p = next((x for x in root.iterdir() if x.is_dir() and x.name.lower() == _clean(project, 60).lower()), None) if root.exists() else None
    if p is None:
        return f"error: no project called {project} in {root}"
    readme = next((p / n for n in ("README.md", "readme.md", "README") if (p / n).exists()), None)
    head = readme.read_text(errors="ignore")[:1500] if readme else ""
    try:
        logs = subprocess.run(["git", "-C", str(p), "log", "--since=30.days", "--format=%s", "--no-merges"],
                              capture_output=True, text=True, timeout=10).stdout.splitlines()[:15]
    except (OSError, subprocess.TimeoutExpired):
        logs = []
    return (f"Project {p.name}. README start: {head!r}. Last month's commits: {'; '.join(logs) or 'none'}. Write a short "
            "portfolio entry (title, two lines on what it does and why, the stack, what he learned), then save it with "
            "work action=portfolio_save; it's a draft he edits and publishes himself.")


def portfolio_save(text: str) -> str:
    text = (text or "").strip()
    if len(text) < 20:
        return "error: nothing to save"
    DRAFTS.parent.mkdir(parents=True, exist_ok=True)
    with DRAFTS.open("a", encoding="utf-8") as f:
        f.write(f"\n\n## Draft, {datetime.date.today():%d %b %Y}\n\n{text}\n")
    return f"Saved to {DRAFTS} for you to edit and publish (nothing was posted)."


# ---- what moved this week -------------------------------------------------------------------------------------------------
def moved(since: float | None = None) -> str:
    since = since or time.time() - 7 * 86400
    d = _load()
    changes = [f"{x['name']} {c['from']}→{c['to']}" for x in d.get("leads", {}).values() for c in x["log"] if c["ts"] >= since]
    new = [x["name"] for x in d.get("leads", {}).values() if x["ts"] >= since]
    money_rows = [r for r in d.get("money", []) if r["ts"] >= since]
    parts = []
    if new:
        parts.append("new leads: " + ", ".join(new))
    if changes:
        parts.append("moved: " + ", ".join(changes))
    if money_rows:
        parts.append("money: " + "; ".join(f"₹{r['amount']:,.0f} {'in' if r['kind'] == 'in' else 'out'} {r['what']}".strip() for r in money_rows))
    cands = [x["name"] for x in d.get("candidates", {}).values() if x["ts"] >= since]
    if cands:
        parts.append("maybe leads: " + ", ".join(cands))
    return "RedClove this week: " + ("; ".join(parts) if parts else "nothing moved") + ". " + tally()


async def run(a):
    """Saturday 11:00: events near Delhi (looked up by the model, offered, nothing added without his yes)."""
    import predict
    await asyncio.sleep(200)
    done = ""
    while True:
        try:
            now = datetime.datetime.now()
            if now.weekday() == 5 and now.hour >= 11 and done != now.date().isoformat() and predict.present(a):
                done = now.date().isoformat()
                await a.notify("[Event radar, not a request] Look up (web_search) hackathons, GDG / Google developer events "
                               "and college tech fests in or near Delhi in the next few weeks, especially with registration "
                               "deadlines soon. Tell him the best two or three in a few lines; offer to put a deadline on his "
                               "calendar, and only add it if he says yes.")
        except Exception as e:                                       # noqa: BLE001
            log.warning("work: %s", str(e)[:120])
        await asyncio.sleep(120)

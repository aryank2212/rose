"""Rose 1.1: one owner for every feature that both CLOVE (Rose 1.0) and the feature kit have.

Rose must keep working the same as CLOVE. Where the kit and CLOVE do the same thing, CLOVE's version is in charge
and the kit only adds what CLOVE lacks (the full table is in KIT_FEATURES.md):

* ``KIT_HIDDEN_TOOLS``: kit tools that CLOVE already has. kit_find never lists them and kit_run refuses them, so the
  model uses Rose's own tool (the kit can still call them internally, e.g. a mood setting the volume).
* Timers Rose already runs are stopped in the kit: the kit's morning/night brief (Rose's morning briefing, her nightly
  screen-time line and wind-down), the kit's Sunday review (Rose's care weekly review), the kit's homelab watch when
  Rose watches anton herself (servers.py), and the kit's own welcome-back line (Rose's away briefing).
* Bridges add the kit's part to CLOVE's output without changing what CLOVE already says:
  - morning briefing (morning.gather): + news radar, launches, missions this week, habits left, the daily space fact;
  - weekly review (care.weekly): + screen time (Rose's own numbers), focus minutes and streak, habits, loose ends;
  - focus (Rose's Focus): a finished session counts toward the kit's focus streak, and body breaks know about it;
  - habits (habit_tracker): what he logs is ticked off in the kit's daily list, and the kit's list is shown with it;
  - spending (expenses.summary): + what was logged by voice or imported from a bank statement;
  - undo (undo.undo_last): when the kit's change is the newer one, "undo that" undoes the kit's change.
* Kit notices respect Rose: while she is muted, in Do Not Disturb or Sleep they wait in her held notes (one summary
  when she's back); during a focus session or quiet hours the non-urgent ones only show on Rose Notch; the kit's suit
  chimes stay silent at those times too.
"""
from __future__ import annotations

import asyncio
import importlib
import logging
import re
import time
from datetime import date, timedelta
from typing import Any, Callable

log = logging.getLogger("rose.kit.overlap")

# ---- 1. kit tools CLOVE already has: tool -> the Rose tool that does it -------------------------------------------
KIT_HIDDEN_TOOLS: dict[str, str] = {
    # system basics: Rose's own desktop tools
    "open_app": "open_app", "close_window": "quit_app or window", "switch_to": "window", "volume": "volume",
    "mute_sound": "volume", "music": "media", "run_command": "run_command or run_in_terminal",
    "undo_last": "undo (it also undoes the kit's last change)",
    "start_dictation": "dictate",
    # coding agents, tests and pair programming: Rose's debug, pair_mode and delegate_to_agent
    "hand_to_agent": "delegate_to_agent", "agent_jobs": "agents_status or job_status", "stop_agent": "cancel_job",
    "run_tests": "debug (action=run)", "code_help": "debug (action=run, then diagnose)",
    "run_test_command": "debug (action=run)", "apply_fix": "debug (action=fix)",
    "write_commit_message": "git (action=message)", "commit_with_draft": "git (action=commit)",
    # homelab: Rose's machine_overview / service / anton tools
    "homelab_status": "machine_overview", "restart_container": "service (action=restart)",
    "restart_tunnel": "service (action=restart)", "docker_start": "service (action=start)",
    "docker_stop": "service (action=stop)", "docker_logs_tail": "service (action=logs)",
    # day: Rose's morning briefing, weekly review, focus, screen time, catch-up, study, read-aloud
    "daily_brief": "morning_briefing", "weekly_review": "care (action=weekly)",
    "start_focus": "focus (action=start)", "end_focus": "focus (action=stop)",
    "screen_time": "screen_time", "what_did_i_miss": "catch_up",
    "habit_done": "log_habit", "spending_summary": "spending",
    "calendar_day": "calendar (action=events)", "look_at_screen": "look_at_screen",
    "clipboard_summarise": "clipboard (action=read)", "log_note": "remember or day_update",
    "news_radar": "news (query = the topic)", "news_more": "news (query = the topic)",
    "read_aloud": "study (action=read) or summarize", "read_aloud_continue": "study (action=read)",
    "read_aloud_stop": "study (action=read)",
    "study_start": "study (action=block)", "study_next": "study (action=learning)",
    "study_quiz": "practice (action=quiz)", "study_answer": "practice", "study_done": "study (action=learned)",
    "study_stop": "focus (action=stop)",
    # taught routines, written skills, message twin, walk-away lock
    "start_teaching": "shortcut (action=add) or macro_record_start", "done_teaching": "macro_record_stop",
    "run_routine": "shortcut or macro_replay (Rose's run_routine runs his Claude routines)",
    "list_routines": "shortcut (action=list) or macro_list", "delete_routine": "shortcut (action=remove)",
    "forge_skill": "make_tool", "install_forged_skill": "make_tool", "forge_list": "make_tool",
    "forge_discard": "make_tool",
    "twin_mode": "reply_options / draft_message / pending_reply", "twin_send": "pending_reply",
    "twin_skip": "pending_reply",
    "walkaway_on": "presence_start", "walkaway_off": "presence_stop", "walkaway_status": "presence_start",
    "walkaway_pick_phone": "presence_start",
}

# Kit skills whose background timer Rose already runs herself: skill -> attributes holding the timer task.
ROSE_OWNS_TIMERS: dict[str, tuple[str, ...]] = {"brief": ("task",), "weekly_review": ("task",)}
# Notice kinds that still speak during a focus session or quiet hours (they are about him, now).
URGENT_KINDS = {"breaks", "focus", "reminder", "health", "sound", "emergency", "intruder", "threat", "walkaway",
                "battery", "security"}


def visible(name: str) -> bool:
    """False for kit tools CLOVE already has: Rose's own tool is the one to use."""
    return name not in KIT_HIDDEN_TOOLS


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", str(text).lower()) if len(w) > 2}


def rose_owns(query: str) -> str:
    """For kit_find: which of Rose's own tools do what the query asks, when the kit's copy is hidden."""
    want = _words(query)
    hits = []
    for name, rose in KIT_HIDDEN_TOOLS.items():
        parts = _words(name.replace("_", " "))
        n = len(want & parts)
        if parts and (n == len(parts) or n >= 2):
            hits.append((n, name, rose))
    if not hits:
        return ""
    hits.sort(key=lambda h: (-h[0], h[1]))
    seen, uses = set(), []
    for _n, _name, rose in hits:
        if rose not in seen:
            seen.add(rose)
            uses.append(rose)
    return "Rose does this herself, use her own tool: " + "; ".join(uses[:3]) + "."


def with_hint(query: str, text: str) -> str:
    hint = rose_owns(query)
    return f"{hint}\n{text}" if hint else text


# ---- 2. Rose's quiet times --------------------------------------------------------------------------------------
def held(a) -> bool:
    """Muted, Do Not Disturb or Sleep: Rose keeps notes for later (her notify does the same)."""
    return bool(getattr(a, "silent", False) or getattr(a, "muted", False)
                or getattr(a, "mode", "off") in ("dnd", "sleep"))


def _focus_on(a) -> bool:
    f = getattr(a, "focus", None)
    try:
        return bool(f is not None and f.active)
    except Exception:  # noqa: BLE001
        return False


def _quiet_hours() -> bool:
    try:
        return bool(_module("interaction").in_quiet_hours())
    except Exception:  # noqa: BLE001
        return False


def screen_notice(host, text: str, priority: str, kind: str) -> bool:
    """A kit notice from a background timer. True when handled here (held for later, or only shown on the notch);
    False lets the kit host speak it or show it as before."""
    a = host.a
    if held(a):
        notes = getattr(a, "held_notes", None)
        if isinstance(notes, list):
            notes.append(f"[Held from Rose's feature kit, {kind}] {text[:300]}")
            return True
        return False
    if priority == "high" and kind not in URGENT_KINDS and (_focus_on(a) or _quiet_hours()):
        host._show(kind, text)
        return True
    return False


# ---- 3. install / uninstall ---------------------------------------------------------------------------------------
_patches: list[tuple[Any, str, Any, bool]] = []      # (object, attribute, original, was an instance attribute)
_state: dict[str, Any] = {"host": None, "loop": None, "focus_recorded": 0.0, "modules": None}


def _patch(obj: Any, attr: str, new: Callable) -> None:
    was_own = attr in getattr(obj, "__dict__", {})
    _patches.append((obj, attr, getattr(obj, attr), was_own))
    setattr(obj, attr, new)


def _module(name: str, modules: dict | None = None):
    """One of Rose's own modules (or the test's stand-in for it); None when it can't load."""
    if modules is None:
        modules = _state.get("modules")
    if modules is not None:
        return modules.get(name)
    try:
        return importlib.import_module(name)
    except Exception as exc:  # noqa: BLE001 - a Rose module that can't load just gets no bridge
        log.info("kit overlap: no %s bridge (%s)", name, exc)
        return None


def _skill(host, name: str):
    sm = getattr(host, "skills", None)
    return sm.skills.get(name) if sm is not None else None


def install(host, modules: dict | None = None) -> None:
    """Called once the kit's skills are loaded. ``modules`` (name -> module) is for tests; Rose's real modules
    are imported otherwise."""
    uninstall()
    _state.update(host=host, loop=asyncio.get_running_loop(), focus_recorded=0.0, modules=modules)
    for step in (lambda: _stop_rose_timers(host, modules), lambda: _gate_chimes(host)):
        try:
            step()
        except Exception as exc:  # noqa: BLE001 - the overlap glue must never stop the kit
            log.warning("kit overlap: %s", exc)
    for name, bridge in (("morning", _bridge_morning), ("care", _bridge_weekly), ("habit_tracker", _bridge_habits),
                         ("expenses", _bridge_expenses), ("undo", _bridge_undo)):
        mod = _module(name, modules)
        if mod is not None:
            try:
                bridge(host, mod)
            except Exception as exc:  # noqa: BLE001
                log.warning("kit overlap: %s bridge failed: %s", name, exc)
    try:
        _bridge_focus(host)
    except Exception as exc:  # noqa: BLE001
        log.warning("kit overlap: focus bridge failed: %s", exc)


def uninstall() -> None:
    while _patches:
        obj, attr, orig, was_own = _patches.pop()
        try:
            if was_own or not hasattr(type(obj), attr):
                setattr(obj, attr, orig)
            else:
                delattr(obj, attr)          # an instance override: the class's own method shows again
        except Exception:  # noqa: BLE001
            pass
    _state.update(host=None, loop=None, modules=None)


def _stop_rose_timers(host, modules: dict | None) -> None:
    owned = dict(ROSE_OWNS_TIMERS)
    cfg = _module("config", modules)
    if cfg is not None and getattr(cfg, "ANTON_HOST", ""):
        owned["homelab"] = ("task",)            # Rose's servers.py already watches anton
    phone = _skill(host, "phone")
    rose_bot = str(getattr(cfg, "TELEGRAM_BOT_TOKEN", "") or "") if cfg is not None else ""
    if phone is not None and rose_bot and getattr(phone, "token", "") == rose_bot:
        owned["phone"] = ("task",)              # one Telegram bot can only be read by one of them: Rose's phone.py
    for name, attrs in owned.items():
        sk = _skill(host, name)
        for attr in attrs:
            task = getattr(sk, attr, None) if sk is not None else None
            if isinstance(task, asyncio.Future) and not task.done():
                task.cancel()
                log.info("kit overlap: Rose runs the %s timer herself; the kit's is off", name)
    wb = _skill(host, "welcome_back")
    if wb is not None:
        wb.active = False                       # Rose's away briefing says what came in while he was away


def _gate_chimes(host) -> None:
    sk = _skill(host, "suit_sounds")
    if sk is None or not hasattr(sk, "chime"):
        return
    orig = sk.chime

    def chime(kind, *args, **kw):
        a = host.a
        if held(a) or _quiet_hours() or (_focus_on(a) and kind not in ("error", "warning")):
            return False
        return orig(kind, *args, **kw)

    _patch(sk, "chime", chime)


# ---- 4. running kit coroutines from Rose's worker threads -----------------------------------------------------------
def _from_thread(coro_fn: Callable, timeout: float, default: Any) -> Any:
    """Run a kit coroutine on Rose's loop from a worker thread (morning.gather and care.weekly run in one).
    On the loop's own thread it can't wait, so it gives the default."""
    loop = _state.get("loop")
    if loop is None or loop.is_closed():
        return default
    try:
        asyncio.get_running_loop()
        return default                          # called on the loop itself: never block it
    except RuntimeError:
        pass
    if not loop.is_running():
        return default
    try:
        return asyncio.run_coroutine_threadsafe(coro_fn(), loop).result(timeout)
    except Exception as exc:  # noqa: BLE001
        log.info("kit overlap: kit lines skipped (%s)", str(exc)[:80])
        return default


# ---- 5. morning briefing ------------------------------------------------------------------------------------------
async def brief_lines(host) -> list[str]:
    """What the kit adds to Rose's morning briefing: its brief hooks (news radar, launches), missions this week,
    habits left today and the daily space fact."""
    ctx = getattr(host, "ctx", None)
    if ctx is None:
        return []
    async def one(hook) -> str:  # noqa: ANN001
        try:
            return str(await asyncio.wait_for(hook(), 10) or "").strip()
        except Exception:  # noqa: BLE001
            return ""

    hooks = list((ctx.extras.get("brief_hooks") or {}).values())
    lines: list[str] = [x for x in await asyncio.gather(*(one(h) for h in hooks)) if x]   # side by side: ~10 s at most
    missions = ctx.extras.get("missions")
    if callable(missions):
        try:
            soon = [m for m in missions() if float(m["at"]) - time.time() < 7 * 86400][:3]
        except Exception:  # noqa: BLE001
            soon = []
        if soon:
            lines.append("Missions this week: " + "; ".join(
                f"{m['name']} in {_days(float(m['at']))}" for m in soon) + ".")
    tools = ctx.tools
    if tools.get("habits_today"):
        try:
            h = str(await asyncio.wait_for(tools.call("habits_today", {}), 10))
        except Exception:  # noqa: BLE001
            h = ""
        if h and not h.startswith("You don't"):
            lines.append(h)
    if tools.get("space_fact"):
        try:
            fact = str(await asyncio.wait_for(tools.call("space_fact", {}), 10))
        except Exception:  # noqa: BLE001
            fact = ""
        if fact:
            lines.append("Space fact: " + fact)
    return lines


def _days(at: float) -> str:
    left = max(0.0, at - time.time())
    if left < 86400:
        return f"{max(1, int(left // 3600))} hours"
    d = int(left // 86400)
    return f"{d} day{'s' if d != 1 else ''}"


def _bridge_morning(host, morning) -> None:
    orig = morning.gather

    def gather(*args, **kw):
        text = orig(*args, **kw)
        extra = _from_thread(lambda: brief_lines(host), 20.0, [])
        return text + ("\n" + "\n".join(extra) if extra else "")

    _patch(morning, "gather", gather)


# ---- 6. weekly review ---------------------------------------------------------------------------------------------
def _focus_log(host) -> dict:
    sk = _skill(host, "focus")
    try:
        if sk is not None:
            return sk.log.load()
        from rosekit.core.paths import data_dir
        from rosekit.core.textio import JsonFile
        return JsonFile(data_dir() / "focus_log.json", {}).load()
    except Exception:  # noqa: BLE001
        return {}


def _habits_file(host):
    sk = _skill(host, "habits")
    if sk is not None:
        return sk.file
    from rosekit.core.paths import data_dir
    from rosekit.core.textio import JsonFile
    return JsonFile(data_dir() / "habits.json", {"habits": [], "done": {}})


def weekly_lines(host, today: date | None = None) -> list[str]:
    """What the kit adds to Rose's weekly review (care.weekly): screen time, focus, habits, loose ends."""
    today = today or date.today()
    week = [(today - timedelta(days=i)).isoformat() for i in range(7)]
    out: list[str] = []
    try:
        st = str(_module("screentime").week()).strip()
        if st:
            out.append("Screen time: " + st)
    except Exception:  # noqa: BLE001
        pass
    focus = _focus_log(host)
    mins = sum(int(focus.get(d, 0) or 0) for d in week)
    if mins:
        days = sum(1 for d in week if int(focus.get(d, 0) or 0) > 0)
        sk = _skill(host, "focus")
        streak = sk.streak() if sk is not None else 0
        out.append(f"Focus: {mins // 60} h {mins % 60} m on {days} days"
                   + (f", a {streak} day streak" if streak else "") + ".")
    try:
        data = _habits_file(host).load()
    except Exception:  # noqa: BLE001
        data = {}
    if data.get("habits"):
        out.append("Habits: " + ", ".join(
            f"{h} {sum(1 for d in week if h in data.get('done', {}).get(d, []))} of 7" for h in data["habits"]) + ".")
    loose = _loose_ends(host)
    if loose:
        out.append("Loose ends: uncommitted changes in " + ", ".join(loose[:6]) + ".")
    return out


def _loose_ends(host) -> list[str]:
    try:
        from rosekit.skills.project import _git
        from rosekit.skills.weekly_review import git_repos
        folders = [str(f) for f in host.ctx.settings.get("review", "code_folders")]
        cfg = _module("config")
        if getattr(cfg, "PROJECTS_DIR", None):
            folders.append(str(cfg.PROJECTS_DIR))
        seen, out = set(), []
        for repo in git_repos(list(dict.fromkeys(folders))):
            if str(repo) in seen:
                continue
            seen.add(str(repo))
            if _git(repo, "status", "--porcelain").strip():
                out.append(repo.name)
        return out
    except Exception:  # noqa: BLE001
        return []


def _bridge_weekly(host, care) -> None:
    orig = care.weekly

    def weekly(*args, **kw):
        text = orig(*args, **kw)
        try:
            extra = weekly_lines(host)
        except Exception:  # noqa: BLE001
            extra = []
        return text + ("\n" + "\n".join(extra) if extra else "")

    _patch(care, "weekly", weekly)


# ---- 7. focus: Rose's sessions count toward the kit's streak, and body breaks see them -----------------------------
def record_focus(host, minutes: int) -> None:
    if minutes < 1:
        return
    sk = _skill(host, "focus")
    try:
        if sk is not None:
            store = sk.log
        else:
            from rosekit.core.paths import data_dir
            from rosekit.core.textio import JsonFile
            store = JsonFile(data_dir() / "focus_log.json", {})
        data = store.load()
        key = date.today().isoformat()
        data[key] = int(data.get(key, 0) or 0) + int(minutes)
        store.save(data)
        if sk is not None and getattr(host, "ctx", None) is not None:
            host.ctx.show("streak", str(sk.streak()))
    except Exception as exc:  # noqa: BLE001
        log.info("kit overlap: focus not recorded (%s)", exc)


def _bridge_focus(host) -> None:
    focus = getattr(host.a, "focus", None)
    if focus is None or not callable(getattr(focus, "start", None)) or not callable(getattr(focus, "stop", None)):
        return
    orig_start, orig_stop = focus.start, focus.stop

    def start(*args, **kw):
        out = orig_start(*args, **kw)
        ctx = getattr(host, "ctx", None)
        if ctx is not None:
            ctx.extras["focus_until"] = float(getattr(focus, "until", 0) or 0)
            breaks = _skill(host, "body_breaks")
            if breaks is not None:
                breaks.focus_started = float(getattr(focus, "started", 0) or time.time())
        return out

    def stop(*args, **kw):
        started = float(getattr(focus, "started", 0) or 0)
        until = float(getattr(focus, "until", 0) or 0)
        out = orig_stop(*args, **kw)
        if started and started != _state.get("focus_recorded"):
            now = time.time()
            end = min(now, until) if until else now
            _state["focus_recorded"] = started
            record_focus(host, int((end - started) // 60))
            ctx = getattr(host, "ctx", None)
            if ctx is not None:
                ctx.extras.pop("focus_until", None)
                breaks = _skill(host, "body_breaks")
                if breaks is not None and hasattr(breaks, "focus_ended"):
                    try:
                        breaks.focus_ended(now)
                    except Exception:  # noqa: BLE001
                        pass
        return out

    _patch(focus, "start", start)
    _patch(focus, "stop", stop)


# ---- 8. habits: CLOVE's log_habit ticks off the kit's daily list ----------------------------------------------------
def _match(names: list[str], name: str) -> str | None:
    n = name.strip().lower()
    low = {x.lower(): x for x in names}
    if n in low:
        return low[n]
    return next((orig for key, orig in low.items() if n and (n in key or key in n)), None)


def habits_today_line(host) -> str:
    try:
        data = _habits_file(host).load()
    except Exception:  # noqa: BLE001
        return ""
    if not data.get("habits"):
        return ""
    done = data.get("done", {}).get(date.today().isoformat(), [])
    left = [h for h in data["habits"] if h not in done]
    return "All habits done today." if not left else f"Habits left today: {', '.join(left)}."


def mirror_habit(host, name: str) -> None:
    name = str(name or "").strip()
    if not name:
        return
    f = _habits_file(host)
    data = f.load()
    data.setdefault("habits", [])
    data.setdefault("done", {})
    h = _match(data["habits"], name)
    if h is None:
        h = name
        data["habits"].append(h)
    today = data["done"].setdefault(date.today().isoformat(), [])
    if h not in today:
        today.append(h)
    f.save(data)


def _bridge_habits(host, ht) -> None:
    orig_log, orig_status, orig_list = ht.log_habit, ht.status, ht.list_habits

    def log_habit(name, *args, **kw):
        out = orig_log(name, *args, **kw)
        try:
            mirror_habit(host, name)
            line = habits_today_line(host)
        except Exception:  # noqa: BLE001
            line = ""
        return f"{out} {line}".strip()

    def status(name, *args, **kw):
        out = orig_status(name, *args, **kw)
        try:
            data = _habits_file(host).load()
            h = _match(data.get("habits", []), str(name))
            if h:
                week = [(date.today() - timedelta(days=i)).isoformat() for i in range(7)]
                n = sum(1 for d in week if h in data.get("done", {}).get(d, []))
                out = f"{out} This week: {n} of 7."
        except Exception:  # noqa: BLE001
            pass
        return out

    def list_habits(*args, **kw):
        out = orig_list(*args, **kw)
        line = habits_today_line(host)
        return f"{out}. {line}" if line else out

    _patch(ht, "log_habit", log_habit)
    _patch(ht, "status", status)
    _patch(ht, "list_habits", list_habits)


# ---- 9. spending: + what the kit logged by voice or from a bank statement -------------------------------------------
def kit_spending(host, start: float, end: float) -> str:
    import sqlite3
    try:
        from rosekit.core.paths import data_dir
        path = data_dir() / "expenses.sqlite3"
        if not path.exists():
            return ""
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            rows = list(db.execute("select category, sum(amount), count(*) from spent where at >= ? and at < ? "
                                   "and source != 'alert' group by category order by 2 desc", (start, end)))
        finally:
            db.close()
    except Exception:  # noqa: BLE001
        return ""
    if not rows:
        return ""
    try:
        cur = str(host.ctx.settings.get("expenses", "currency"))
    except Exception:  # noqa: BLE001
        cur = "₹"
    total = sum(r[1] for r in rows)
    parts = ", ".join(f"{c} {cur} {a:,.0f}" for c, a, _n in rows[:5])
    return f"Also logged by voice or from bank statements: {cur} {total:,.0f} ({parts})."


def _bridge_expenses(host, ex) -> None:
    orig = ex.summary

    def summary(period: str = "this month", now: float | None = None, *args, **kw):
        out = orig(period, now, *args, **kw)
        try:
            t = now or time.time()
            rng = _module("memory").when_range(period, t) or (t - 30 * 86400, t + 1)
            extra = kit_spending(host, rng[0], rng[1])
        except Exception:  # noqa: BLE001
            extra = ""
        return f"{out} {extra}".strip()

    _patch(ex, "summary", summary)


# ---- 10. undo: the newer of Rose's and the kit's last change ------------------------------------------------------
async def run_kit_tool(host, name: str, args: dict) -> str:
    """Run a kit tool the model can't call directly (a hidden one), the way kit_run would."""
    import kit_host
    task = asyncio.ensure_future(host.ctx.tools.call(name, args))
    end = time.monotonic() + kit_host.QUICK_S
    while not task.done() and time.monotonic() < end and not host.waiting:
        await asyncio.wait({task}, timeout=0.2)
    if task.done():
        return host._result(name, task)
    host.background.add(task)
    task.add_done_callback(lambda t: (host.background.discard(t), asyncio.ensure_future(host._late(name, t))))
    if host.waiting:
        plan = next(iter(host.waiting.values()))
        return (f"NEEDS HIS YES: {plan['steps'][0]['text']}. It's shown on Rose Notch; ask him in one short "
                "sentence and wait. When he answers, the result comes as a system note.")
    return f"{name} is still working; its result comes as a system note when it's done."


def _bridge_undo(host, undo) -> None:
    orig = undo.undo_last
    keep = float(getattr(undo, "KEEP_S", 600))

    async def undo_last(j, *args, **kw):
        ctx = getattr(host, "ctx", None)
        entry = ctx.undo.peek() if ctx is not None else None
        if entry is not None and time.time() - entry.at <= keep:
            rose = undo.last() if callable(getattr(undo, "last", None)) else None
            if rose is None or entry.at > float(rose[0]):
                return await run_kit_tool(host, "undo_last", {})
        return await orig(j, *args, **kw)

    _patch(undo, "undo_last", undo_last)

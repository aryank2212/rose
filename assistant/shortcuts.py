"""Your own voice shortcuts: one phrase, a whole sequence of actions.

"Work mode" can open the editor and a terminal, start a 50-minute focus session and put on your focus playlist.
Say the phrase and it runs, in code, with no model in between. Make one by describing it ("when I say work mode,
open VS Code, open the terminal and start focus") or from what you just did ("make that a shortcut called work mode").

A step is one tool call with its arguments, something to say, or a short wait. Steps run through the same tool
path as everything else, so the safety rules still apply: anything that needs your approval (deleting, installing,
changing the system) stops the shortcut there and asks. Phoning people, texting, installing and anything that
manages shortcuts themselves can't be a step. Kept in ~/.local/share/rose/shortcuts.json.
"""
import asyncio
import difflib
import json
import logging
import os
import re
import threading
import time
from collections import deque
from types import SimpleNamespace

import analytics
from pathlib import Path

import config
import learned

log = logging.getLogger("rose.shortcuts")
PATH = Path(os.environ.get("ROSE_SHORTCUTS") or config.DATA_DIR / "shortcuts.json")
MAX_STEPS = 12
MAX_SHORTCUTS = 60
MAX_WAIT_S = 30
# Never a step: they reach other people, change the machine's software, or are the shortcuts' own machinery.
NEVER = {"shortcut", "call", "call_me", "call_me_free", "hangup_call", "text_me", "sudo_command", "install_packages",
         "install_gnome_extension", "plugin_install", "email", "send_message", "customize", "macro_replay",
         "make_tool"}
# Calls that say nothing about what he was doing, so "make that a shortcut" leaves them out.
NOT_AN_ACTION = {"recall", "recall_research", "remember", "forget", "job_status", "cancel_job", "show_plan",
                 "update_step", "record_approval", "todo", "day_status", "learned_shortcuts", "calendar", "reminder",
                 "analytics", "predict", "research", "debug", "ask_gemini", "switch_brain", "answer_agent",
                 "list_habits", "habit_status", "macro_list", "semantic_search", "notch", "past_tasks"} | NEVER
SEQ_GAP_S = 120                 # two actions this close together count as done together
SEQ_DAYS = 3                    # ...on this many different days: offered as a shortcut
LEAD = re.compile(r"^(?:(?:run|start|do|activate|launch|trigger|begin|enable|execute|use|play)\s+)+(?:(?:my|the)\s+)?")
TAIL = re.compile(r"\s+(?:shortcut|routine|macro|command)$")
_lock = threading.Lock()


def key_of(phrase: str) -> str:
    return learned.normalise(phrase or "")


def _clean_args(args) -> dict | None:
    try:
        out = json.loads(json.dumps(args or {}, default=str))
    except (TypeError, ValueError):
        return None
    return out if isinstance(out, dict) else None


def validate_steps(steps, known: set[str] | None = None) -> tuple[list[dict] | None, str]:
    """(clean steps, "") or (None, why not)."""
    if isinstance(steps, str):
        try:
            steps = json.loads(steps)
        except ValueError:
            return None, "the steps must be a list"
    if not isinstance(steps, list) or not steps:
        return None, "a shortcut needs at least one step"
    if len(steps) > MAX_STEPS:
        return None, f"at most {MAX_STEPS} steps"
    out = []
    for i, s in enumerate(steps, 1):
        if not isinstance(s, dict):
            return None, f"step {i} isn't a step"
        if "say" in s:
            text = str(s["say"]).strip()[:300]
            if not text:
                return None, f"step {i} says nothing"
            out.append({"say": text})
        elif "wait" in s:
            try:
                w = float(s["wait"])
            except (TypeError, ValueError):
                return None, f"step {i}: wait needs a number of seconds"
            out.append({"wait": max(0.0, min(w, MAX_WAIT_S))})
        elif s.get("tool"):
            tool = str(s["tool"]).strip()
            if tool in NEVER:
                return None, f"{tool} can't be part of a shortcut"
            if known is not None and tool not in known:
                return None, f"I don't have a tool called {tool}"
            args = _clean_args(s.get("args"))
            if args is None:
                return None, f"step {i}: the arguments aren't usable"
            out.append({"tool": tool, "args": args})
        else:
            return None, f"step {i} has no tool, nothing to say and no wait"
    return out, ""


def _step_words(s: dict) -> str:
    if "say" in s:
        return f"say \"{s['say'][:40]}\""
    if "wait" in s:
        return f"wait {s['wait']:g} s"
    val = next((str(v) for v in s["args"].values() if v not in (None, "", [], {})), "")
    return f"{s['tool'].replace('_', ' ')} {val}".strip()[:60]


class Shortcuts:
    def __init__(self):
        self.data: dict = {"shortcuts": {}}
        try:
            raw = json.loads(PATH.read_text())
            if isinstance(raw, dict) and isinstance(raw.get("shortcuts"), dict):
                self.data = raw
        except (OSError, ValueError):
            pass
        self.recent: deque = deque(maxlen=30)       # (when, tool, args) of what just succeeded
        self.running = False                        # a shortcut is running: its own steps are not captured again

    def _save(self):
        try:
            PATH.parent.mkdir(parents=True, exist_ok=True)
            tmp = PATH.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, indent=1))
            tmp.replace(PATH)
        except OSError as e:
            log.warning("could not save shortcuts: %s", e)

    # ---- making and removing ------------------------------------------------------------------------------
    def add(self, phrase: str, steps, say: str = "", known: set[str] | None = None, no_wake: bool = False) -> str:
        key = key_of(phrase)
        if not key or len(key) > 60:
            return "error: tell me a short phrase to say"
        clean, why = validate_steps(steps, known)
        if clean is None:
            return f"error: {why}"
        with _lock:
            sc = self.data["shortcuts"]
            if key not in sc and len(sc) >= MAX_SHORTCUTS:
                return f"error: that's {MAX_SHORTCUTS} shortcuts already; remove one first"
            old = sc.get(key)
            sc[key] = {"phrase": re.sub(r"\s+", " ", phrase).strip()[:60], "steps": clean, "say": (say or "").strip()[:200],
                       "created": old["created"] if old else time.time(), "runs": old["runs"] if old else 0,
                       "last": old.get("last", 0) if old else 0, "nowake": bool(no_wake)}
            self._save()
        what = "; ".join(_step_words(s) for s in clean[:4]) + ("…" if len(clean) > 4 else "")
        nw = " It works without saying my name first." if no_wake else ""
        return f"{'Updated' if old else 'Saved'} the shortcut \"{sc[key]['phrase']}\": {what}.{nw}"

    def add_from_recent(self, phrase: str, count: int = 0, within: float = 300.0, say: str = "") -> str:
        now = time.time()
        calls = [(t, n, a) for t, n, a in self.recent if now - t <= within and n not in NOT_AN_ACTION]
        if count > 0:
            calls = calls[-count:]
        if not calls:
            return "error: I haven't done anything lately that could be saved"
        steps, seen = [], set()
        for _, n, a in calls:
            sig = n + json.dumps(a, sort_keys=True, default=str)
            if sig in seen:
                continue
            seen.add(sig)
            steps.append({"tool": n, "args": a})
        return self.add(phrase, steps[-MAX_STEPS:], say)

    def remove(self, phrase: str) -> str:
        key = self._find(phrase)
        if not key:
            return f"I don't have a shortcut called {phrase}."
        with _lock:
            name = self.data["shortcuts"].pop(key)["phrase"]
            self._save()
        return f"Deleted the shortcut \"{name}\"."

    def show(self, phrase: str) -> str:
        key = self._find(phrase)
        if not key:
            return f"I don't have a shortcut called {phrase}."
        sc = self.data["shortcuts"][key]
        steps = "; ".join(f"{i}. {_step_words(x)}" for i, x in enumerate(sc["steps"], 1))
        return f"\"{sc['phrase']}\": {steps}" + (f"; then says \"{sc['say']}\"" if sc.get("say") else "") + "."

    def rename(self, phrase: str, new: str) -> str:
        key, nk = self._find(phrase), key_of(new)
        if not key:
            return f"I don't have a shortcut called {phrase}."
        if not nk or len(nk) > 60:
            return "error: tell me a short new phrase"
        with _lock:
            sc = self.data["shortcuts"]
            if nk in sc and nk != key:
                return f"error: \"{new}\" is already a shortcut"
            item = sc.pop(key)
            item["phrase"] = re.sub(r"\s+", " ", new).strip()[:60]
            sc[nk] = item
            self._save()
        return f"Renamed it: say \"{item['phrase']}\" now."

    def edit(self, phrase: str, add=None, remove_step: int = 0, known: set[str] | None = None) -> str:
        """Adds steps at the end (a JSON list, like add) and/or removes step N (1-based), keeping the rest."""
        key = self._find(phrase)
        if not key:
            return f"I don't have a shortcut called {phrase}."
        sc = dict(self.data["shortcuts"][key])
        steps = list(sc["steps"])
        if remove_step:
            if not 1 <= int(remove_step) <= len(steps):
                return f"error: it has {len(steps)} steps"
            steps.pop(int(remove_step) - 1)
        if add:
            more, why = validate_steps(add, known)
            if more is None:
                return f"error: {why}"
            steps += more
        if not steps:
            return "error: that would leave it empty; remove the shortcut instead"
        if len(steps) > MAX_STEPS:
            return f"error: at most {MAX_STEPS} steps"
        return self.add(sc["phrase"], steps, sc.get("say", ""), known, bool(sc.get("nowake"))).replace("Updated", "Changed")

    # ---- finding ----------------------------------------------------------------------------------------------
    def _candidates(self, text: str) -> list[str]:
        n = key_of(text)
        out = [n]
        stripped = TAIL.sub("", LEAD.sub("", n)).strip()
        if stripped and stripped not in out:
            out.append(stripped)
        return out

    def _find(self, text: str) -> str | None:
        keys = self.data["shortcuts"]
        for c in self._candidates(text):
            if c in keys:
                return c
        for c in self._candidates(text):
            if len(c) >= 6:                                 # speech-to-text slips: same number of words, nearly the same letters
                close = [k for k in difflib.get_close_matches(c, list(keys), n=3, cutoff=0.85)
                         if len(k.split()) == len(c.split())]
                if close:
                    return close[0]
        return None

    def match_nowake(self, text: str) -> dict | None:
        """A shortcut he marked to work without the wake word: only the exact phrase (no near matches), since nothing
        else confirms he meant it."""
        if len(text) > 80:
            return None
        for c in self._candidates(text):
            sc = self.data["shortcuts"].get(c)
            if sc and sc.get("nowake"):
                return {"key": c, **sc}
        return None

    def match(self, text: str) -> dict | None:
        if not self.data["shortcuts"] or len(text) > 120:
            return None
        key = self._find(text)
        return {"key": key, **self.data["shortcuts"][key]} if key else None

    def phrases(self) -> list[str]:
        return [s["phrase"] for s in self.data["shortcuts"].values()]

    def list_text(self) -> str:
        sc = self.data["shortcuts"]
        if not sc:
            return "You have no voice shortcuts yet. Say \"make that a shortcut called…\" after doing something."
        rows = [f"\"{s['phrase']}\" ({len(s['steps'])} steps, run {s['runs']}x): " + "; ".join(_step_words(x) for x in s["steps"][:5])
                for s in sorted(sc.values(), key=lambda s: -s["runs"])]
        return f"{len(sc)} voice shortcuts:\n" + "\n".join(rows)

    def snapshot(self) -> list[dict]:
        return [{"phrase": s["phrase"], "steps": [_step_words(x) for x in s["steps"]], "runs": s["runs"], "last": s.get("last", 0),
                 "nowake": bool(s.get("nowake"))}
                for s in sorted(self.data["shortcuts"].values(), key=lambda s: -s["runs"])]

    def prompt_block(self) -> str:
        """For the model that has no instant matching (Gemini Live): which phrases are shortcuts."""
        ph = self.phrases()
        if not ph:
            return ""
        return ("HIS VOICE SHORTCUTS: when he says one of these (or clearly means it), call shortcut with action=run and that "
                "phrase, then tell him the outcome in one short sentence: " + "; ".join(f"\"{p}\"" for p in ph[:30]))

    # ---- recording what he does -----------------------------------------------------------------------------
    def capture(self, tool: str, args: dict, ok: bool = True):
        if ok and not self.running and tool not in NOT_AN_ACTION:
            cleaned = _clean_args(args)
            if cleaned is not None:
                self.recent.append((time.time(), tool, cleaned))
                self._count_sequence()

    # ---- noticing what he does together, again and again ----------------------------------------------------------
    def _count_sequence(self, now: float | None = None):
        """Two actions done one after the other (within two minutes) on three different days: worth a shortcut."""
        if len(self.recent) < 2:
            return
        (t1, n1, a1), (t2, n2, a2) = self.recent[-2], self.recent[-1]
        if t2 - t1 > SEQ_GAP_S or (n1, a1) == (n2, a2):
            return
        sig = json.dumps([[n1, a1], [n2, a2]], sort_keys=True)
        day = time.strftime("%Y-%m-%d", time.localtime(now or t2))
        with _lock:
            seq = self.data.setdefault("seq", {})
            row = seq.setdefault(sig, {"days": [], "offered": False})
            if day not in row["days"]:
                row["days"] = (row["days"] + [day])[-10:]
                if len(seq) > 200:                              # forget the oldest patterns
                    for k in sorted(seq, key=lambda k: seq[k]["days"][-1])[:50]:
                        seq.pop(k)
                self._save()

    def suggestion(self) -> tuple[str, list[dict]] | None:
        """A pair of actions worth offering as a shortcut (once), as (description, steps)."""
        seq = self.data.get("seq", {})
        existing = [json.dumps(s["steps"], sort_keys=True) for s in self.data["shortcuts"].values()]
        for sig, row in seq.items():
            if row["offered"] or len(row["days"]) < SEQ_DAYS:
                continue
            steps = [{"tool": n, "args": a} for n, a in json.loads(sig)]
            row["offered"] = True
            self._save()
            if json.dumps(steps, sort_keys=True) in existing:
                continue
            return " then ".join(_step_words(x) for x in steps), steps
        return None

    # ---- running ---------------------------------------------------------------------------------------------
    async def run(self, j, sc: dict) -> str:
        """Runs a shortcut's steps with the assistant `j`. Returns what happened, in a sentence or two."""
        from tools import is_failure
        from jobs import Job
        done, said = 0, []
        t0 = time.monotonic()
        self.running = True
        try:
            for i, s in enumerate(sc["steps"], 1):
                if "wait" in s:
                    await asyncio.sleep(s["wait"])
                elif "say" in s:
                    if hasattr(j, "say"):                       # the local brain speaks it itself
                        j.say(s["say"])
                    else:                                       # Gemini speaks what the tool result tells it to
                        said.append(s["say"])
                        j.caption("rose", s["say"], new=True)
                else:
                    out = await j.run_tool(s["tool"], dict(s["args"]), SimpleNamespace(id=None, name=s["tool"]))
                    text = "" if isinstance(out, Job) else str(out)
                    if text.startswith("NEEDS APPROVAL"):
                        analytics.record("shortcut", sc["phrase"], False, (time.monotonic() - t0) * 1000, "needs approval")
                        return (f"Stopped at step {i} of \"{sc['phrase']}\" ({s['tool'].replace('_', ' ')}): it needs your "
                                f"approval first. {text[:160]}")
                    if is_failure(text):
                        analytics.record("shortcut", sc["phrase"], False, (time.monotonic() - t0) * 1000, text[:100])
                        return (f"Stopped at step {i} of \"{sc['phrase']}\": {s['tool'].replace('_', ' ')} failed "
                                f"({text.splitlines()[0][:100] if text else 'no answer'}).")
                done += 1
        finally:
            self.running = False
        with _lock:
            row = self.data["shortcuts"].get(sc["key"])
            if row:
                row["runs"] += 1
                row["last"] = time.time()
                self._save()
        analytics.record("shortcut", sc["phrase"], True, (time.monotonic() - t0) * 1000)
        import predict
        predict.note_start("shortcut:" + sc["phrase"])
        out = sc.get("say") or f"Done, sir. {sc['phrase']}: {done} step{'s' if done != 1 else ''}."
        return out + (" Say this to him: " + " ".join(said) if said else "")


store = Shortcuts()

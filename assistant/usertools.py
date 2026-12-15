"""Tools ROSE writes for his tasks. He describes one ("a tool that renames my screenshots by date"); a cloud model
writes a small Python script for it, with a test, and ROSE saves it as a draft and tells him what it does. Nothing
runs until he approves it: then its test runs once, and if that works it's ready, used by name from then on (and in
voice shortcuts). He can change it ("make it skip PNGs") or remove it.

Each tool is a script in ~/.local/share/rose/tools/<name>.py that reads its arguments as JSON on stdin and prints
its answer; it runs as him, in his home folder, for at most a minute, like a command he'd run himself. A script that
deletes files, uses sudo, formats disks, or touches ROSE's own files and keys is refused before it's ever saved (it
can move things to the trash with `gio trash`). The same checks run again on every change.
"""
import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import config

log = logging.getLogger("rose.usertools")
DIR = Path(os.environ.get("ROSE_USERTOOLS") or config.DATA_DIR / "tools")
INDEX = DIR / "tools.json"
RUN_S = 60
MAX_TOOLS = 50
_lock = threading.Lock()

FORBIDDEN = [
    (r"\bsudo\b|\bpkexec\b|\bdoas\b", "uses sudo"),
    (r"\brm\s+-[a-z]*[rf]|\bos\.(remove|unlink|rmdir)\b|\bshutil\.rmtree\b|\.unlink\(|\.rmdir\(|\bsend2trash\b",
     "deletes files (it may move them to the trash with `gio trash` instead)"),
    (r"\bmkfs\b|\bdd\s+if=|\bwipefs\b|\bfdisk\b|\bparted\b|\bshred\b", "touches disks"),
    (r"\.ssh\b|\.gnupg\b|id_rsa|id_ed25519|authorized_keys|\.env\b|keyring|passwords?\.txt", "reads keys or secrets"),
    (r"\.local/share/rose|\.local/state/rose|Projects/ROSE|rose/assistant", "touches ROSE's own files"),
    (r"\bchmod\s+[0-7]*7[0-7]*\s+/|\bchown\b|/etc/|systemctl\s+(?!--user)|\breboot\b|\bshutdown\b|\bpoweroff\b",
     "changes the system"),
    (r"\bcurl\b[^|\n]*\|\s*(ba)?sh|\bwget\b[^|\n]*\|\s*(ba)?sh|\beval\(|\bexec\(", "runs code it downloads or builds"),
]
NAME = re.compile(r"^[a-z][a-z0-9_]{2,30}$")

WRITE_PROMPT = """Write a small, careful Python 3 script that does this task on his Linux PC (Omarchy, Hyprland, bash):
{task}
{change}
Rules: read the arguments as one JSON object from stdin (json.load(sys.stdin); missing keys get sensible defaults);
print a short plain-English result for him (what was done, or what was found); exit 0 on success, 1 with a short
reason on failure. Standard library only (subprocess for normal command-line tools is fine). Work in his home folder.
Never delete anything (move to the trash with `gio trash` if the task needs removing), never use sudo, never touch
~/.ssh, keys, passwords, /etc or system services. Be safe to run twice. If a dry_run argument is true, change nothing
and print what it would do.
Reply with JSON only:
{{"name": "snake_case_name", "summary": "one sentence: what it does", "params": {{"arg": "what it is"}},
  "test_args": {{...arguments for a harmless test run, with "dry_run": true...}}, "code": "the whole script"}}"""


def _load() -> dict:
    try:
        d = json.loads(INDEX.read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(d: dict):
    DIR.mkdir(parents=True, exist_ok=True)
    os.chmod(DIR, 0o700)
    tmp = INDEX.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1))
    tmp.replace(INDEX)


def check_code(code: str) -> str:
    """'' if the script is acceptable, else why it isn't."""
    if not code or len(code) > 20000:
        return "it's empty or too long"
    try:
        compile(code, "<tool>", "exec")
    except SyntaxError as e:
        return f"it doesn't parse ({e.msg}, line {e.lineno})"
    for pat, why in FORBIDDEN:
        if re.search(pat, code, re.I):
            return why
    return ""


def _ask_model(client, models: list[str], prompt: str) -> dict | None:
    import privacy
    if client is None or privacy.offline():
        return None
    privacy.record("gemini-text", "write a tool")
    from google.genai import types
    cfg = types.GenerateContentConfig(response_mime_type="application/json", temperature=0.2)
    for m in models:
        try:
            d = json.loads(client.models.generate_content(model=m, contents=prompt, config=cfg).text or "null")
            if isinstance(d, dict) and d.get("code"):
                return d
        except Exception:                                            # noqa: BLE001
            continue
    return None


def _store(name: str, d: dict, task: str) -> str:
    why = check_code(d["code"])
    if why:
        return f"error: I won't save that tool: {why}. Describe it another way?"
    params = d.get("params") if isinstance(d.get("params"), dict) else {}
    test = d.get("test_args") if isinstance(d.get("test_args"), dict) else {"dry_run": True}
    test.setdefault("dry_run", True)
    with _lock:
        idx = _load()
        if name not in idx and len(idx) >= MAX_TOOLS:
            return f"error: {MAX_TOOLS} tools already; remove one first"
        DIR.mkdir(parents=True, exist_ok=True)
        (DIR / f"{name}.py").write_text(d["code"])
        idx[name] = {"name": name, "task": task[:400], "summary": str(d.get("summary", ""))[:200],
                     "params": {str(k)[:30]: str(v)[:100] for k, v in list(params.items())[:10]}, "test_args": test,
                     "status": "draft", "made": time.time(), "runs": idx.get(name, {}).get("runs", 0)}
        _save(idx)
    p = idx[name]
    args = ", ".join(f"{k} ({v})" for k, v in p["params"].items()) or "no arguments"
    return (f"Drafted the tool \"{name}\": {p['summary']} Arguments: {args}. It runs only after he approves it "
            f"(tell him what it does in a sentence and ask; on yes, call make_tool action=approve name={name}).")


def create(client, models: list[str], task: str, name: str = "") -> str:
    task = re.sub(r"\s+", " ", task or "").strip()
    if len(task) < 8:
        return "error: describe what the tool should do"
    d = _ask_model(client, models, WRITE_PROMPT.format(task=task, change=""))
    if not d:
        return "error: I couldn't write it right now (no cloud model, or offline mode)"
    name = re.sub(r"[^a-z0-9_]", "_", (name or d.get("name") or "").strip().lower())[:30].strip("_")
    if not NAME.match(name or ""):
        return "error: it needs a short name (letters, numbers, underscores)"
    return _store(name, d, task)


def change(client, models: list[str], name: str, what: str) -> str:
    t = _load().get(name)
    if not t:
        return f"error: no tool called {name}"
    old = (DIR / f"{name}.py").read_text()
    d = _ask_model(client, models, WRITE_PROMPT.format(task=t["task"], change=f"Change the current version this way: "
                                                       f"{what}\nCurrent version:\n{old}"))
    if not d:
        return "error: I couldn't change it right now"
    return _store(name, d, t["task"] + f" (changed: {what})"[:200])


def _exec(name: str, args: dict, timeout: int = RUN_S) -> tuple[bool, str]:
    path = DIR / f"{name}.py"
    code = path.read_text()
    why = check_code(code)                                   # the file might have been edited by hand since
    if why:
        return False, f"refused: the script {why}"
    try:
        r = subprocess.run([sys.executable, "-I", str(path)], input=json.dumps(args), capture_output=True, text=True,
                           timeout=timeout, cwd=str(Path.home()))
    except subprocess.TimeoutExpired:
        return False, f"it took longer than {timeout} s and was stopped"
    out = (r.stdout.strip() or r.stderr.strip())[-3000:]
    return r.returncode == 0, out or ("done" if r.returncode == 0 else f"exit {r.returncode}")


def approve(name: str) -> str:
    t = _load().get(name)
    if not t:
        return f"error: no tool called {name}"
    ok, out = _exec(name, t["test_args"])
    with _lock:
        idx = _load()
        idx[name]["status"] = "ready" if ok else "draft"
        idx[name]["last_test"] = out[:300]
        _save(idx)
    return (f"Approved and tested \"{name}\" (a dry run): {out[:400]}. It's ready; say its name to use it." if ok else
            f"The test run failed: {out[:400]}. It stays a draft; I can fix it (make_tool action=change).")


def run(name: str, args: dict | None = None) -> str:
    t = _load().get(name)
    if not t:
        return f"error: no tool called {name}" + (f"; tools: {', '.join(_load())}" if _load() else "")
    if t["status"] != "ready":
        return f"error: \"{name}\" isn't approved yet: tell him what it does and ask (make_tool action=approve)"
    ok, out = _exec(name, args or {})
    with _lock:
        idx = _load()
        idx[name]["runs"] = idx[name].get("runs", 0) + 1
        idx[name]["last"] = time.time()
        _save(idx)
    return out if ok else f"error: {out}"


def show(name: str) -> str:
    t = _load().get(name)
    if not t:
        return f"error: no tool called {name}"
    code = (DIR / f"{name}.py").read_text()
    return (f"{name} ({t['status']}): {t['summary']} Asked for: {t['task']}. Arguments: "
            f"{', '.join(t['params']) or 'none'}. {len(code.splitlines())} lines of Python at {DIR / (name + '.py')}.")


def remove(name: str) -> str:
    with _lock:
        idx = _load()
        if name not in idx:
            return f"error: no tool called {name}"
        idx.pop(name)
        _save(idx)
        try:
            (DIR / f"{name}.py").rename(DIR / f".{name}.py.removed")    # kept aside, not deleted
        except OSError:
            pass
    return f"Removed the tool \"{name}\"."


def listing() -> str:
    idx = _load()
    if not idx:
        return "No tools of your own yet. Describe one: \"make a tool that …\"."
    return "Your tools: " + "; ".join(f"{t['name']} ({t['status']}): {t['summary']}" for t in idx.values())


def prompt_block() -> str:
    ready = [t for t in _load().values() if t["status"] == "ready"]
    return ("HIS OWN TOOLS (run with use_tool name=…, args=…): " +
            "; ".join(f"{t['name']}: {t['summary']}" for t in ready)) if ready else ""

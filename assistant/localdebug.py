"""Debugging that happens on this machine, with the real thing in front of it.

ROSE used to answer "debug this" by asking you to read the error out. Now it can run the failing command itself, in the
project's folder, and read what comes back: Python tracebacks, pytest, Node and TypeScript errors, Rust and Go builds,
gcc-style lines. It pulls out where each failure is (file, line, message), reads the code around it, asks git who last
touched those files, and keeps the whole log on disk. `diagnose` then hands all of that to the best coding agent on this
machine with an instruction to find the cause and propose the smallest fix without changing anything.

Nothing here edits a file. Running the command goes through the same approval rules as any other command (anything that
installs, deletes or changes the system is asked about first). Reading code is limited to your home folder and the
project, and never opens keys, tokens or .env files.
"""
import asyncio
import logging
import os
import re
import signal
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

import analytics
import config

log = logging.getLogger("rose.localdebug")
LOG_DIR = Path(os.environ.get("ROSE_DEBUG_DIR") or config.STATE_DIR / "debug")
MAX_OUTPUT = 400_000              # bytes kept of a run; the rest is read and dropped
MAX_FINDINGS = 8
EXCERPT_RADIUS = 3
KEEP_LOGS = 30
SECRET = re.compile(r"(^\.env|\.pem$|\.key$|id_(?:rsa|ed25519|ecdsa)|\.kdbx$|credentials|secrets?\.|\.netrc|\.pgpass|"
                    r"token|\.ssh/|\.gnupg/|\.aws/)", re.I)
THIRD_PARTY = ("/site-packages/", "/dist-packages/", "/node_modules/", "/lib/python", "/.cargo/", "/rustc/", "/usr/lib/",
               "<frozen", "/.venv/", "/.rustup/")

PY_FRAME = re.compile(r'^\s*File "([^"]+)", line (\d+)(?:, in (.+))?$')
PY_ERR = re.compile(r"^([A-Za-z_][\w.]*(?:Error|Exception|Exit|Interrupt|Failure)): ?(.*)$")
TS = re.compile(r"^(.+?)\((\d+),(\d+)\): (?:error) (TS\d+): (.*)$")
RUST_HEAD = re.compile(r"^(error(?:\[E\d+\])?|warning): (.*)$")
RUST_AT = re.compile(r"^\s*--> (.+?):(\d+):(\d+)")
GENERIC = re.compile(r"^(\.{0,2}/?[\w@./+-]+\.[A-Za-z]{1,5}):(\d+)(?::(\d+))?: (?:(?:fatal )?error:? ?)?(\S.*)$")
PYTEST = re.compile(r"^FAILED (\S+?)(?: - (.*))?$")
NODE_NOT_OK = re.compile(r"^\s*not ok \d+ - (.*)$")
NODE_AT = re.compile(r"^\s*at (?:.*? \()?(.+?):(\d+):(\d+)\)?$")
JS_ERR = re.compile(r"^(?:Uncaught )?((?:\w+)?Error|AssertionError(?: \[\w+\])?): ?(.*)$")
OWN_FAIL = re.compile(r"^FAIL[: ] ?(.*)$")


@dataclass
class Finding:
    kind: str                     # traceback | test | compile | error
    message: str
    file: str = ""
    line: int = 0
    where: str = ""               # the function, when known
    frames: list[tuple[str, int]] = field(default_factory=list)

    def label(self) -> str:
        loc = f"{Path(self.file).name}:{self.line}" if self.file and self.line else (Path(self.file).name if self.file else "")
        return f"{loc} {self.message}".strip()[:160]


def _inner(frames: list[tuple[str, int, str]]) -> tuple[str, int, str] | None:
    """The innermost frame that is the project's own, else the innermost."""
    mine = [f for f in frames if not any(t in f[0] for t in THIRD_PARTY)]
    return (mine or frames or [None])[-1]


def parse(text: str) -> list[Finding]:
    """Where things went wrong in a command's output."""
    lines = (text or "").replace("\r", "").split("\n")
    out: list[Finding] = []
    i = 0
    while i < len(lines):
        ln = lines[i]
        if ln.startswith("Traceback (most recent call last):"):
            frames, j = [], i + 1
            while j < len(lines) and (lines[j].startswith((" ", "\t")) or not lines[j].strip()):
                m = PY_FRAME.match(lines[j])
                if m:
                    frames.append((m.group(1), int(m.group(2)), (m.group(3) or "").strip()))
                j += 1
            msg = lines[j].strip() if j < len(lines) else ""
            inner = _inner(frames)
            out.append(Finding("traceback", msg if PY_ERR.match(msg) else (msg or "a traceback"),
                               inner[0] if inner else "", inner[1] if inner else 0,
                               inner[2] if inner else "", [(f[0], f[1]) for f in frames]))
            i = j
        elif m := TS.match(ln):
            out.append(Finding("compile", f"{m.group(4)}: {m.group(5)}", m.group(1), int(m.group(2))))
        elif (m := RUST_HEAD.match(ln)) and m.group(1).startswith("error"):
            at = next((RUST_AT.match(x) for x in lines[i + 1:i + 4] if RUST_AT.match(x)), None)
            out.append(Finding("compile", m.group(2), at.group(1) if at else "", int(at.group(2)) if at else 0))
        elif m := PYTEST.match(ln):
            node = m.group(1).split("::")
            out.append(Finding("test", f"{'::'.join(node[1:]) or node[0]}: {m.group(2) or 'failed'}", node[0], 0))
        elif m := NODE_NOT_OK.match(ln):
            out.append(Finding("test", m.group(1).strip()))
        elif m := OWN_FAIL.match(ln):
            out.append(Finding("test", m.group(1).strip()[:160] or "a check failed"))
        elif m := JS_ERR.match(ln):
            at = next((NODE_AT.match(x) for x in lines[i + 1:i + 12] if NODE_AT.match(x)
                       and not any(t in x for t in THIRD_PARTY) and "node:internal" not in x), None)
            out.append(Finding("error", f"{m.group(1)}: {m.group(2)}".strip(": "), at.group(1).replace("file://", "") if at else "",
                               int(at.group(2)) if at else 0))
        elif (m := GENERIC.match(ln)) and not ln.startswith(("http", "  ")):
            msg = m.group(4)
            if re.search(r"error|undefined|cannot|expected|unexpected|not found|mismatch|invalid|failed|unused|undeclared", msg, re.I):
                out.append(Finding("compile", msg[:160], m.group(1), int(m.group(2))))
        i += 1
    seen, unique = set(), []
    for f in out:
        key = (f.file, f.line, f.message[:60])
        if key not in seen:
            seen.add(key)
            unique.append(f)
    return unique[:MAX_FINDINGS]


# ---- reading code ---------------------------------------------------------------------------------------------
def readable(path: str, cwd: str = "") -> Path | None:
    """The file if it is safe to show: inside his home or the project, not a secret, small."""
    try:
        p = Path(path)
        if not p.is_absolute():
            p = Path(cwd or ".") / p
        p = p.resolve()
        roots = [Path.home().resolve()] + ([Path(cwd).resolve()] if cwd else [])
        if not p.is_file() or not any(p == r or r in p.parents for r in roots):
            return None
        if SECRET.search(str(p.relative_to(Path.home().resolve())) if Path.home().resolve() in p.parents else p.name):
            return None
        return p if p.stat().st_size < 2_000_000 else None
    except (OSError, ValueError):
        return None


def excerpt(path: str, line: int, cwd: str = "", radius: int = EXCERPT_RADIUS) -> str:
    p = readable(path, cwd)
    if not p or line < 1:
        return ""
    try:
        src = p.read_text(errors="replace").splitlines()
    except OSError:
        return ""
    a, b = max(1, line - radius), min(len(src), line + radius)
    return "\n".join(f"{'>' if n == line else ' '} {n:4d}  {src[n - 1][:140]}" for n in range(a, b + 1))


def recent_changes(files: list[str], cwd: str) -> str:
    """Who last touched these files, per git (nothing when it isn't a repository)."""
    out = []
    for f in dict.fromkeys(files):
        p = readable(f, cwd)
        if not p:
            continue
        try:
            r = subprocess.run(["git", "-C", str(p.parent), "log", "-2", "--format=%h %s (%ar)", "--", p.name],
                               capture_output=True, text=True, timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            return ""
        if r.returncode == 0 and r.stdout.strip():
            out.append(f"{p.name}: " + " | ".join(r.stdout.strip().splitlines()))
        if len(out) >= 4:
            break
    return "\n".join(out)


# ---- running things -------------------------------------------------------------------------------------------
@dataclass
class Report:
    command: str
    cwd: str
    code: int | None              # None: it did not finish (timed out)
    seconds: float
    output: str
    findings: list[Finding]
    log: str = ""
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return self.code == 0 and not self.timed_out

    def tail(self, n: int = 20, chars: int = 2200) -> str:
        return "\n".join(self.output.strip().splitlines()[-n:])[-chars:]

    def summary(self, with_code: bool = True) -> str:
        head = (f"Timed out after {self.seconds:.0f} s" if self.timed_out else
                f"Exit {self.code} after {self.seconds:.1f} s" if self.code else f"Succeeded in {self.seconds:.1f} s")
        if self.ok and not self.findings:
            return f"{head}: {self.command[:80]}. Nothing failed. Log: {self.log}"
        lines = [f"{head}: {self.command[:80]}."]
        if self.findings:
            lines.append(f"{len(self.findings)} problem{'s' if len(self.findings) != 1 else ''}:")
            for n, f in enumerate(self.findings, 1):
                lines.append(f"{n}. {f.label()}")
                if with_code and n <= 3 and f.file and f.line:
                    ex = excerpt(f.file, f.line, self.cwd)
                    if ex:
                        lines.append(ex)
        else:
            lines.append("No recognisable error line; the end of the output:\n" + self.tail(12, 1200))
        lines.append(f"Full log: {self.log}")
        return "\n".join(lines)


def _log_path(command: str) -> Path:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^\w]+", "-", command.lower()).strip("-")[:30] or "run"
    p = LOG_DIR / f"{time.strftime('%Y%m%d-%H%M%S')}-{slug}.log"
    old = sorted(LOG_DIR.glob("*.log"))[:-KEEP_LOGS]
    for f in old:
        try:
            f.unlink()
        except OSError:
            pass
    return p


async def run(command: str, cwd: str = "", timeout: int = 300) -> Report:
    """Runs `command` in `cwd` (a shell, as he would), reads what it prints, and finds the failures in it."""
    command = (command or "").strip()
    if not command:
        raise ValueError("what should I run?")
    cwd = os.path.expanduser(cwd or "") or str(Path.cwd())
    if not Path(cwd).is_dir():
        raise ValueError(f"{cwd} isn't a folder")
    timeout = max(5, min(int(timeout or 300), 1800))
    t0 = time.monotonic()
    proc = await asyncio.create_subprocess_shell(
        command, cwd=cwd, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT, start_new_session=True)
    chunks, size, timed_out = [], 0, False

    async def drain():
        nonlocal size
        while True:
            b = await proc.stdout.read(65536)
            if not b:
                return
            if size < MAX_OUTPUT:
                chunks.append(b[:MAX_OUTPUT - size])
            size += len(b)

    try:
        await asyncio.wait_for(asyncio.gather(drain(), proc.wait()), timeout)
    except asyncio.TimeoutError:
        timed_out = True
        try:
            os.killpg(proc.pid, signal.SIGTERM)
            await asyncio.sleep(1.5)
            if proc.returncode is None:
                os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            await asyncio.wait_for(proc.wait(), 5)
        except asyncio.TimeoutError:
            pass
    text = b"".join(chunks).decode("utf-8", "replace")
    if size > MAX_OUTPUT:
        text += f"\n[…{size - MAX_OUTPUT} more bytes not kept]"
    seconds = time.monotonic() - t0
    path = _log_path(command)
    try:
        path.write_text(f"$ {command}\n# in {cwd}\n\n{text}")
    except OSError:
        path = Path("(not saved)")
    rep = Report(command, cwd, None if timed_out else proc.returncode, seconds, text, parse(text), str(path), timed_out)
    analytics.record("debug", "run", rep.ok, seconds * 1000, command[:80])
    return rep


UNIT = re.compile(r"^[\w@.:-]{1,80}$")


def logs(unit: str = "", since: str = "1 hour ago", lines: int = 120) -> str:
    """The warnings and errors a service logged lately (user units first, then system), newest last. Read-only."""
    unit = (unit or "rose").strip()
    if unit.endswith(".service"):
        unit = unit[:-8]
    if not UNIT.match(unit):
        return "error: that isn't a service name"
    since = since if re.fullmatch(r"[\w :+-]{1,40}", since or "") else "1 hour ago"
    lines = max(10, min(int(lines or 120), 400))
    for scope in (["--user"], []):
        try:
            r = subprocess.run(["journalctl", *scope, "-u", unit, "--since", since, "-n", str(lines), "-p", "warning",
                                "--no-pager", "-o", "short-iso"], capture_output=True, text=True, timeout=15)
        except (OSError, subprocess.TimeoutExpired):
            return "error: couldn't read the journal"
        body = "\n".join(x for x in r.stdout.splitlines() if x.strip() and not x.startswith("-- "))
        if body:
            findings = parse(body)
            extra = ("\nIn it: " + "; ".join(f.label() for f in findings[:4])) if findings else ""
            return f"{unit} ({'user' if scope else 'system'} unit), warnings and errors since {since}:\n{body[-3500:]}{extra}"
    return f"{unit} logged no warnings or errors since {since} (or there is no such unit)."


def trace(text: str, cwd: str = "") -> str:
    """A pasted or on-screen error, explained as where it happened with the code around it."""
    findings = parse(text)
    if not findings:
        return "I can't find an error location in that text."
    lines = []
    for n, f in enumerate(findings[:4], 1):
        lines.append(f"{n}. {f.label()}")
        if f.file and f.line:
            ex = excerpt(f.file, f.line, cwd)
            if ex:
                lines.append(ex)
        if len(f.frames) > 1:
            lines.append("   call chain: " + " -> ".join(f"{Path(p).name}:{ln}" for p, ln in f.frames[-5:]))
    changes = recent_changes([f.file for f in findings if f.file], cwd)
    if changes:
        lines.append("Last changed:\n" + changes)
    return "\n".join(lines)


def build_prompt(rep: Report | None, text: str, cwd: str, question: str = "") -> str:
    parts = ["You are debugging on the user's own computer. FIND THE ROOT CAUSE and propose the smallest fix. Do NOT edit, "
             "create or delete any file, and do not run anything that changes the system: read, search and run read-only "
             "checks only.", f"Project folder: {cwd}"]
    if question:
        parts.append(f"What he asked: {question}")
    findings = rep.findings if rep else parse(text)
    if rep:
        parts.append(f"Command: {rep.command}\nResult: {'timed out' if rep.timed_out else 'exit ' + str(rep.code)} after {rep.seconds:.1f} s")
    for n, f in enumerate(findings[:5], 1):
        block = f"Problem {n}: {f.label()}"
        ex = excerpt(f.file, f.line, cwd, 6) if f.file and f.line else ""
        parts.append(block + (f"\n{ex}" if ex else ""))
    changes = recent_changes([f.file for f in findings if f.file], cwd)
    if changes:
        parts.append("Recent history of those files:\n" + changes)
    out = rep.tail(40, 4000) if rep else text[-4000:]
    if out:
        parts.append("Output (end):\n" + out)
    parts.append("Answer in this order, briefly, in plain sentences he can hear: 1) the cause in one sentence; 2) the evidence "
                 "(file and line); 3) the exact change to make, as a small diff; 4) how to check it worked.")
    return "\n\n".join(parts)


async def diagnose(command: str = "", text: str = "", cwd: str = "", question: str = "", timeout: int = 300) -> str:
    """Runs the command (if given), gathers the context, and has the best coding agent on this machine read it."""
    import cli_adapter
    cwd = os.path.expanduser(cwd or "") or str(Path.cwd())
    rep = await run(command, cwd, timeout) if command.strip() else None
    if rep and rep.ok and not rep.findings:
        return rep.summary()
    prompt = build_prompt(rep, text, cwd, question)
    cli = cli_adapter.best_cli()
    r = await cli_adapter.run_task(prompt, cli=cli, workdir=cwd, timeout=300)
    analytics.record("debug", "diagnose", r.ok, r.duration * 1000, cli)
    head = rep.summary(with_code=False) + "\n\n" if rep else ""
    if not r.ok:
        return f"{head}{(rep or Report('', cwd, 0, 0, text, parse(text))).summary()}\n\n(No agent could analyse it: {r.error[:120]})"
    return f"{head}Diagnosis by {r.cli}:\n{r.output.strip()[:3500]}"


# ---- watching something that is already running ------------------------------------------------------------------
def _pids(target: str) -> list[int]:
    t = (target or "").strip()
    if t.isdigit():
        return [int(t)] if _alive(int(t)) else []
    if not re.fullmatch(r"[\w .:/+-]{2,80}", t):
        return []
    r = subprocess.run(["pgrep", "-f", "-u", str(os.getuid()), t], capture_output=True, text=True, timeout=5)
    me = {os.getpid(), os.getppid()}
    return [int(p) for p in r.stdout.split() if p.isdigit() and int(p) not in me]


def _alive(pid: int) -> bool:
    """Running, and not a finished process waiting for its parent to collect it (a zombie)."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return False
    return stat.rsplit(")", 1)[-1].split()[0] not in ("Z", "X")


async def watch(target: str, max_hours: float = 3.0) -> str:
    """Waits until a running process (a build, a test run, a download: by its name, words of its command, or pid)
    has ended. Its exit code belongs to the terminal that started it, so only the end is reported."""
    pids = await asyncio.to_thread(_pids, target)
    if not pids:
        return f"error: nothing called {target} is running"
    t0 = time.monotonic()
    while time.monotonic() - t0 < max_hours * 3600:
        alive = [p for p in pids if _alive(p)]
        if not alive:
            mins = (time.monotonic() - t0) / 60
            analytics.record("debug", "watch", True, mins * 60000, target[:80])
            return f"{target} has finished (watched for {mins:.0f} min)."
        await asyncio.sleep(2)
    return f"{target} is still running after {max_hours:g} hours; I stopped watching."


# ---- reviewing changes before a commit ---------------------------------------------------------------------------------
RISKS = [
    (re.compile(r"(?:AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----|(?:api[_-]?key|secret|token|password)\s*[:=]\s*['\"][^'\"]{8,})", re.I),
     "what looks like a secret (a key, token or password)"),
    (re.compile(r"^(?:<{7}|>{7}|={7})(?:\s|$)", re.M), "a leftover merge-conflict marker"),
    (re.compile(r"\brm\s+-rf\s+/(?:\s|$)|\bchmod\s+777\b"), "a dangerous shell command"),
    (re.compile(r"\b(?:breakpoint\(\)|pdb\.set_trace\(\)|debugger;)"), "a debugger breakpoint"),
]


def _git(cwd: str, *args: str, timeout: float = 20) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, timeout=timeout)


def review(cwd: str = "") -> str:
    """What changed since the last commit (staged and not), and what looks risky in it. Read-only."""
    cwd = os.path.expanduser(cwd or "") or str(Path.cwd())
    if _git(cwd, "rev-parse", "--is-inside-work-tree").returncode != 0:
        return f"error: {cwd} isn't a git project"
    stat = _git(cwd, "diff", "HEAD", "--stat").stdout.strip()
    untracked = [f for f in _git(cwd, "ls-files", "--others", "--exclude-standard").stdout.splitlines() if f][:20]
    if not stat and not untracked:
        return "Nothing has changed since the last commit."
    diff = _git(cwd, "diff", "HEAD", "-U0", timeout=30).stdout
    added = "\n".join(l[1:] for l in diff.splitlines() if l.startswith("+") and not l.startswith("+++"))
    removed = sum(1 for l in diff.splitlines() if l.startswith("-") and not l.startswith("---"))
    flags = [why for rx, why in RISKS if rx.search(added)]
    for f in untracked:
        if SECRET.search(f):
            flags.append(f"a new file that may hold secrets ({f})")
    if removed > 300:
        flags.append(f"{removed} lines removed")
    todos = len(re.findall(r"\b(?:TODO|FIXME|XXX)\b", added))
    if todos:
        flags.append(f"{todos} new TODO/FIXME")
    last = stat.splitlines()[-1].strip() if stat else ""
    out = [f"Changes: {last or 'only new files'}" + (f"; {len(untracked)} new file(s): {', '.join(untracked[:6])}" if untracked else "")]
    out.append("Look out for: " + "; ".join(flags) + "." if flags else "Nothing risky stood out.")
    files = [l.split("|")[0].strip() for l in stat.splitlines()[:-1]][:10]
    if files:
        out.append("Files: " + ", ".join(files))
    return "\n".join(out)


# ---- fix and verify ----------------------------------------------------------------------------------------------
FIX_PROMPT = ("Fix this failure with the smallest change that makes the command pass. Edit the project's files directly. "
              "Do not commit, do not install or remove anything, do not change tests to make them pass, and do not touch "
              "files unrelated to the failure. Then say in two sentences what you changed and why.")


async def fix(command: str, cwd: str = "", timeout: int = 300) -> str:
    """Runs the command; if it fails, a coding agent changes the code on a new branch, the command runs again, and the
    change is kept (committed on that branch) only if it now passes. His own branch and files are left as they were."""
    import cli_adapter
    cwd = os.path.expanduser(cwd or "") or str(Path.cwd())
    if _git(cwd, "rev-parse", "--is-inside-work-tree").returncode != 0:
        return f"error: {cwd} isn't a git project, so a fix can't be tried safely on a branch"
    if _git(cwd, "status", "--porcelain").stdout.strip():
        return "error: the project has uncommitted changes; commit or stash them first, so the fix can't mix with your work"
    first = await run(command, cwd, timeout)
    if first.ok:
        return f"It already passes: {first.summary(with_code=False)}"
    home = _git(cwd, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    branch = f"rose/fix-{time.strftime('%Y%m%d-%H%M%S')}"
    if _git(cwd, "switch", "-c", branch).returncode != 0:
        return "error: couldn't make a branch for the fix"

    def back(keep: bool):
        if not keep:
            _git(cwd, "reset", "--hard", "-q")
            _git(cwd, "clean", "-fdq")                         # only what the agent added: the tree was clean before
        _git(cwd, "switch", "-q", home)
        if not keep:
            _git(cwd, "branch", "-D", "-q", branch)

    try:
        prompt = FIX_PROMPT + "\n\n" + build_prompt(first, "", cwd).split("Answer in this order", 1)[0]
        r = await cli_adapter.run_task(prompt, cli=cli_adapter.best_cli(), workdir=cwd, timeout=600)
        if not r.ok:
            back(False)
            return f"No agent could make a fix ({r.error[:120]}). Nothing was changed."
        if not _git(cwd, "status", "--porcelain").stdout.strip():
            back(False)
            return f"The agent found no change to make. Its answer: {r.output.strip()[:400]}"
        second = await run(command, cwd, timeout)
        if not second.ok:
            back(False)
            analytics.record("debug", "fix", False, 0, command[:80])
            return (f"The agent's fix didn't make it pass ({second.summary(with_code=False).splitlines()[0]}), so I threw it "
                    f"away. Your code is as it was. What it tried: {r.output.strip()[:300]}")
        _git(cwd, "add", "-A")
        _git(cwd, "commit", "-q", "-m", f"ROSE fix: {command[:60]}\n\n{r.output.strip()[:600]}")
        changed = _git(cwd, "show", "--stat", "--format=", "HEAD").stdout.strip().splitlines()
        back(True)
        analytics.record("debug", "fix", True, 0, command[:80])
        return (f"Fixed and checked: the command passes now. The change is committed on the branch {branch} "
                f"({changed[-1].strip() if changed else 'see git'}); you are still on {home}. Merge it with: "
                f"git merge {branch}. What changed: {r.output.strip()[:400]}")
    except Exception:
        back(False)
        raise

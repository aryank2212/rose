"""Rose 1.1 glue for the kit's homelab, developer and safety parts (team homelab).

* anton: the kit's homelab features (threat board, docker deck, log detective, backup guardian, full diagnostic,
  power bill, smart home, ...) all reach anton through the kit's ``homelab`` skill. When Rose already knows anton
  (MACHINES=anton=user@host|user@host2 or ANTON_HOST in her .env, with SSH_KEYS), the kit uses that same setup, so
  there is one place to set it. Without it the kit's own [homelab] settings are used, as before.
* self-upgrade: Rose 1.x is a git clone of aryank2212/rose on the rose-core branch (e.g. ~/apps/rose-1.0.0). The kit
  checks that branch and tells him; updating is a fast-forward pull of rose-core only, after his Allow. It never
  touches main, never switches branches and never restarts Rose.
* safety: secrets are blanked out of everything the kit logs, records, shows or says.

Nothing here reads a .env or key file: Rose's own settings are already in memory (config / the environment).
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
from pathlib import Path
from typing import Any, Awaitable, Callable

log = logging.getLogger("rose.kit.homelab")

SSH_OPTS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=6"]
DEFAULT_HA_URL = "http://anton:8123"
CORE_BRANCH = "rose-core"


# ---- anton: one source of truth ----------------------------------------------------------------------
Runner = Callable[[list, float], Awaitable[tuple[int, str]]]


async def _run_argv(argv: list, timeout: float) -> tuple[int, str]:
    try:
        proc = await asyncio.create_subprocess_exec(*argv, stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.STDOUT,
                                                    stdin=asyncio.subprocess.DEVNULL)
    except FileNotFoundError:
        return 127, "ssh isn't installed on this computer."
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        return 124, ""
    return proc.returncode or 0, out.decode(errors="replace").strip()


class AntonLink:
    """SSH to anton the way Rose does it: her addresses for it (tried in order, the one that answered is kept)
    and her key files."""

    def __init__(self, name: str, targets: list[str], keys: list[str] | None = None, source: str = "",
                 runner: Runner | None = None) -> None:
        self.name = name
        self.targets = [t for t in targets if t]
        self.keys = list(keys or [])
        self.source = source
        self.runner = runner or _run_argv
        self.current = self.targets[0] if self.targets else ""

    def argv(self, target: str, command: str) -> list[str]:
        key_opts = [o for k in self.keys if os.path.isfile(k) for o in ("-i", k)]
        return ["ssh", *SSH_OPTS, *key_opts, target, command]

    async def ssh(self, command: str, timeout: float = 20) -> tuple[int, str]:
        """(exit code, output), like the kit homelab skill's own ssh: 127 no ssh, 124 no answer in time,
        255 can't connect. Each address is tried in turn while the last one can't connect."""
        if not self.targets:
            return 255, f"Rose has no address for {self.name}."
        order = [self.current] + [t for t in self.targets if t != self.current]
        code, out = 255, ""
        for target in order:
            code, out = await self.runner(self.argv(target, command), timeout)
            if code == 124:
                out = f"{self.name} didn't answer in {int(timeout)} seconds."
            if code != 255 or len(order) == 1:
                if code != 255:
                    self.current = target
                return code, out
        return code, out

    def host_only(self) -> str:
        return self.current.rsplit("@", 1)[-1] if self.current else ""


def _rose_config() -> Any:
    try:
        import config  # Rose's own settings, already loaded from her .env at start
        return config
    except Exception:  # noqa: BLE001 - the kit also runs without Rose (tests, the load check)
        return None


def link_from_rose(host: str = "anton", ssh_user: str = "", cfg: Any = None,
                   runner: Runner | None = None) -> AntonLink | None:
    """anton as Rose knows it, or None when Rose doesn't know it (then the kit's own settings are used).

    The kit's [homelab] host names the machine: a MACHINES entry with that name wins; for "anton" (the default)
    Rose's ANTON_HOST is used when MACHINES has no anton."""
    cfg = cfg if cfg is not None else _rose_config()
    if cfg is None:
        return None
    want = (host or "anton").strip().lower()
    machines = {str(k).strip().lower(): str(v) for k, v in (getattr(cfg, "MACHINES", {}) or {}).items()}
    keys = [str(k) for k in (getattr(cfg, "SSH_KEYS", []) or [])]
    if want in machines:
        targets = [h.strip() for h in machines[want].split("|") if h.strip()]
        if targets:
            return AntonLink(want, targets, keys, f"Rose's MACHINES entry {want}", runner)
    anton_host = str(getattr(cfg, "ANTON_HOST", "") or "").strip()
    if anton_host and want in ("anton", anton_host.lower()):
        target = f"{ssh_user}@{anton_host}" if ssh_user and "@" not in anton_host else anton_host
        return AntonLink("anton", [target], keys, "Rose's ANTON_HOST", runner)
    return None


class RoseMachines:
    """What the kit's homelab skill asks for: the link for the host in its settings (looked up again when the
    settings change)."""

    def __init__(self, cfg: Any = None, runner: Runner | None = None) -> None:
        self.cfg = cfg
        self.runner = runner
        self._cache: dict[tuple[str, str], AntonLink | None] = {}

    def link(self, host: str, ssh_user: str = "") -> AntonLink | None:
        key = ((host or "").strip().lower(), (ssh_user or "").strip())
        if key not in self._cache:
            found = link_from_rose(key[0], key[1], self.cfg, self.runner)
            self._cache[key] = found
            if found is not None:
                log.info("kit homelab uses %s for %s", found.source, found.name)
        return self._cache[key]

    def ha_url(self, url: str, host: str = "anton") -> str:
        """Home Assistant on anton: the kit's default address (http://anton:8123) points at Rose's anton."""
        if (url or "").strip().rstrip("/") != DEFAULT_HA_URL:
            return url
        cfg = self.cfg if self.cfg is not None else _rose_config()
        anton_host = str(getattr(cfg, "ANTON_HOST", "") or "").strip() if cfg is not None else ""
        if anton_host:
            return f"http://{anton_host}:8123"
        link = self.link(host)
        return f"http://{link.host_only()}:8123" if link and link.host_only() else url


# ---- self-upgrade: Rose 1.x, branch rose-core ---------------------------------------------------------
_VERSION_PY = re.compile(r"""^__version__\s*=\s*["']([^"']+)["']""", re.M)
_CHANGELOG = re.compile(r"^##\s+v?(\d+\.\d+(?:\.\d+)*[0-9A-Za-z.+-]*)\b", re.M)


def find_rose_core(start: Path | None = None) -> Path | None:
    """The git clone Rose 1.x runs from: a folder with .git and assistant/rose.py + assistant/kit_host.py, the
    folder this file is in being its assistant/."""
    here = (start or Path(__file__).resolve().parent).resolve()
    for d in (here, *here.parents):
        if (d / ".git").exists():
            a = d / "assistant"
            ok = (a / "rose.py").is_file() and (a / "kit_host.py").is_file() and here.is_relative_to(a.resolve())
            return d if ok else None
    return None


def version_in(text: str, kind: str) -> str | None:
    m = (_VERSION_PY if kind == "py" else _CHANGELOG).search(text or "")
    return m.group(1) if m else None


class RoseCore:
    """Self-upgrade for Rose 1.x. Only checks and tells; the update itself is the kit's install action (asks him),
    and it is a fast-forward pull of rose-core into a clone that is on rose-core."""

    branch = CORE_BRANCH

    def __init__(self, root: Path | None) -> None:
        self.root = root

    def current(self) -> str:
        import rosekit
        return str(rosekit.__version__)

    async def latest(self, repo: str, fetch: Callable[[str], Awaitable[Any]]) -> str:
        raw = f"https://raw.githubusercontent.com/{repo}/{self.branch}"
        for path, kind in (("assistant/rosekit/__init__.py", "py"), ("CHANGELOG.md", "md")):
            try:
                r = await fetch(f"{raw}/{path}")
            except Exception as exc:  # noqa: BLE001 - httpx errors
                raise RuntimeError("I couldn't reach GitHub to check.") from exc
            if getattr(r, "status_code", 0) == 200 and (v := version_in(getattr(r, "text", ""), kind)):
                return v
        raise RuntimeError(f"I couldn't find a version of Rose on {repo}'s {self.branch} branch.")

    async def on_branch(self) -> str:
        if self.root is None:
            return ""
        code, out = await _git(self.root, "rev-parse", "--abbrev-ref", "HEAD")
        return out.strip() if code == 0 else ""

    def argv(self, repo: str) -> list[str]:
        return ["git", "-C", str(self.root), "pull", "--ff-only", f"https://github.com/{repo}.git", self.branch]

    async def plan(self, repo: str) -> tuple[list[str] | None, str]:
        """(argv, how) for the update, or (None, why not)."""
        if self.root is None:
            return None, ("Your Rose folder isn't a git clone of Rose, so I can't update it from here. Clone the "
                          f"{self.branch} branch again when it suits you.")
        branch = await self.on_branch()
        if branch != self.branch:
            return None, (f"Your Rose folder is on the {branch or 'unknown'} branch, not {self.branch}, so I left it "
                          "alone. I only update rose-core.")
        return self.argv(repo), f"git pull --ff-only of {self.branch} in {self.root}"


async def _git(root: Path, *args: str) -> tuple[int, str]:
    try:
        proc = await asyncio.create_subprocess_exec("git", "-C", str(root), *args, stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.STDOUT, stdin=asyncio.subprocess.DEVNULL)
        out, _ = await asyncio.wait_for(proc.communicate(), 20)
    except (FileNotFoundError, asyncio.TimeoutError):
        return 1, ""
    return proc.returncode or 0, out.decode(errors="replace")


# ---- secrets never leave in logs, notes or the activity file -------------------------------------------
_SECRET_NAME = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|PASSWD|PASS|PWD|CREDENTIAL|AUTH)", re.I)
_NOT_SECRET_NAME = re.compile(r"(_SOCK|_PATH|_DIR|_FILE|_HOST|_PORT|_KEYS|^OLDPWD|^PWD)$", re.I)   # paths, places
_SECRET_SHAPES = [
    re.compile(r"\bbot\d{6,}:[A-Za-z0-9_-]{30,}"),                  # Telegram bot token (also inside its URLs)
    re.compile(r"\b(?:ghp|gho|ghs|ghu|ghr)_[A-Za-z0-9]{20,}"),       # GitHub tokens
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{30,}"),                         # Google / Gemini API keys
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),   # JWTs (Home Assistant tokens)
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)"),
]
_SECRET_FIELDS = re.compile(r"(?i)\b(authorization\s*[:=]\s*(?:bearer|token|basic)?\s*|"
                            r"(?:api[_-]?key|access[_-]?token|token|secret|password|passwd)\s*[=:]\s*)"
                            r"(['\"]?)([^\s'\"&,;]{6,})")
MASK = "[hidden]"
_known_sources: list[Callable[[], dict]] = []


def add_secret_source(source: Callable[[], dict]) -> None:
    """A place secret values live in memory (the kit's secrets, ...): their values are blanked out too."""
    _known_sources.append(source)


def _known_values() -> list[str]:
    vals: dict[str, None] = {}
    for name, value in os.environ.items():
        if _SECRET_NAME.search(name) and not _NOT_SECRET_NAME.search(name) and value and len(value.strip()) >= 8:
            vals[value.strip()] = None
    for source in _known_sources:
        try:
            for value in (source() or {}).values():
                if isinstance(value, str) and len(value.strip()) >= 8:
                    vals[value.strip()] = None
        except Exception:  # noqa: BLE001
            continue
    return sorted(vals, key=len, reverse=True)


def redact(text: Any) -> Any:
    """The text with every secret it may hold replaced by [hidden]. Non-strings come back as they are."""
    if not isinstance(text, str) or not text:
        return text
    for value in _known_values():
        if value in text:
            text = text.replace(value, MASK)
    for pat in _SECRET_SHAPES:
        text = pat.sub(MASK, text)
    return _SECRET_FIELDS.sub(lambda m: f"{m.group(1)}{m.group(2)}{MASK}", text)


def redact_obj(obj: Any, depth: int = 0) -> Any:
    if depth > 6:
        return obj
    if isinstance(obj, str):
        return redact(obj)
    if isinstance(obj, dict):
        return {k: (MASK if isinstance(k, str) and _SECRET_NAME.search(k) and isinstance(v, str) and v
                    else redact_obj(v, depth + 1)) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return type(obj)(redact_obj(v, depth + 1) for v in obj)
    return obj


class RedactingFilter(logging.Filter):
    """A handler filter: every record's message (and traceback) is written with secrets blanked out."""

    _fmt = logging.Formatter()

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
            clean = redact(msg)
            if clean != msg or record.args:
                record.msg, record.args = clean, None
            if record.exc_info and not record.exc_text:
                record.exc_text = self._fmt.formatException(record.exc_info)
            if record.exc_text:
                record.exc_text = redact(record.exc_text)
        except Exception:  # noqa: BLE001 - logging must never break
            pass
        return True


def install_log_redaction(logger: logging.Logger | None = None) -> int:
    """Put the redacting filter on every handler of the root logger (Rose's log file and the journal)."""
    logger = logger or logging.getLogger()
    n = 0
    for h in logger.handlers:
        if not any(isinstance(f, RedactingFilter) for f in h.filters):
            h.addFilter(RedactingFilter())
            n += 1
    return n


def harden_activity(activity: Any) -> None:
    """The kit's activity file (activity.jsonl) never gets a secret: summaries and details are blanked first."""
    if getattr(activity, "_rose_redacting", False):
        return
    record = activity.record

    def safe_record(kind: str, summary: str, **details: Any):  # noqa: ANN202
        return record(kind, redact(summary), **redact_obj(details))

    activity.record = safe_record
    activity._rose_redacting = True


# ---- hook-up (called once from kit_host.KitHost.start) ---------------------------------------------------
def attach(ctx: Any) -> None:
    settings = getattr(ctx, "settings", None)
    if settings is not None:
        add_secret_source(lambda: dict(getattr(settings, "secrets", {}) or {}))
    install_log_redaction()
    harden_activity(ctx.activity)
    ctx.extras["rose_machines"] = RoseMachines()
    ctx.extras["rose_core"] = RoseCore(find_rose_core())


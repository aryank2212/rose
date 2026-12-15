"""Git by voice, run locally and quickly (it used to start a whole coding agent to type `git status`).

  status         - branch, what is changed, ahead/behind
  today          - commits since midnight (or since a time) and how much changed
  message        - a commit message written from the actual diff (Gemini; a plain summary without it)
  commit         - commit everything with that message (local, undoable with `git reset HEAD~1`)
  push / pr      - push the branch, open a pull request with `gh`: both are read back and need his yes first
"""
import logging
import os
import re
import subprocess
from pathlib import Path

log = logging.getLogger("rose.gitvoice")


def _git(cwd: str, *args: str, timeout: float = 30) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, timeout=timeout)


def repo(cwd: str = "") -> str | None:
    cwd = os.path.expanduser(cwd or "") or str(Path.cwd())
    r = _git(cwd, "rev-parse", "--show-toplevel")
    return r.stdout.strip() if r.returncode == 0 else None


def status(cwd: str = "") -> str:
    root = repo(cwd)
    if not root:
        return f"error: {cwd or 'this folder'} isn't a git project"
    b = _git(root, "status", "--porcelain=v1", "-b").stdout.splitlines()
    head = b[0][3:] if b else ""
    files = b[1:]
    staged = sum(1 for f in files if f[0] not in " ?")
    changed = sum(1 for f in files if f[1] != " " and f[0] != "?")
    new = sum(1 for f in files if f.startswith("??"))
    m = re.search(r"\[(.*?)\]", head)
    branch = head.split("...")[0]
    parts = [f"On {branch} in {Path(root).name}"]
    if m:
        parts.append(m.group(1))
    parts.append("nothing changed" if not files else f"{changed} changed, {staged} staged, {new} new file{'s' if new != 1 else ''}")
    last = _git(root, "log", "-1", "--format=%s (%ar)").stdout.strip()
    if last:
        parts.append(f"last commit: {last}")
    return "; ".join(parts) + "."


def today(cwd: str = "", since: str = "midnight") -> str:
    root = repo(cwd)
    if not root:
        return f"error: {cwd or 'this folder'} isn't a git project"
    log_ = _git(root, "log", f"--since={since}", "--format=%h %s (%ar)").stdout.strip().splitlines()
    if not log_:
        return f"No commits since {since} in {Path(root).name}."
    stat = _git(root, "diff", "--shortstat", f"HEAD~{len(log_)}", "HEAD").stdout.strip() if len(log_) < 200 else ""
    return f"{len(log_)} commit{'s' if len(log_) > 1 else ''} since {since} in {Path(root).name}" + (f" ({stat})" if stat else "") + \
        ":\n" + "\n".join(f"- {c}" for c in log_[:15])


def _diff(root: str) -> str:
    d = _git(root, "diff", "HEAD", "--stat").stdout + "\n" + _git(root, "diff", "HEAD", "-U2").stdout
    new = [f for f in _git(root, "ls-files", "--others", "--exclude-standard").stdout.splitlines() if f]
    if new:
        d += "\nNew files: " + ", ".join(new[:30])
    return d[:12000]


def plain_message(root: str) -> str:
    files = [l.split("|")[0].strip() for l in _git(root, "diff", "HEAD", "--stat").stdout.splitlines()[:-1]]
    files += [f for f in _git(root, "ls-files", "--others", "--exclude-standard").stdout.splitlines() if f]
    if not files:
        return ""
    names = sorted({Path(f).stem for f in files})
    return f"Update {', '.join(names[:4])}" + (" and more" if len(names) > 4 else "")


def message(cwd: str = "", client=None, models: list[str] | None = None) -> str:
    """A commit message for what is changed now, from the diff itself."""
    root = repo(cwd)
    if not root:
        return ""
    diff = _diff(root)
    if not diff.strip():
        return ""
    import privacy
    if privacy.offline():
        client = None
    if client is not None:
        privacy.record("gemini-text", "commit message")
        prompt = ("Write a git commit message for this change: a subject line under 60 characters in the imperative "
                  "('Fix …', 'Add …'), then a blank line and at most three short lines on why. Plain text only.\n\n" + diff)
        for m in models or []:
            try:
                r = client.models.generate_content(model=m, contents=prompt)
                text = (r.text or "").strip().strip("`")
                if text:
                    return text[:600]
            except Exception as e:                                   # noqa: BLE001
                log.info("commit message: %s failed (%s)", m, str(e)[:80])
    return plain_message(root)


def commit(cwd: str = "", msg: str = "", client=None, models: list[str] | None = None) -> str:
    root = repo(cwd)
    if not root:
        return f"error: {cwd or 'this folder'} isn't a git project"
    if not _git(root, "status", "--porcelain").stdout.strip():
        return "Nothing to commit."
    msg = (msg or "").strip() or message(root, client, models)
    if not msg:
        return "error: couldn't write a commit message"
    _git(root, "add", "-A")
    r = subprocess.run(["git", "-C", root, "commit", "-q", "-F", "-"], input=msg, capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        return f"error: the commit failed: {(r.stderr or r.stdout).strip()[:200]}"
    h = _git(root, "log", "-1", "--format=%h").stdout.strip()
    return f"Committed {h}: {msg.splitlines()[0]}. (Undo with: git reset HEAD~1.)"


def push(cwd: str = "") -> str:
    root = repo(cwd)
    if not root:
        return f"error: {cwd or 'this folder'} isn't a git project"
    branch = _git(root, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    has_up = _git(root, "rev-parse", "--abbrev-ref", "@{u}").returncode == 0
    r = _git(root, "push", *([] if has_up else ["-u", "origin", branch]), timeout=120)
    if r.returncode != 0:
        return f"error: the push failed: {(r.stderr or r.stdout).strip()[-200:]}"
    return f"Pushed {branch}."


def open_pr(cwd: str = "", title: str = "", body: str = "") -> str:
    root = repo(cwd)
    if not root:
        return f"error: {cwd or 'this folder'} isn't a git project"
    args = ["gh", "pr", "create", "--fill"] if not title else ["gh", "pr", "create", "--title", title, "--body", body or title]
    try:
        r = subprocess.run(args, cwd=root, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"error: gh failed ({e})"
    if r.returncode != 0:
        return f"error: {(r.stderr or r.stdout).strip()[-200:]}"
    url = (r.stdout.strip().splitlines() or [""])[-1]
    return f"Opened the pull request: {url}"

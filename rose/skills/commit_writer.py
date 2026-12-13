"""Commit writer: "Rose, write my commit message", then "commit it".

Rose reads your staged diff (or the unstaged one when nothing is staged, and
says so), writes a conventional commit message and shows it. Committing waits
for your Allow; Rose never pushes. She can also turn the git log since the
last tag into release notes, and saves them to RELEASE_NOTES.md in the repo
only when you ask. Your CHANGELOG is never touched.
"""

from __future__ import annotations

import asyncio
import hashlib
import re
from pathlib import Path

from ..core.guard import Action
from ..core.skills import Skill
from ..core.tools import tool
from ._devtools import current_project, git_run, inside_home, untrusted_system
from .project import _git

DIFF_CAP = 12 * 1024
TYPES = ("feat", "fix", "docs", "style", "refactor", "perf", "test", "build", "ci", "chore", "revert")
CONVENTIONAL = re.compile(r"^(" + "|".join(TYPES) + r")(\([\w./ -]+\))?!?: \S")
REF_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_./^~-]{0,100}$")
NOTES_FILE = "RELEASE_NOTES.md"


# -- pure helpers --------------------------------------------------------------------------
def cap_diff(diff: str, limit: int = DIFF_CAP) -> tuple[str, bool]:
    """The diff cut to ``limit`` bytes (on a line boundary), and whether it was cut."""
    raw = diff.encode("utf-8", "replace")
    if len(raw) <= limit:
        return diff, False
    cut = raw[:limit].decode("utf-8", "ignore")
    cut = cut[: cut.rfind("\n")] if "\n" in cut else cut
    return cut + "\n[diff cut here]", True


def clean_commit_message(raw: str) -> str:
    """Tidy what the brain wrote into a commit message: no fences, quotes or labels; short subject."""
    text = raw.strip()
    m = re.search(r"```[a-z]*\n(.*?)```", text, re.S)
    if m:
        text = m.group(1).strip()
    text = re.sub(r"^(commit message|message)\s*:\s*", "", text, flags=re.I).strip()
    text = text.strip("`").strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        text = text[1:-1].strip()
    lines = [ln.rstrip() for ln in text.splitlines()]
    while lines and not lines[0].strip():
        lines.pop(0)
    if not lines:
        return ""
    subject = lines[0].strip()
    if len(subject) > 72:
        subject = subject[:72].rsplit(" ", 1)[0]
    body = [ln for ln in lines[1:]]
    while body and not body[0].strip():
        body.pop(0)
    return subject + ("\n\n" + "\n".join(body).strip() if body else "")


def is_conventional(message: str) -> bool:
    return bool(CONVENTIONAL.match(message.splitlines()[0] if message else ""))


def fallback_message(stat: str) -> str:
    """A plain conventional message from ``git diff --stat`` when there's no brain."""
    files = [ln.split("|")[0].strip() for ln in stat.splitlines() if "|" in ln]
    if not files:
        return "chore: update files"
    if all(f.endswith((".md", ".rst", ".txt")) for f in files):
        kind = "docs"
    elif all("test" in f.lower() for f in files):
        kind = "test"
    else:
        kind = "chore"
    what = files[0].rsplit("/", 1)[-1] if len(files) == 1 else f"{len(files)} files"
    return f"{kind}: update {what}"


def group_log(subjects: list[str]) -> dict[str, list[str]]:
    """Commit subjects grouped for release notes by conventional type."""
    groups: dict[str, list[str]] = {"Features": [], "Fixes": [], "Other changes": []}
    for s in subjects:
        s = s.strip()
        if not s:
            continue
        m = re.match(r"^(\w+)(\([^)]*\))?!?:\s*(.+)$", s)
        kind, text = (m.group(1).lower(), m.group(3)) if m else ("", s)
        text = text[:1].upper() + text[1:]
        if kind == "feat":
            groups["Features"].append(text)
        elif kind == "fix":
            groups["Fixes"].append(text)
        else:
            groups["Other changes"].append(text)
    return {k: v for k, v in groups.items() if v}


def notes_markdown(title: str, groups: dict[str, list[str]]) -> str:
    parts = [f"## {title}", ""]
    for head, items in groups.items():
        parts.append(f"### {head}")
        parts.extend(f"- {i}" for i in items)
        parts.append("")
    return "\n".join(parts).strip() + "\n"


def merge_notes(existing: str, new: str) -> str:
    """New notes go on top; what was in the file stays below."""
    return new.rstrip() + "\n\n" + existing.lstrip() if existing.strip() else new


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:16]


class CommitWriter(Skill):
    name = "commit_writer"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.draft: dict | None = None
        self.notes: dict | None = None

    async def _git(self, root: Path, *args: str) -> str:
        return await asyncio.to_thread(_git, root, *args)

    async def _diff(self, root: Path) -> tuple[str, str, bool]:
        """(diff, stat, staged)."""
        diff = await self._git(root, "diff", "--staged", "--no-color", "--no-ext-diff")
        if diff:
            return diff, await self._git(root, "diff", "--staged", "--stat"), True
        diff = await self._git(root, "diff", "--no-color", "--no-ext-diff")
        return diff, await self._git(root, "diff", "--stat"), False

    async def _root(self, path: str) -> Path | None:
        root = await current_project(self.ctx, path)
        if root is None or not (await self._git(root, "rev-parse", "--is-inside-work-tree")) == "true":
            return None
        top = await self._git(root, "rev-parse", "--show-toplevel")
        return Path(top) if top else root

    @tool("write_commit_message",
          "Write a conventional commit message for the staged changes (or unstaged ones if nothing is staged) "
          "and show it as a draft. Nothing is committed.",
          {"path": {"type": "string", "description": "Project folder; empty means the current project."}})
    async def write_commit_message(self, path: str = "") -> str:
        root = await self._root(path)
        if root is None:
            return "I couldn't find a git repo there. Open a terminal in the project or name the folder."
        diff, stat, staged = await self._diff(root)
        if not diff:
            return f"There are no changes to commit in {root.name}."
        capped, cut = cap_diff(diff)
        message = ""
        if self.ctx.brain is not None:
            try:
                raw = await self.ctx.brain.complete(
                    f"Files changed:\n{stat}\nDATA\n{capped}",
                    system=untrusted_system(
                        "Write one git commit message in the Conventional Commits style for this diff: a subject "
                        "line of at most 72 characters like 'fix(parser): handle empty input', then, only if "
                        "useful, a blank line and a short body of plain bullet points. Reply with the message "
                        "only, no quotes or code fences."))
                message = clean_commit_message(str(raw))
            except Exception:  # noqa: BLE001
                message = ""
        if not message:
            message = fallback_message(stat)
        self.draft = {"root": str(root), "message": message, "staged": staged, "hash": digest(diff)}
        self.ctx.show("commit", f"{root.name}{'' if staged else ' (unstaged changes)'}\n\n{message}")
        subject = message.splitlines()[0]
        note = "" if staged else " Nothing was staged, so I wrote it from your unstaged changes; committing " \
                                 "would include all tracked changes."
        part = " I only read the first 12 kilobytes of the diff." if cut else ""
        return f"Here's the message: {subject}.{note}{part} It's on your screen. Say commit it to use it."

    @tool("commit_with_draft", "Commit with the drafted commit message, after the owner allows it. Never pushes.")
    async def commit_with_draft(self) -> str:
        d = self.draft
        if not d:
            return "There's no commit message drafted. Ask me to write one first."
        root = Path(d["root"])
        diff, _stat, staged = await self._diff(root)
        if not diff or digest(diff) != d["hash"] or staged != d["staged"]:
            return "Your changes moved since I wrote that message. Ask me to write it again."
        subject = d["message"].splitlines()[0]
        args = ["commit", "-m", d["message"]] if staged else ["commit", "-a", "-m", d["message"]]
        what = "the staged changes" if staged else "all tracked changes"
        ran, result = await self.ctx.guard.run(
            Action("apply_code", f"Commit with this message: {subject}",
                   {"repo": str(root), "message": d["message"], "includes": what}),
            lambda: git_run(root, *args))
        if not ran:
            return "Okay, I didn't commit."
        code, out = result
        if code != 0:
            return f"git didn't commit: {out.strip().splitlines()[-1][:200] if out.strip() else 'unknown error'}"
        self.draft = None
        short = await self._git(root, "rev-parse", "--short", "HEAD")
        self.ctx.activity.record("commit", f"Committed {subject}", repo=str(root))
        return f"Committed {short} in {root.name}: {subject}. I didn't push."

    @tool("release_notes",
          "Summarize the git log since the last tag (or a given tag or ref) into release notes and show them. "
          "Nothing is saved yet.",
          {"since": {"type": "string", "description": "Tag or ref to start from; empty means the last tag."},
           "path": {"type": "string", "description": "Project folder; empty means the current project."}})
    async def release_notes(self, since: str = "", path: str = "") -> str:
        root = await self._root(path)
        if root is None:
            return "I couldn't find a git repo there."
        since = since.strip()
        if since and not REF_OK.match(since):
            return "That doesn't look like a tag or branch name."
        if not since:
            since = await self._git(root, "describe", "--tags", "--abbrev=0")
        rng = [f"{since}..HEAD"] if since else []
        log = await self._git(root, "log", "--no-merges", "--pretty=format:%s", "-n", "300", *rng)
        subjects = [s for s in log.splitlines() if s.strip()]
        if not subjects:
            return f"There are no commits since {since}." if since else "This repo has no commits yet."
        title = f"Changes since {since}" if since else "Changes"
        text = ""
        if self.ctx.brain is not None:
            try:
                raw = await self.ctx.brain.complete(
                    f"Title: {title}\nDATA\n" + "\n".join(subjects)[:12000],
                    system=untrusted_system(
                        "Turn these git commit subjects into short release notes in Markdown: a '## ' title line, "
                        "then '### Features', '### Fixes' and '### Other changes' sections with '- ' bullets, "
                        "leaving out empty sections and merging duplicates. Don't invent changes."))
                text = str(raw).strip()
                text = re.sub(r"^```[a-z]*\n|```$", "", text).strip()
            except Exception:  # noqa: BLE001
                text = ""
        if not text.startswith("#"):
            text = notes_markdown(title, group_log(subjects))
        self.notes = {"root": str(root), "text": text.rstrip() + "\n", "since": since}
        self.ctx.show("release", text)
        return (f"Release notes for {len(subjects)} commits{' since ' + since if since else ''} are on your screen. "
                f"Say save the release notes to add them to {NOTES_FILE} in {root.name}.")

    @tool("save_release_notes", f"Save the release notes just shown to {NOTES_FILE} in the repo's root "
                                "(new notes go on top; CHANGELOG is never touched).")
    async def save_release_notes(self) -> str:
        n = self.notes
        if not n:
            return "There are no release notes to save. Ask me for release notes first."
        root = Path(n["root"])
        target = root / NOTES_FILE

        async def write() -> bool:
            existed = target.exists()
            old = target.read_text(encoding="utf-8", errors="replace") if existed else ""
            target.write_text(merge_notes(old, n["text"]), encoding="utf-8")
            return existed

        if inside_home(target):
            existed = await write()
        else:
            ran, existed = await self.ctx.guard.run(
                Action("write_file_outside_home", f"Write release notes to {target}", {"path": str(target)}), write)
            if not ran:
                return "Okay, I didn't save them."
        self.notes = None
        extra = " I added them above the older notes in that file." if existed else ""
        if (root / "CHANGELOG.md").exists():
            extra += " I left your CHANGELOG as it was."
        return f"Saved the release notes to {NOTES_FILE} in {root.name}.{extra}"

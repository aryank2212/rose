"""Backups you don't have to think about.

ROSE keeps a daily copy of its own memory (to-dos, reminders, notes, people, cards, settings, shortcuts, voiceprint)
under ~/.local/share/rose/backups, the last seven days, and skips it when the disk is nearly full. It also checks what
else isn't safe: projects with commits that were never pushed (or no remote at all), and whether a system snapshot
tool (Timeshift, Snapper, restic, Borg) has run recently. "Are my backups ok?" says all of it.
"""
import asyncio
import datetime
import logging
import os
import shutil
import sqlite3
import subprocess
import tarfile
import time
from pathlib import Path

import config

log = logging.getLogger("rose.backups")
DIR = Path(os.environ.get("ROSE_BACKUP_DIR") or config.DATA_DIR / "backups")
KEEP = 7
MIN_FREE = 1.5e9                        # don't make a backup with less than this free
FILES = ["memory.db", "analytics.db", "shortcuts.json", "voiceprint.npz", "learned.json"]
STATE_FILES = ["interaction.json", "predict.json", "research_watches.json", "places.json", "ui.json", "calendar.url"]


def _copy_db(src: Path, dst: Path):
    """A consistent copy of a live SQLite database (its own backup API, not a raw file copy)."""
    s = sqlite3.connect(src)
    d = sqlite3.connect(dst)
    with d:
        s.backup(d)
    d.close()
    s.close()


def make(now: float | None = None) -> str:
    """Today's backup of ROSE's memory and settings. Returns what happened."""
    if shutil.disk_usage(Path.home()).free < MIN_FREE:
        return "skipped: less than 1.5 GB free on the disk"
    DIR.mkdir(parents=True, exist_ok=True)
    os.chmod(DIR, 0o700)
    day = time.strftime("%Y-%m-%d", time.localtime(now or time.time()))
    out = DIR / f"rose-{day}.tar.gz"
    tmp = DIR / f".work-{day}"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir()
    n = 0
    for name in FILES:
        src = config.DATA_DIR / name
        if src.is_file():
            (_copy_db if name.endswith(".db") else shutil.copy2)(src, tmp / name)
            n += 1
    for name in STATE_FILES:
        src = config.STATE_DIR / name
        if src.is_file():
            shutil.copy2(src, tmp / name)
            n += 1
    with tarfile.open(out, "w:gz") as t:
        t.add(tmp, arcname=f"rose-{day}")
    shutil.rmtree(tmp, ignore_errors=True)
    os.chmod(out, 0o600)
    for old in sorted(DIR.glob("rose-*.tar.gz"))[:-KEEP]:
        old.unlink()
    return f"saved {n} files to {out.name} ({out.stat().st_size / 1e6:.1f} MB)"


def last_backup() -> float:
    files = sorted(DIR.glob("rose-*.tar.gz"))
    return files[-1].stat().st_mtime if files else 0.0


def unpushed(root: Path | None = None, limit: int = 40) -> list[str]:
    """Git projects with work that exists only on this PC."""
    root = root or Path(config.PROJECTS_DIR).expanduser()
    out = []
    if not root.is_dir():
        return out
    for d in sorted(root.iterdir())[:200]:
        if not (d / ".git").exists():
            continue
        try:
            remotes = subprocess.run(["git", "-C", str(d), "remote"], capture_output=True, text=True, timeout=5).stdout.split()
            if not remotes:
                out.append(f"{d.name} (no remote at all)")
                continue
            ahead = subprocess.run(["git", "-C", str(d), "log", "--branches", "--not", "--remotes", "--oneline"],
                                   capture_output=True, text=True, timeout=10).stdout.strip().splitlines()
            if ahead:
                out.append(f"{d.name} ({len(ahead)} commit{'s' if len(ahead) > 1 else ''} not pushed)")
        except (OSError, subprocess.TimeoutExpired):
            continue
        if len(out) >= limit:
            break
    return out


def system_snapshots() -> str:
    """The newest system snapshot from a tool that is set up, if any."""
    found = []
    ts = Path("/timeshift/snapshots")
    if ts.is_dir():
        snaps = sorted(ts.iterdir())
        if snaps:
            found.append(f"Timeshift, last {snaps[-1].name}")
    if shutil.which("snapper"):
        r = subprocess.run(["snapper", "list", "--columns", "date"], capture_output=True, text=True, timeout=10)
        lines = [l for l in r.stdout.splitlines() if l.strip() and "Date" not in l and "---" not in l]
        if lines:
            found.append(f"Snapper, last {lines[-1].strip()}")
    for tool in ("restic", "borg", "kopia"):
        if shutil.which(tool):
            found.append(f"{tool} is installed (I can't see its schedule)")
    return "; ".join(found) or "no system snapshot tool found (Timeshift, Snapper, restic or Borg)"


def status() -> str:
    lb = last_backup()
    mine = (f"ROSE's memory: backed up {datetime.datetime.fromtimestamp(lb):%a %-d %b %H:%M}, keeping {KEEP} days."
            if lb else "ROSE's memory: no backup yet.")
    un = unpushed()
    proj = ("Projects only on this PC: " + ", ".join(un[:8]) + ".") if un else "All your git projects are pushed."
    return f"{mine} {proj} System: {system_snapshots()}."


async def run(a):
    await asyncio.sleep(180)
    while True:
        try:
            if time.time() - last_backup() > 20 * 3600:
                msg = await asyncio.to_thread(make)
                log.info("daily backup: %s", msg)
        except Exception as e:                                       # noqa: BLE001
            log.warning("backup failed: %s", e)
        await asyncio.sleep(3600)

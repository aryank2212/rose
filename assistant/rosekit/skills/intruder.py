"""Intruder alert: a wrong login password while you're away pings your phone.

Linux follows the system journal (``journalctl -f -o cat``) for PAM
"authentication failure" lines from the login screen and screen lockers
(login, GDM, SDDM, hyprlock, swaylock, i3lock, KDE's screen locker).
Windows polls the Security log for event 4625 (a failed sign-in), which may
need Rose to run as administrator.

The alert goes only to your own Telegram chat. If you have switched on both
the webcam and intruder photos in the settings window, Rose also takes one
webcam photo and keeps it on the laptop, in her data folder. It is never
uploaded anywhere.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from ..core import paths
from ..core.skills import Skill
from ..core.textio import JsonFile
from ..core.tools import tool
from ..desktop.base import run
from ._owner_ping import ping_owner, spoken_clock

log = logging.getLogger("rose.intruder")

START_DELAY = 5.0  # let Rose finish starting before following the journal
WIN_POLL = 15.0
WIN_DENIED_POLL = 300.0
KEEP = 200

# PAM services and programs that mean "the login screen or the lock screen".
UNLOCK_SERVICES = (
    "login", "gdm-password", "gdm-autologin", "gdm-fingerprint", "gdm", "sddm", "sddm-greeter", "lightdm",
    "hyprlock", "swaylock", "i3lock", "gtklock", "waylock", "kscreenlocker", "kde", "kde-fingerprint",
    "xscreensaver", "gnome-screensaver", "cinnamon-screensaver", "mate-screensaver", "xfce4-screensaver",
    "system-local-login", "lxdm", "ly",
)
# Typing your password into a terminal is not "someone at the lock screen".
IGNORED_SERVICES = ("sudo", "su", "su-l", "doas", "polkit-1", "pkexec", "sshd", "passwd", "chsh", "chfn",
                    "runuser", "crond", "cron", "systemd-user", "vlock")

_PAM = re.compile(r"pam_[a-z_]+\(([^:)]+):auth\)", re.IGNORECASE)
_LOCKERS = re.compile(r"\b(hyprlock|swaylock|i3lock|gtklock|waylock|kscreenlocker(?:_greet)?|sddm|gdm|"
                      r"lightdm)\b", re.IGNORECASE)
_FAILED_LOGIN = re.compile(r"FAILED LOGIN", re.IGNORECASE)


def match_failed_unlock(line: str) -> str | None:
    """Return the login or lock-screen service a journal line reports a wrong
    password for, or None if the line is anything else."""
    text = line.strip()
    if not text:
        return None
    lower = text.lower()
    if _FAILED_LOGIN.search(text) and "authentication failure" in lower:
        return "login"
    if "authentication failure" not in lower and "auth could not identify password" not in lower:
        return None
    m = _PAM.search(text)
    if m:
        service = m.group(1).strip().lower()
        if service in IGNORED_SERVICES:
            return None
        if service in UNLOCK_SERVICES or any(service.startswith(s) for s in ("gdm", "sddm", "kde", "lightdm")):
            return service
        return None
    m = _LOCKERS.search(text)
    if m:
        return m.group(1).lower()
    return None


# One wrong console password logs a pam_unix(login:auth) line and, after PAM's fail delay,
# a "FAILED LOGIN ... Authentication failure" line from login itself. Count the pair once.
LOGIN_PAIR_WINDOW = 5.0
_PAM_TTY = re.compile(r"\btty=(\S*)")
_FL_TTY = re.compile(r"\bon '([^']*)'", re.IGNORECASE)


def _login_tty(line: str) -> str:
    m = _FAILED_LOGIN.search(line) and _FL_TTY.search(line) or _PAM_TTY.search(line)
    tty = m.group(1) if m else ""
    return tty.removeprefix("/dev/")


class LoginPairer:
    """Says whether a matched line is a new wrong password (True) or the second
    line of a console login failure that was already counted (False)."""

    def __init__(self, window: float = LOGIN_PAIR_WINDOW, clock=time.monotonic) -> None:  # noqa: ANN001
        self.window, self.clock = window, clock
        self.open: tuple[str, str, float] | None = None  # counted login line still waiting for its partner

    def count(self, line: str, service: str) -> bool:
        if service != "login":
            return True
        kind = "failed_login" if _FAILED_LOGIN.search(line) else "pam"
        tty, now, o = _login_tty(line), self.clock(), self.open
        if (o and o[0] != kind and now - o[2] <= self.window
                and (not o[1] or not tty or o[1] == tty)):
            self.open = None
            return False
        self.open = (kind, tty, now)
        return True


# -- Windows -------------------------------------------------------------------------------
_EVENT_SPLIT = re.compile(r"^Event\[\d+\]:\s*$", re.MULTILINE)
# 2 = at the keyboard, 7 = unlocking the screen, 11 = cached at the keyboard.
NOTABLE_LOGON_TYPES = {2, 7, 11}


def parse_wevtutil_text(out: str) -> list[dict[str, Any]]:
    """Parse ``wevtutil qe Security ... /f:text`` output into simple events."""
    events = []
    for block in _EVENT_SPLIT.split(out or ""):
        if "Event ID" not in block:
            continue
        eid = re.search(r"Event ID:\s*(\d+)", block)
        date = re.search(r"Date:\s*(\S+)", block)
        rec = re.search(r"Record ?ID:\s*(\d+)", block, re.IGNORECASE)
        ltype = re.search(r"Logon Type:\s*(\d+)", block)
        events.append({
            "event_id": int(eid.group(1)) if eid else 0,
            "date": date.group(1) if date else "",
            "record": rec.group(1) if rec else "",
            "logon_type": int(ltype.group(1)) if ltype else None,
        })
    return events


def notable_windows_failures(events: list[dict[str, Any]], seen: set[str]) -> list[dict[str, Any]]:
    """Failed sign-ins at the keyboard or lock screen that haven't been seen yet."""
    out = []
    for e in events:
        if e["event_id"] != 4625:
            continue
        key = f"{e['date']}|{e['record']}"
        if key in seen:
            continue
        if e["logon_type"] is not None and e["logon_type"] not in NOTABLE_LOGON_TYPES:
            continue
        out.append(e)
    return out


def access_denied(text: str) -> bool:
    t = (text or "").lower()
    return "access is denied" in t or "access denied" in t


# -- lock signal -----------------------------------------------------------------------------
def parse_locked_hint(out: str) -> bool | None:
    v = (out or "").strip().lower()
    if v.startswith("lockedhint="):
        v = v.split("=", 1)[1]
    if v == "yes":
        return True
    if v == "no":
        return False
    return None


def logonui_running(tasklist_out: str) -> bool:
    return "logonui.exe" in (tasklist_out or "").lower()


def alert_text(when: datetime, extra_tries: int = 0, photo: bool = False) -> str:
    text = f"Someone typed a wrong password on your laptop at {spoken_clock(when.hour, when.minute)}."
    if extra_tries:
        text += f" That's {extra_tries + 1} wrong tries since the last alert."
    if photo:
        text += " I saved a webcam photo on the laptop; it hasn't been sent anywhere."
    return text


def grab_frame(path: Path) -> Path:
    """Take one webcam frame with OpenCV (imported here, it's optional)."""
    import cv2  # noqa: PLC0415 - optional package

    cam = cv2.VideoCapture(0)
    try:
        if not cam.isOpened():
            raise RuntimeError("the webcam didn't open")
        frame = None
        for _ in range(5):  # the first frames are often dark while exposure settles
            ok, img = cam.read()
            if ok:
                frame = img
        if frame is None:
            raise RuntimeError("the webcam gave no picture")
    finally:
        cam.release()
    path.parent.mkdir(parents=True, exist_ok=True)
    if not cv2.imwrite(str(path), frame):
        raise RuntimeError("the photo couldn't be saved")
    return path


# -- lock signal (also used by the walk-away skill to tell when you are away) -----------------
async def screen_locked(ctx) -> bool | None:  # noqa: ANN001
    """True or False when the lock state can be read cheaply, None if not."""
    try:
        if ctx.platform == "windows":
            code, out, _ = await run("tasklist", "/FI", "IMAGENAME eq LogonUI.exe", "/NH", timeout=5)
            return logonui_running(out) if code == 0 else None
        answer: bool | None = None
        sid = os.environ.get("XDG_SESSION_ID") or "self"
        code, out, _ = await run("loginctl", "show-session", sid, "-p", "LockedHint", "--value", timeout=5)
        if code != 0 and sid == "self" and hasattr(os, "getuid"):
            # Running as a user service: ask for the user's graphical session instead.
            c2, display, _ = await run("loginctl", "show-user", str(os.getuid()), "-p", "Display", "--value",
                                       timeout=5)
            if c2 == 0 and display.strip():
                code, out, _ = await run("loginctl", "show-session", display.strip(), "-p", "LockedHint",
                                         "--value", timeout=5)
        if code == 0:
            answer = parse_locked_hint(out)
        if answer is not True:
            # kscreenlocker_greet's process name is cut to 15 characters by the kernel.
            code, _, _ = await run("pgrep", "-x",
                                   "hyprlock|swaylock|i3lock|gtklock|waylock|kscreenlocker_g",
                                   timeout=5)
            if code == 0:
                return True
        return answer
    except Exception:  # noqa: BLE001
        return None


class Intruder(Skill):
    name = "intruder"
    description = "Pings your phone when someone types a wrong password on the laptop."

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.task: asyncio.Task | None = None
        self.proc: asyncio.subprocess.Process | None = None
        self.status = "starting"
        self.note = ""
        self.last_alert = 0.0
        self.pending_tries = 0
        self._seen_win: set[str] = set()
        self._pairer = LoginPairer()
        self.folder = paths.data_dir() / "intruder"
        self.store = JsonFile(self.folder / "log.json", [])

    # -- lifecycle --------------------------------------------------------------------------
    async def start(self) -> None:
        self.task = self.ctx.task(self._main())

    async def stop(self) -> None:
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            self.task = None
        await self._kill_proc()

    async def _kill_proc(self) -> None:
        proc, self.proc = self.proc, None
        if proc is not None and proc.returncode is None:
            try:
                proc.kill()
                await asyncio.wait_for(proc.wait(), 5)
            except (ProcessLookupError, asyncio.TimeoutError):
                pass

    def _on(self) -> bool:
        return bool(self.ctx.settings.get("intruder", "on"))

    async def _main(self) -> None:
        await asyncio.sleep(START_DELAY)
        if self.ctx.platform == "windows":
            await self._poll_windows()
        else:
            await self._follow_journal()

    # -- Linux ------------------------------------------------------------------------------
    async def _follow_journal(self) -> None:
        backoff = 2.0
        while True:
            if not self._on():
                self.status = "off"
                await asyncio.sleep(10)
                continue
            if not shutil.which("journalctl"):
                self.status = "journalctl isn't available, so I can't see wrong passwords on this system"
                await asyncio.sleep(300)
                continue
            started = time.monotonic()
            try:
                self.proc = await asyncio.create_subprocess_exec(
                    "journalctl", "-f", "-n", "0", "-o", "cat",
                    stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT)
                self.status = "watching"
                assert self.proc.stdout is not None
                async for raw in self.proc.stdout:
                    line = raw.decode(errors="replace").rstrip()
                    if "not seeing messages from other users and the system" in line:
                        self.note = ("I can only read your own journal. Add yourself to the systemd-journal "
                                     "group so I can see the lock screen.")
                        continue
                    service = match_failed_unlock(line)
                    if service and self._pairer.count(line, service):
                        await self.on_failure(service)
                    if not self._on():
                        break
                await self._kill_proc()
            except asyncio.CancelledError:
                await self._kill_proc()
                raise
            except Exception as exc:  # noqa: BLE001
                log.warning("Journal reader failed: %s", exc)
                await self._kill_proc()
            backoff = 2.0 if time.monotonic() - started > 60 else min(backoff * 2, 300.0)
            if self._on():
                self.status = "the journal reader stopped; restarting it"
            await asyncio.sleep(backoff)

    # -- Windows ----------------------------------------------------------------------------
    async def _poll_windows(self) -> None:
        first = True
        while True:
            wait = WIN_POLL
            if not self._on():
                self.status = "off"
                first = True
            else:
                code, out, err = await run("wevtutil", "qe", "Security", "/q:*[System[(EventID=4625)]]",
                                           "/c:5", "/rd:true", "/f:text", timeout=15)
                if code != 0:
                    if access_denied(err + out):
                        self.status = ("Windows only lets an administrator read failed sign-ins, so run Rose "
                                       "as administrator for intruder alerts")
                        wait = WIN_DENIED_POLL
                    else:
                        self.status = "I couldn't read the Windows security log"
                else:
                    self.status = "watching"
                    events = parse_wevtutil_text(out)
                    fresh = notable_windows_failures(events, self._seen_win)
                    for e in events:
                        self._seen_win.add(f"{e['date']}|{e['record']}")
                    if not first:  # the first read is only a baseline
                        for _ in fresh:
                            await self.on_failure("windows sign-in")
                    first = False
            await asyncio.sleep(wait)

    # -- lock signal -------------------------------------------------------------------------
    async def is_locked(self) -> bool | None:
        """True or False when the lock state can be read cheaply, None if not."""
        return await screen_locked(self.ctx)

    # -- one wrong password ----------------------------------------------------------------
    async def on_failure(self, source: str, when: datetime | None = None) -> dict[str, Any]:
        when = when or datetime.now()
        locked = await self.is_locked()
        away = bool(self.ctx.extras.get("away"))
        only_locked = bool(self.ctx.settings.get("intruder", "only_when_locked"))
        notable = (not only_locked) or away or locked is not False
        entry: dict[str, Any] = {
            "ts": time.time(), "time": when.isoformat(timespec="seconds"), "source": source,
            "locked": locked, "notable": notable, "alerted": False, "photo": "",
        }
        if notable:
            cooldown = max(0, int(self.ctx.settings.get("intruder", "cooldown_seconds")))
            if time.monotonic() - self.last_alert >= cooldown or not self.last_alert:
                photo = await self._maybe_photo(when)
                entry["photo"] = str(photo) if photo else ""
                text = alert_text(when, self.pending_tries, photo=photo is not None)
                if not await ping_owner(self.ctx, text):
                    await self.ctx.notice(text, priority="high", kind="security")
                self.last_alert = time.monotonic()
                self.pending_tries = 0
                entry["alerted"] = True
                self.ctx.activity.record("intruder", text, source=source)
            else:
                self.pending_tries += 1
        self._log(entry)
        return entry

    async def _maybe_photo(self, when: datetime) -> Path | None:
        s = self.ctx.settings
        # Read fresh every time, so switching either off in the window wins at once.
        if not (s.get("owner_only", "webcam") and s.get("owner_only", "intruder_photo")):
            return None
        path = self.folder / f"{when.strftime('%Y%m%d-%H%M%S')}.jpg"
        self.ctx.show("camera", "on")
        try:
            await asyncio.wait_for(asyncio.to_thread(grab_frame, path), 20)
            self.note = ""
            return path
        except ImportError:
            self.note = "I need the opencv-python package for intruder photos: pip install opencv-python"
        except Exception as exc:  # noqa: BLE001
            self.note = f"The intruder photo failed: {exc}"
        finally:
            self.ctx.show("camera", "off")
        return None

    def _log(self, entry: dict[str, Any]) -> None:
        items = self.store.load()
        if not isinstance(items, list):
            items = []
        items.append(entry)
        self.store.save(items[-KEEP:])

    # -- tools ------------------------------------------------------------------------------
    @tool("intruder_status", "Say whether the intruder alert (wrong-password ping to the owner's phone) is "
          "watching, and anything stopping it.")
    async def intruder_status(self) -> str:
        if not self._on():
            return "The intruder alert is off. You can switch it on in the intruder section of Rose's settings."
        s = self.ctx.settings
        if self.status == "watching":
            msg = "The intruder alert is watching for wrong passwords"
            msg += " while the screen is locked." if s.get("intruder", "only_when_locked") else "."
        elif self.status == "starting":
            msg = "The intruder alert is starting up."
        else:
            msg = f"The intruder alert isn't watching: {self.status}."
        from ._owner_ping import owner_phone

        if owner_phone(self.ctx) is None:
            msg += " Telegram isn't set up, so alerts only show on the laptop."
        if s.get("owner_only", "webcam") and s.get("owner_only", "intruder_photo"):
            msg += " Intruder photos are on and stay on the laptop."
        if self.note:
            msg += " " + self.note.rstrip(".") + "."
        return msg

    @tool("intruder_log", "List recent wrong-password attempts on this laptop.",
          {"count": {"type": "integer", "description": "How many to list, newest first (default 5)."}})
    async def intruder_log(self, count: int = 5) -> str:
        items = [e for e in self.store.load() if isinstance(e, dict)]
        if not items:
            return "No wrong passwords have been typed on this laptop since I started watching."
        count = max(1, min(int(count or 5), 20))
        recent = items[-count:][::-1]
        parts = []
        for e in recent:
            try:
                dt = datetime.fromisoformat(str(e.get("time")))
                when = f"{dt.strftime('%b')} {dt.day} at {spoken_clock(dt.hour, dt.minute)}"
            except ValueError:
                when = "at an unknown time"
            bit = when
            if not e.get("notable"):
                bit += " (screen was unlocked)"
            if e.get("photo"):
                bit += " with a photo saved"
            parts.append(bit)
        total = len(items)
        lead = f"{total} wrong password{'s' if total != 1 else ''} logged. Most recent: "
        return lead + "; ".join(parts) + "."

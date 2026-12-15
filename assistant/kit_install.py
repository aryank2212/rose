"""The feature kit's packages and its rows in the doctor (./run.sh --doctor).

The kit needs a few light packages (in requirements.txt) and can use some heavier optional ones
(requirements-kit.txt, offered by install.sh, default no). Every kit feature says what it is missing instead of
crashing; this module only reports. It reads no settings values and prints no secrets.
"""
from __future__ import annotations

import importlib
import importlib.util
import os
import pkgutil
import re
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
KIT_REQUIREMENTS = HERE / "requirements-kit.txt"

# Light packages the kit needs (requirements.txt): import name -> pip name.
REQUIRED = {"httpx": "httpx", "aiohttp": "aiohttp", "numpy": "numpy", "PIL": "pillow", "psutil": "psutil",
            "chess": "chess"}

# Optional extras (requirements-kit.txt): import name -> (pip name, what needs it, only on this platform or "").
OPTIONAL = {
    "ephem": ("ephem", "sky tonight and satellites overhead", ""),
    "matplotlib": ("matplotlib", "voice charts as pictures (SVG without it)", ""),
    "pptx": ("python-pptx", "deck forge .pptx files (HTML decks without it)", ""),
    "pytesseract": ("pytesseract", "screen OCR and translator lens on this PC", ""),
    "cv2": ("opencv-python", "webcam, intruder photo and gestures", ""),
    "mediapipe": ("mediapipe", "gestures", ""),
    "pypdf": ("pypdf", "paper explainer and file finder for PDFs", ""),
    "send2trash": ("send2trash", "tidy downloads (moves files to the trash)", ""),
    "lz4": ("lz4", "Firefox tabs in project snapshots", ""),
    "resemblyzer": ("resemblyzer", "guest mode (telling voices apart)", ""),
    "soundcard": ("soundcard", "meeting notes and live captions on Windows", "win32"),
}

# Programs some kit features use (not Python packages).
PROGRAMS = {"tesseract": "screen OCR on this PC", "stockfish": "playing chess against an engine"}


def _have(module: str) -> bool:
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        return False


def missing_required() -> list[str]:
    return [pip for mod, pip in REQUIRED.items() if not _have(mod)]


def missing_optional(platform: str | None = None) -> list[tuple[str, str]]:
    """(pip name, what needs it) for each optional extra that isn't installed on this platform."""
    platform = platform or sys.platform
    return [(pip, why) for mod, (pip, why, only) in OPTIONAL.items()
            if (not only or platform.startswith(only)) and not _have(mod)]


def missing_programs() -> list[tuple[str, str]]:
    return [(prog, why) for prog, why in PROGRAMS.items() if not shutil.which(prog)]


def import_check() -> tuple[list[str], dict[str, str]]:
    """Import every built-in kit skill without starting it: (importable names, {name: why it failed})."""
    if str(HERE) not in sys.path:
        sys.path.insert(0, str(HERE))
    from kit_host import SKIP_SKILLS
    import rosekit.skills as pkg
    ok, failed = [], {}
    for info in pkgutil.iter_modules(pkg.__path__):
        if info.name.startswith("_") or info.name in SKIP_SKILLS:
            continue
        try:
            importlib.import_module(f"rosekit.skills.{info.name}")
            ok.append(info.name)
        except Exception as exc:  # noqa: BLE001 - a missing package or a broken file: report it, never crash
            failed[info.name] = f"{type(exc).__name__}: {str(exc)[:80]}"
    return ok, failed


def enabled() -> bool:
    return os.environ.get("ROSE_KIT", "1").strip().lower() not in ("0", "off", "false", "no")


def doctor_rows(log_last=None) -> list[tuple[str, str, str, str]]:
    """Rows for the doctor: (kind ok/warn/bad, what, detail, fix). ``log_last`` finds Rose's last log line."""
    rows: list[tuple[str, str, str, str]] = []
    if not enabled():
        rows.append(("warn", "Feature kit", "off (ROSE_KIT=0 in .env)", "remove ROSE_KIT=0 from assistant/.env"))
        return rows
    from rosekit.core import paths
    rows.append(("ok", "Kit folders", f"{_home(paths.config_dir())} · {_home(paths.data_dir())}", ""))
    need = missing_required()
    if need:
        rows.append(("bad", "Kit packages", "missing: " + ", ".join(need),
                     "assistant/.venv/bin/python -m pip install -r assistant/requirements.txt"))
    last = log_last("feature kit ready", "feature kit failed", "the feature kit couldn't start") if log_last else ""
    m = re.search(r"feature kit ready: (\d+) skills, (\d+) tools, (\d+) failed \(([^)]*)", last or "")
    if m:
        n_failed = int(m.group(3))
        rows.append(("ok", "Kit skills loaded", f"{m.group(1)} skills, {m.group(2)} tools (last start)", ""))
        rows.append(("warn" if n_failed else "ok", "Kit skills failed",
                     f"{n_failed}" + (f": {m.group(4)[:70]}" if n_failed else ""),
                     "see the log for each skill's error" if n_failed else ""))
    else:
        if last and "fail" in last:
            rows.append(("bad", "Feature kit", "didn't start last time", "see the log (search: feature kit)"))
        ok, failed = import_check()
        rows.append(("ok" if ok else "bad", "Kit skills", f"{len(ok)} ready to load (import check)", ""))
        if failed:
            rows.append(("warn", "Kit skills failed", ", ".join(sorted(failed))[:80],
                         "assistant/.venv/bin/python -m pip install -r assistant/requirements.txt"))
        else:
            rows.append(("ok", "Kit skills failed", "none", ""))
    extras = missing_optional()
    rows.append(("warn" if extras else "ok", "Kit optional extras",
                 f"{len(extras)} missing: " + ", ".join(p for p, _ in extras) if extras else "all installed",
                 "assistant/.venv/bin/python -m pip install -r assistant/requirements-kit.txt (or ./install.sh)"
                 if extras else ""))
    progs = missing_programs()
    if progs:
        rows.append(("warn", "Kit programs", "not found: " + ", ".join(p for p, _ in progs),
                     "for " + "; ".join(f"{w}, install {p}" for p, w in progs)))
    return rows


def _home(p: Path) -> str:
    try:
        return "~/" + str(p.relative_to(Path.home()))
    except ValueError:
        return str(p)


def google_login() -> int:
    """Sign in to Google once for the kit's Calendar and Gmail features (the first Rose's `rose google-login`).
    The OAuth client's ID and secret and the refresh token stay in the kit's secrets.env; nothing is printed."""
    if str(HERE) not in sys.path:
        sys.path.insert(0, str(HERE))
    from rosekit.core import paths
    from rosekit.core.google import login, save_secret
    from rosekit.core.settings import Settings

    paths.ensure_dirs()
    s = Settings.load()
    cid, csec = s.secret("GOOGLE_CLIENT_ID"), s.secret("GOOGLE_CLIENT_SECRET")
    if not cid or not csec:
        print("First make an OAuth client in Google Cloud (type: Desktop app), turn on the Calendar and Gmail APIs, "
              f"and put GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET in {_home(paths.secrets_file())}.")
        return 1
    save_secret("GOOGLE_REFRESH_TOKEN", login(cid, csec))
    print("Signed in. Rose can read your calendar and mail now; every change still asks you first.")
    return 0


if __name__ == "__main__":
    # assistant/.venv/bin/python assistant/kit_install.py google-login | check
    cmd = sys.argv[1] if len(sys.argv) > 1 else "check"
    try:
        import config  # noqa: F401 - loads assistant/.env (ROSE_KIT) the way Rose does; prints nothing
    except Exception:  # noqa: BLE001
        pass
    if cmd == "google-login":
        sys.exit(google_login())
    for kind, what, detail, fix in doctor_rows():
        print(f" {kind:<4} {what:<22} {detail}" + (f"\n      {'':<22} -> {fix}" if fix and kind != "ok" else ""))

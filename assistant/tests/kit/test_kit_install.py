"""Team install: the kit's packages, its doctor rows, missing optional extras, and the kit on Windows paths."""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ASSISTANT = Path(__file__).resolve().parents[2]
ROOT = ASSISTANT.parent

# Imports in the kit that are not packages to install: Rose's own modules, and the kit's own voice stack,
# which Rose 1.1 doesn't start (Rose speaks and listens with her own voice).
NOT_PACKAGES = {"rosekit", "rose", "config", "llm", "kit_host", "piper", "piper_tts"}
# import name -> pip name, where they differ
PIP_NAME = {"PIL": "pillow", "cv2": "opencv-python", "pptx": "python-pptx", "google": "google-genai",
            "faster_whisper": "faster-whisper"}


def _req_names(path: Path) -> set[str]:
    names = set()
    for line in path.read_text().splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            names.add(line.split(";")[0].split(">")[0].split("<")[0].split("=")[0].strip().lower())
    return names


def _kit_imports() -> set[str]:
    found = set()
    for f in (ASSISTANT / "rosekit").rglob("*.py"):
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                found |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                found.add(node.module.split(".")[0])
    return {m for m in found if m not in sys.stdlib_module_names and m not in NOT_PACKAGES}


def test_every_kit_package_is_in_a_requirements_file() -> None:
    req = _req_names(ASSISTANT / "requirements.txt")
    kit = _req_names(ASSISTANT / "requirements-kit.txt")
    missing = sorted(m for m in _kit_imports() if PIP_NAME.get(m, m).lower() not in req | kit)
    assert missing == []


def test_light_packages_are_required_and_heavy_ones_optional() -> None:
    req = _req_names(ASSISTANT / "requirements.txt")
    kit = _req_names(ASSISTANT / "requirements-kit.txt")
    assert {"httpx", "aiohttp", "numpy", "pillow", "psutil", "chess"} <= req
    heavy = {"ephem", "matplotlib", "python-pptx", "pytesseract", "opencv-python", "mediapipe", "pypdf",
             "send2trash", "lz4", "resemblyzer", "soundcard"}
    assert heavy <= kit
    assert not heavy & req
    assert "sys_platform == 'win32'" in (ASSISTANT / "requirements-kit.txt").read_text()


def test_doctor_knows_every_optional_extra() -> None:
    import kit_install

    kit = _req_names(ASSISTANT / "requirements-kit.txt")
    assert {pip.lower() for pip, _why, _only in kit_install.OPTIONAL.values()} == kit


def test_installer_offers_extras_default_no_and_keeps_env() -> None:
    sh = (ROOT / "install.sh").read_text()
    assert 'ask_no() { local a; read -r -p "  $1 [y/N] " a; [[ "$a" =~ ^[Yy] ]]; }' in sh
    assert 'ask_no "Also install the feature kit' in sh
    block = sh[sh.index("kit_req="):sh.index('env="$app/.env"')]
    assert ".env" not in block and "GEMINI" not in block
    assert subprocess.run(["bash", "-n", str(ROOT / "install.sh")]).returncode == 0


def test_run_all_runs_the_kit_tests() -> None:
    sh = (ASSISTANT / "tests" / "run_all.sh").read_text()
    assert "cd tests/kit && ../../.venv/bin/python -m pytest -q" in sh


def test_gitignore_keeps_secrets_out() -> None:
    gi = (ROOT / ".gitignore").read_text().splitlines()
    assert ".env" in gi and "secrets.env" in gi
    assert any("__pycache__" in ln for ln in gi)


# ---- the doctor --------------------------------------------------------------------------------------------
def test_doctor_rows_when_the_kit_is_off(monkeypatch: pytest.MonkeyPatch) -> None:
    import kit_install

    monkeypatch.setenv("ROSE_KIT", "0")
    rows = kit_install.doctor_rows(lambda *n: "")
    assert rows == [("warn", "Feature kit", "off (ROSE_KIT=0 in .env)", "remove ROSE_KIT=0 from assistant/.env")]


def test_doctor_rows_read_the_last_start(monkeypatch: pytest.MonkeyPatch) -> None:
    import kit_install

    monkeypatch.setenv("ROSE_KIT", "1")
    line = "12:00:00 INFO rose.kit: feature kit ready: 90 skills, 242 tools, 2 failed (gestures, sky)"
    rows = {r[1]: r for r in kit_install.doctor_rows(lambda *n: line)}
    assert rows["Kit skills loaded"][2].startswith("90 skills, 242 tools")
    assert rows["Kit skills failed"][0] == "warn" and "gestures, sky" in rows["Kit skills failed"][2]
    assert "Kit optional extras" in rows


def test_doctor_rows_without_rose_running_import_every_skill(monkeypatch: pytest.MonkeyPatch) -> None:
    import kit_install

    monkeypatch.setenv("ROSE_KIT", "1")
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaFAKE-placeholder-not-a-key")
    rows = {r[1]: r for r in kit_install.doctor_rows(lambda *n: "")}
    assert rows["Kit skills"][0] == "ok"
    assert int(rows["Kit skills"][2].split()[0]) >= 85
    assert rows["Kit skills failed"][2] == "none"
    assert "AIza" not in json.dumps(list(rows.values()))


def test_missing_optional_extras_are_named(monkeypatch: pytest.MonkeyPatch) -> None:
    import kit_install

    monkeypatch.setattr(kit_install, "_have", lambda m: m not in ("ephem", "soundcard"))
    assert kit_install.missing_optional("linux") == [("ephem", "sky tonight and satellites overhead")]
    assert [p for p, _ in kit_install.missing_optional("win32")] == ["ephem", "soundcard"]


# ---- features say what they're missing, instead of crashing ------------------------------------------------
def _block(monkeypatch: pytest.MonkeyPatch, *mods: str) -> None:
    for m in mods:
        monkeypatch.setitem(sys.modules, m, None)      # makes "import m" raise ImportError


def test_chess_without_python_chess(monkeypatch: pytest.MonkeyPatch) -> None:
    from rosekit.skills import chess_coach

    _block(monkeypatch, "chess")
    with pytest.raises(RuntimeError, match="pip install chess"):
        chess_coach._chess()


def test_charts_without_matplotlib(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from rosekit.skills import _chart_svg

    _block(monkeypatch, "matplotlib", "matplotlib.pyplot", "matplotlib.dates")
    assert _chart_svg.render_png([(1.0, 2.0), (2.0, 3.0)], "t", "u", tmp_path / "c.png") is False


def test_ocr_and_sky_without_their_packages(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from rosekit.skills import _ocr, satellites, sky

    _block(monkeypatch, "pytesseract", "ephem")
    assert _ocr._tesseract(tmp_path / "x.png") is None
    assert sky._ephem() is None and satellites._ephem() is None
    assert "ephem" in satellites.NEED_EPHEM


def test_deck_pdf_and_trash_without_their_packages(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from rosekit.core import textio
    from rosekit.skills import deck_forge, downloads, snapshots

    _block(monkeypatch, "pptx", "pptx.util", "pptx.dml.color", "pypdf", "send2trash", "lz4", "lz4.block")
    with pytest.raises(ImportError):
        deck_forge.write_pptx(tmp_path / "d.pptx", "t", [])
    monkeypatch.setattr(textio.shutil, "which", lambda *_a, **_k: None)
    with pytest.raises(RuntimeError, match="pypdf"):
        textio.pdf_to_text(tmp_path / "p.pdf")
    f = tmp_path / "old.exe"
    f.write_text("x")
    monkeypatch.setattr(downloads.shutil, "which", lambda *_a, **_k: None)
    assert downloads.to_trash(f) is False and f.exists()
    with pytest.raises(ImportError):
        snapshots.read_mozlz4(tmp_path / "recovery.jsonlz4")


# ---- Windows ---------------------------------------------------------------------------------------------
WIN_LOAD = textwrap.dedent("""
    import asyncio, importlib, json, os, pkgutil, sys, types
    sys.path.insert(0, sys.argv[1]); os.chdir(sys.argv[1])
    import rosekit
    class WinSys(types.ModuleType):          # the kit's own platform checks see Windows; Python's stay real
        platform = "win32"
        def __getattr__(self, k): return getattr(sys, k)
    fake = WinSys("sys")
    for m in pkgutil.walk_packages(rosekit.__path__, "rosekit."):
        importlib.import_module(m.name)
    for name, mod in list(sys.modules.items()):
        if name.startswith("rosekit"):
            if getattr(mod, "sys", None) is sys: mod.sys = fake
            for flag, val in (("IS_WINDOWS", True), ("IS_LINUX", False)):
                if hasattr(mod, flag): setattr(mod, flag, val)
    import kit_host
    from rosekit.core import paths
    class N:
        def notice(self, *a): pass
        def ask_approval(self, p): pass
    class TB:
        plan = None; approved_until = 0
        def _push_plan(self): pass
    class A:
        client = None; notch = N(); tools = TB(); muted = False
        async def notify(self, n): pass
        async def send_text(self, t): pass
    async def main():
        k = kit_host.KitHost(A()); await k.run()
        out = {"error": k.error, "config": str(paths.config_dir()), "data": str(paths.data_dir())}
        if k.ctx:
            out.update(skills=len(k.skills.skills), failed=k.skills.failed,
                       desktop=type(k.ctx.desktop).__name__, platform=k.ctx.platform)
            for t in ("focus_streak", "list_snapshots", "mission_list", "personality_status", "list_windows"):
                out[t] = str(await asyncio.wait_for(k.ctx.tools.call(t, {}), 20))[:200]
            await k.stop()
        print("RESULT " + json.dumps(out))
    asyncio.run(main())
""")


def test_kit_loads_with_windows_platform_checks(tmp_path: Path) -> None:
    env = {k: v for k, v in os.environ.items() if not k.startswith("ROSE_KIT_")}
    env.update(APPDATA=str(tmp_path / "Roaming"), LOCALAPPDATA=str(tmp_path / "Local"), HOME=str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    script = tmp_path / "winload.py"
    script.write_text(WIN_LOAD)
    proc = subprocess.run([sys.executable, str(script), str(ASSISTANT)], env=env, capture_output=True, text=True,
                          timeout=180, cwd=tmp_path)
    line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("RESULT ")), "")
    assert line, proc.stderr[-2000:]
    out = json.loads(line[7:])
    assert out["error"] == ""
    assert out["config"] == str(tmp_path / "Roaming" / "Rose" / "kit")
    assert out["data"] == str(tmp_path / "Local" / "Rose" / "kit")
    assert out["platform"] == "windows" and out["desktop"] == "WindowsDesktop"
    assert out["skills"] >= 85 and out["failed"] == {}
    assert "failed" in out["list_windows"] or out["list_windows"]     # Windows calls can't run here: reported


def test_google_login_needs_the_oauth_client_first(monkeypatch: pytest.MonkeyPatch, capsys) -> None:  # noqa: ANN001
    import kit_install
    from rosekit.core import google

    monkeypatch.delenv("GOOGLE_CLIENT_ID", raising=False)
    monkeypatch.delenv("GOOGLE_CLIENT_SECRET", raising=False)
    monkeypatch.setattr(google, "login", lambda *a, **k: pytest.fail("must not open a sign-in"))
    assert kit_install.google_login() == 1
    assert "GOOGLE_CLIENT_ID" in capsys.readouterr().out

"""Self-check: Rose tests her own parts and tells you in plain words what's
wrong and how to fix it. Runs at start, when you ask, and from the command
line with ``rose check``."""

from __future__ import annotations

import importlib.util
import shutil
from dataclasses import dataclass

from ..core import paths
from ..core.skills import Skill
from ..core.tools import tool


@dataclass
class Check:
    name: str
    ok: bool
    detail: str


def _has(module: str) -> bool:
    return importlib.util.find_spec(module) is not None


async def run_checks(ctx) -> list[Check]:  # noqa: ANN001
    out: list[Check] = []
    s = ctx.settings

    for label, mods, why in (("sounddevice", ("sounddevice",), "the microphone and speaker"),
                             ("faster-whisper", ("faster_whisper",), "hearing you"),
                             ("piper", ("piper_tts", "piper"), "Rose's voice")):
        ok = any(_has(m) for m in mods)
        out.append(Check(label, ok, "installed" if ok else f"missing, needed for {why}. Run the installer again."))
    if _has("sounddevice"):
        try:
            import sounddevice as sd

            dev = sd.query_devices(kind="input")
            out.append(Check("microphone", True, str(dev.get("name", "found"))))
        except Exception as exc:  # noqa: BLE001
            out.append(Check("microphone", False, f"no microphone found ({exc})"))

    from ..voice.tts import voice_files

    model, _ = voice_files(s.get("voice", "tts_voice"))
    out.append(Check("voice file", model.exists(),
                     "downloaded" if model.exists() else "not downloaded yet; it downloads on first start"))

    if ctx.brain is not None:
        try:
            await ctx.brain.ping()
            out.append(Check("brain", True, f"{s.get('brain', 'provider')} answers"))
        except Exception as exc:  # noqa: BLE001
            out.append(Check("brain", False, str(exc)))
    else:
        out.append(Check("brain", False, "not set up; add GEMINI_API_KEY to secrets.env or choose Ollama"))

    hub = ctx.messaging
    if hub is not None and hub.gowa is not None:
        try:
            connected, note = await hub.gowa.connected()
            out.append(Check("WhatsApp", connected, "connected" if connected else
                             note or "the WhatsApp service runs but isn't logged in; scan the QR code in its page"))
        except Exception as exc:  # noqa: BLE001
            out.append(Check("WhatsApp", False, f"the WhatsApp service isn't running ({exc})"))
    if hub is not None and hub.bridge is not None:
        out.append(Check("WhatsApp Web backup", hub.bridge.connected,
                         "extension connected" if hub.bridge.connected else "extension not connected"))
    if s.get("messaging", "instagram_enabled"):
        if hub is not None and hub.instagram is not None:
            try:
                me = await hub.instagram.me()
                out.append(Check("Instagram", True, f"signed in as {me.get('username', 'you')}"))
            except Exception as exc:  # noqa: BLE001
                out.append(Check("Instagram", False, str(exc)))
        else:
            out.append(Check("Instagram", False, "no INSTAGRAM_ACCESS_TOKEN in secrets.env"))

    if ctx.desktop is not None:
        try:
            await ctx.desktop.windows()
            out.append(Check("desktop", True, type(ctx.desktop).__name__.replace("Desktop", "") or "ok"))
        except Exception as exc:  # noqa: BLE001
            out.append(Check("desktop", False, str(exc)))
    if s.get("homelab", "host"):
        out.append(Check("ssh", shutil.which("ssh") is not None, "found" if shutil.which("ssh") else
                         "ssh isn't installed, so anton can't be checked"))
    if s.secret("GOOGLE_CLIENT_ID"):
        ok = bool(s.secret("GOOGLE_REFRESH_TOKEN"))
        out.append(Check("Google", ok, "signed in" if ok else "not signed in yet; run: python kit_cli.py google-login (in Rose's assistant folder)"))
    optional = (("chess", "chess coach"), ("ephem", "sky tonight"), ("pypdf", "reading PDFs"),
                ("mediapipe", "gestures"), ("cv2", "the webcam"), ("psutil", "laptop health"),
                ("PIL", "ask about this"), ("send2trash", "safe deleting"), ("lz4", "Firefox tabs in snapshots"))
    missing = [f"{why} ({mod})" for mod, why in optional if not _has(mod)]
    out.append(Check("optional extras", True, "all installed" if not missing else
                     "not installed, only needed for: " + ", ".join(missing)))
    free = shutil.disk_usage(paths.data_dir()).free / 1e9
    out.append(Check("disk", free > 1, f"{free:.1f} GB free"))
    sm = ctx.extras.get("skill_manager")
    failed = getattr(sm, "failed", {}) or ctx.extras.get("skills_failed", {})
    for name, err in failed.items():
        out.append(Check(f"skill {name}", False, err))
    return out


def spoken(checks: list[Check]) -> str:
    bad = [c for c in checks if not c.ok]
    if not bad:
        return f"All {len(checks)} checks passed."
    return f"{len(bad)} of {len(checks)} checks need attention. " + " ".join(f"{c.name}: {c.detail}." for c in bad)


class SelfCheck(Skill):
    name = "selfcheck"

    @tool("self_check", "Check Rose's own parts (microphone, voice, brain, WhatsApp, Instagram, desktop).")
    async def self_check(self) -> str:
        return spoken(await run_checks(self.ctx))

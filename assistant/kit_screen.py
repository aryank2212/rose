"""The feature kit on Rose's screens: Rose Notch and Rose's window, instead of the first Rose's Tk notch.

kit_host.py hands everything the kit wants to show or say to this module:

* ``ctx.show(kind, text)`` becomes a Rose Notch notification on Rose's own pill (notch.notice), a card or a toast in
  Rose's window (ui.send report / toast), or a live activity (notch.live). Chatty kinds are throttled and repeats of
  the same text are dropped, so a skill that updates every few seconds can't flood the notch.
* The kit's voice state kinds ("listening", "thinking", the orb face) are dropped: Rose Notch draws Rose's own voice
  state from Rose herself.
* The mission clock's countdowns become Rose Notch timers (one per mission, nearest three), kept in step with the
  mission list instead of a badge that changes every minute.
* Pages (HUD, ambient display, workbench, blueprint, idea board, orbits, sky map, charts) open in his browser
  through Rose's own desktop.open_url. Only addresses on this laptop (127.0.0.1 / localhost) are opened that way;
  the phone HUD stays behind its owner-only switch (kit_host starts that server only when the switch is on).
* Rose stays in charge where she already has the feature: welcome back (away.py), personality (interaction.py's
  persona and style: the kit's presets like "Jarvis" are mapped onto it), earcons (sounds.py's speaker: kit chimes
  go through it, quietly, and only when he turned suit sounds on himself). The boot roll call is said once per run,
  after Rose's voice is up, with the true state.
"""
from __future__ import annotations

import asyncio
import logging
import sys
import threading
import time
from typing import Any, Callable

log = logging.getLogger("rose.kit.screen")

# Kinds the kit shows that Rose already shows her own way (her captions, voice state, plan cards).
DROP = {"you", "rose", "asleep", "listening", "thinking", "speaking", "muted", "ask", "ask_closed"}
# Kinds that go only to Rose's window (private text, or a link with a key in it): the notch just points there.
WINDOW_ONLY = {"ocr", "phone_hud", "clipboard"}
# Short status lines: a toast in the window rather than a card.
TOASTS = {"mode": "info", "egg": "info", "streak": "info", "camera": "warn", "alert": "warn", "warning": "warn",
          "auto-sent": "warn", "breaks": "info"}
MONO = {"chess", "draft", "forge", "upgrade", "numbers", "commit"}
# Minimum seconds between two notch notifications of the same kind (default DEFAULT_GAP).
GAPS = {"mode": 8.0, "streak": 60.0, "sound": 30.0, "clipboard": 30.0, "radar": 30.0, "breaks": 60.0,
        "prices": 30.0, "egg": 10.0, "chart": 5.0, "squad": 5.0, "launch": 5.0, "ci": 10.0}
DEFAULT_GAP = 2.0
REPEAT_S = 120.0                 # the same text for the same kind isn't shown again within this
LABELS = {"missed": "While you were away", "phone_hud": "Phone HUD", "ocr": "Text on screen", "egg": "Rose",
          "auto-sent": "Sent for you", "ci": "CI", "missions": "Mission clock", "notes": "Notes",
          "money": "Spending", "radar": "Network radar", "threat": "Threat board"}
MISSION_LABEL = "Mission: "      # Rose Notch timers for the mission clock all start with this
MISSION_TIMERS = 3
BOOT_WAIT_S = 60.0               # the boot roll call waits this long for Rose's voice to come up
PAGE_HOSTS = ("http://127.0.0.1:", "http://localhost:")

_booted = False                  # the roll call is said once per run of Rose, never again on a reconnect
_boot_lock = threading.Lock()

# Rose's persona and style for the kit's personality presets (interaction.py: persona butler|friend,
# style brief|normal|detailed).
PRESETS_TO_ROSE = {"jarvis": ("butler", "normal"), "buddy": ("friend", "normal"), "default": ("butler", "normal"),
                   "minimal": ("butler", "brief")}


def label(kind: str) -> str:
    return LABELS.get(kind) or kind.replace("_", " ").replace("-", " ").title()[:40]


def is_local_page(target: Any) -> bool:
    return isinstance(target, str) and target.startswith(PAGE_HOSTS)


class Throttle:
    """At most one notch notification per kind per gap seconds, and no repeat of the same text for a while."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self.last: dict[str, float] = {}
        self.seen: dict[tuple[str, str], float] = {}

    def allow(self, kind: str, text: str) -> bool:
        now = self.clock()
        if now - self.seen.get((kind, text), -1e9) < REPEAT_S:
            return False
        if now - self.last.get(kind, -1e9) < GAPS.get(kind, DEFAULT_GAP):
            return False
        self.last[kind] = now
        self.seen[(kind, text)] = now
        if len(self.seen) > 400:
            self.seen = {k: t for k, t in self.seen.items() if now - t < REPEAT_S}
        return True


def chattiness_style(level: int) -> str:
    return "brief" if level <= 2 else "detailed" if level >= 8 else "normal"


def formality_persona(level: int) -> str:
    return "friend" if level <= 3 else "butler"


class Screen:
    def __init__(self, host) -> None:  # noqa: ANN001
        self.host = host
        self.a = host.a
        self.ctx = None
        self.loop: asyncio.AbstractEventLoop | None = None
        self.throttle = Throttle()
        self.mission_sig: Any = object()      # never equal to a real list, so the first sync always runs
        self.mission_notch = False
        self._orig_open: Callable[[Any], None] | None = None
        self._ambient_task: asyncio.Task | None = None
        self._suit_explicit_cache: tuple[float, bool] | None = None
        # Rose's side, replaceable in tests.
        self.open_url: Callable[[str], Any] = _rose_open_url
        self.customize: Callable[[str, str], str] = self._rose_customize
        self.prefs: Callable[[], dict] = _rose_prefs
        self.catch_up: Callable[[float], str] = self._rose_catch_up
        self.reminders_today: Callable[[], int | None] = _rose_reminders_today
        self.earcons: Callable[[], tuple[bool, float]] = _earcons
        self.user_name: Callable[[], str] = _user_name

    # ---- wiring --------------------------------------------------------------------------------------
    def install(self, ctx) -> None:  # noqa: ANN001
        """Before the skills load: the kit's voice and screen, the page opener, and quiet defaults."""
        self.ctx = ctx
        try:
            self.loop = asyncio.get_running_loop()
        except RuntimeError:
            self.loop = None
        ctx.set_voice(self.host._say)
        ctx.set_screen(self.host._show)
        ctx.extras.pop("tk_call", None)       # no Tk here: the HUD and other overlays use Rose's pages instead
        ctx.extras["rose_screen"] = self
        settings = ctx.settings
        for section, key, value in (("hud", "welcome_back", False),     # Rose's away.py says welcome back
                                    ("hud", "mission_badge", True)):    # feeds the Rose Notch mission timers
            _set(settings, section, key, value)
        if not self._explicit(settings, "suit_sounds", "on"):
            _set(settings, "suit_sounds", "on", False)                  # chimes only when he turns them on
        self._patch_opener()

    def adapt(self, skills) -> None:  # noqa: ANN001
        """After the skills load: point the features Rose already has at Rose's own versions."""
        found = getattr(skills, "skills", {}) or {}
        for name, fn in (("boot", self._adapt_boot), ("welcome_back", self._adapt_welcome_back),
                         ("personality", self._adapt_personality), ("suit_sounds", self._adapt_suit_sounds),
                         ("ambient", self._adapt_ambient), ("hud", self._adapt_hud)):
            if name in found:
                try:
                    fn(found[name])
                except Exception:  # noqa: BLE001 - one feature not adapting must not stop the kit
                    log.exception("kit screen: couldn't adapt %s", name)
        self.sync_missions(force=True)

    def uninstall(self) -> None:
        if self._orig_open is not None:
            try:
                from rosekit.desktop import extras
                if getattr(extras.open_path, "_rose_screen", None) is self:
                    extras.open_path = self._orig_open
            except Exception:  # noqa: BLE001
                pass
            self._orig_open = None
        if self._ambient_task:
            self._ambient_task.cancel()

    # ---- voice ---------------------------------------------------------------------------------------
    async def say(self, text: str) -> None:
        """The kit wants something said: Rose says it in her own voice (English only, like everything she says)."""
        text = str(text).strip()
        if text:
            await self.a.notify(f"[System note from Rose's feature kit] Say this to him, in your own words, in one or "
                                f"two short sentences: {text[:600]}")

    # ---- screen --------------------------------------------------------------------------------------
    def show(self, kind: str, text: str) -> None:
        """ctx.show from a skill. Safe from any thread: the notch and the window are touched on Rose's loop."""
        kind, text = str(kind or "").strip(), str(text or "").strip()
        if self.loop is None:
            try:
                self.loop = asyncio.get_running_loop()
            except RuntimeError:
                pass
        loop = self.loop
        if loop is not None and loop.is_running():
            try:
                running = asyncio.get_running_loop()
            except RuntimeError:
                running = None
            if running is not loop:
                loop.call_soon_threadsafe(self._show, kind, text)
                return
        self._show(kind, text)

    def _show(self, kind: str, text: str) -> None:
        try:
            self._route(kind, text)
        except Exception:  # noqa: BLE001 - the screen must never break a skill
            log.exception("kit screen: couldn't show %s", kind)

    def _route(self, kind: str, text: str) -> None:
        if not kind or kind.startswith("_") or kind in DROP:
            return
        if kind == "badge":                     # the nearest mission's countdown: Rose Notch timers instead
            self.sync_missions()
            return
        if not text:                            # a skill clearing its line ("mode" after a recording ends)
            return
        if kind == "camera":
            text = "Camera on" if text == "on" else "Camera off"
        title = label(kind)
        if kind in TOASTS:
            if self.throttle.allow(kind, text):
                self._toast(text, TOASTS[kind])
                self._notch(title, text)
            return
        body = f"```\n{text[:3000]}\n```" if kind in MONO else text[:3000]
        self._ui(type="report", title=f"Rose kit: {title}", text=body)   # one card per kind, replaced in place
        if kind in WINDOW_ONLY:
            if self.throttle.allow(kind, "window"):
                self._notch(title, "It's in Rose's window.")
            return
        if self.throttle.allow(kind, text):
            first = " ".join(text.split("\n")[:3])
            self._notch(title, first)

    def _notch(self, title: str, text: str) -> None:
        notch = getattr(self.a, "notch", None)
        if notch is None:
            return
        try:
            notch.notice("Rose", "message", title[:40], text[:300])
        except Exception:  # noqa: BLE001
            pass

    def _toast(self, text: str, level: str = "info") -> None:
        self._ui(type="toast", level=level, text=text[:300])

    def _ui(self, **msg) -> None:
        ui = getattr(self.a, "ui", None)
        if ui is None:
            return
        try:
            ui.send(**msg)
        except Exception:  # noqa: BLE001
            pass

    # ---- mission clock -> Rose Notch timers ----------------------------------------------------------------
    def _missions(self) -> list[dict]:
        fn = self.ctx.extras.get("missions") if self.ctx else None
        try:
            return [m for m in (fn() if callable(fn) else []) if m.get("name") and m.get("at")]
        except Exception:  # noqa: BLE001
            return []

    def sync_missions(self, force: bool = False) -> bool:
        """Put the nearest missions on Rose Notch as countdown timers. Only when the list changed (or Rose Notch
        just came up), so the minute tick doesn't restart them. Returns True when it pushed."""
        notch = getattr(self.a, "notch", None)
        if notch is None or not getattr(notch, "available", False):
            self.mission_notch = False
            return False
        now = time.time()
        up = sorted(self._missions(), key=lambda m: float(m["at"]))[:MISSION_TIMERS]
        sig = tuple((str(m["name"]), round(float(m["at"]))) for m in up)
        if not force and sig == self.mission_sig and self.mission_notch:
            return False
        self.mission_sig, self.mission_notch = sig, True
        notch.live("timer-cancel", label=MISSION_LABEL)        # every earlier mission timer (they share the label)
        for m in up:
            left = int(float(m["at"]) - now)
            if left > 0:
                notch.live("timer", seconds=left, label=f"{MISSION_LABEL}{str(m['name'])[:40]}")
        return True

    # ---- pages in the browser -------------------------------------------------------------------------
    def _patch_opener(self) -> None:
        try:
            from rosekit.desktop import extras
        except Exception:  # noqa: BLE001
            return
        current = extras.open_path
        if getattr(current, "_rose_screen", None) is not None:
            current = getattr(current, "_rose_orig", current)
        self._orig_open = current

        def open_path(target):  # noqa: ANN001, ANN202
            return self.open_page(target)

        open_path._rose_screen = self           # type: ignore[attr-defined]
        open_path._rose_orig = current          # type: ignore[attr-defined]
        extras.open_path = open_path

    def open_page(self, target: Any) -> None:
        """Open one of the kit's local pages in his browser through Rose; anything else opens as before."""
        if is_local_page(str(target)):
            target = str(target)
            if "/p/ambient" in target:
                self._ensure_ambient_feed()
            try:
                self.open_url(target)
                return
            except Exception as exc:  # noqa: BLE001
                log.warning("kit screen: Rose couldn't open %s (%s); using the default opener", target, exc)
        if self._orig_open is None:
            raise RuntimeError("no way to open it here")
        self._orig_open(target)

    # ---- features Rose already has -----------------------------------------------------------------------
    def _adapt_boot(self, boot) -> None:  # noqa: ANN001
        async def roll_call() -> str:
            return await self.roll_call(boot)

        boot.announce = self.boot_announce
        boot.roll_call = roll_call

    def _voice_ok(self) -> bool:
        """Rose's real voice state, as the kit's voice features see it (mic, speaker, not muted, a brain), and her
        brain's link being up."""
        try:
            from kit_voice import voice_on  # kit_voice
            if not voice_on(self.a):
                return False
        except Exception:  # noqa: BLE001
            pass
        return bool(getattr(self.a, "connected", False)) or not hasattr(self.a, "connected")

    async def roll_call(self, boot=None) -> str:  # noqa: ANN001
        """The roll call with the true state: Rose's voice, kit skills that failed, the homelab, Rose's reminders
        for today and the next mission."""
        from rosekit.skills._hud_core import build_roll_call

        sm = self.ctx.extras.get("skill_manager") if self.ctx else None
        failed = getattr(sm, "failed", None) or (self.ctx.extras.get("skills_failed") if self.ctx else None) or {}
        homelab = None
        if boot is not None and hasattr(boot, "_homelab"):
            try:
                homelab = await boot._homelab(sm, 3.5)
            except Exception:  # noqa: BLE001
                homelab = None
        up = sorted(self._missions(), key=lambda m: float(m["at"]))
        try:
            reminders = self.reminders_today()
        except Exception:  # noqa: BLE001
            reminders = None
        owner = ""
        try:
            owner = self.ctx.owner if self.ctx else ""
        except Exception:  # noqa: BLE001
            owner = ""
        return build_roll_call(
            owner=owner or self.user_name(),
            voice_ok=self._voice_ok(),
            failed=len(failed),
            homelab=homelab,
            host=_setting(self.ctx, "homelab", "host", "") if self.ctx else "",
            reminders_today=reminders,
            mission=up[0] if up else None,
        )

    async def boot_announce(self, wait: float = BOOT_WAIT_S) -> bool:
        """Say the roll call once per run of Rose, after her voice is up (or after `wait` seconds, when it says
        so). A reconnect or a restarted kit never says it again. Returns True when it was said."""
        global _booted
        with _boot_lock:
            if _booted:
                return False
            _booted = True
        end = time.monotonic() + wait
        while not getattr(self.a, "connected", False) and time.monotonic() < end:
            await asyncio.sleep(0.5)
        boot = None
        sm = self.ctx.extras.get("skill_manager") if self.ctx else None
        if sm is not None:
            boot = getattr(sm, "skills", {}).get("boot")
        line = await self.roll_call(boot)
        self._toast(line, "info")
        self._notch("Systems", line)
        await self.say(line)
        return True

    def _adapt_welcome_back(self, wb) -> None:  # noqa: ANN001
        """Rose's away.py says welcome back (it knows when he's at the PC); the kit's line stays quiet. "What did I
        miss" gives Rose's own catch-up plus anything the kit noticed."""
        wb.pending = None

        async def what_did_i_miss() -> str:
            wb.pending = None
            since = float(getattr(getattr(self.a, "away", None), "went_at", 0.0) or 0.0)
            try:
                rose = await asyncio.to_thread(self.catch_up, since)
            except Exception:  # noqa: BLE001
                rose = ""
            kit = wb.report()
            if not rose:
                return kit
            if kit.endswith("nothing came in."):
                return rose
            return f"{rose}\nThe feature kit: {kit}"

        _replace_tool(self.ctx, "what_did_i_miss", what_did_i_miss,
                      "What came in (messages, jobs, reminders, alerts) while you were away: Rose's own catch-up "
                      "plus the feature kit's notices.")

    def _adapt_personality(self, skill) -> None:  # noqa: ANN001
        """Rose's persona and style (interaction.py) stay in charge: the kit's dial and presets set them."""
        from rosekit.skills.personality import parse_level, parse_preset, parse_trait

        def current() -> dict[str, int]:
            p = self.prefs() or {}
            return {"formality": 2 if p.get("persona") == "friend" else 8,
                    "chattiness": {"brief": 1, "detailed": 8}.get(p.get("style", "normal"), 4),
                    "wit": 6 if p.get("persona") == "friend" else 4}

        async def set_personality(trait: str, level: Any) -> str:
            name = parse_trait(trait)
            if name is None:
                return "I can change my formality (butler or friend) or how much I say. Which one?"
            if name == "wit":
                return ("Wit comes with my persona: the butler is dry, the friend jokes more. Say 'talk like a "
                        "friend' or 'be like Jarvis'.")
            new = parse_level(level, current()[name])
            if new is None:
                return f"What level should my {name} be, from zero to ten?"
            if name == "formality":
                return self.customize("persona", formality_persona(new))
            return self.customize("style", chattiness_style(new))

        async def personality_preset(name: str) -> str:
            preset = parse_preset(name)
            if preset is None:
                return "I know the Jarvis, buddy, minimal and default styles. Which one would you like?"
            persona, style = PRESETS_TO_ROSE.get(preset, ("butler", "normal"))
            first = self.customize("persona", persona)
            if first.startswith("error"):
                return first
            second = self.customize("style", style)
            return f"{first} {second}".strip()

        async def personality_status() -> str:
            p = self.prefs() or {}
            persona, style = p.get("persona", "butler"), p.get("style", "normal")
            match = next((k for k, v in PRESETS_TO_ROSE.items() if v == (persona, style) and k != "default"), "")
            extra = f" That's the {'Jarvis' if match == 'jarvis' else match} style." if match else ""
            return f"I talk like {'a friend' if persona == 'friend' else 'a butler'}, with {style} answers.{extra}"

        _replace_tool(self.ctx, "set_personality", set_personality,
                      "Change how Rose talks: formality (high = butler, low = friend) or chattiness (low = brief "
                      "answers, high = detailed). Sets Rose's own persona and style.")
        _replace_tool(self.ctx, "personality_preset", personality_preset,
                      "Switch Rose's persona to a preset: jarvis (the butler), buddy (a friend), minimal (brief "
                      "butler) or default. Sets Rose's own persona and style.")
        _replace_tool(self.ctx, "personality_status", personality_status,
                      "Say how Rose talks now: her persona (butler or friend) and style.")
        self.ctx.extras.pop("personality_prompt", None)      # Rose's prompt comes from interaction.py, not the kit

    def _adapt_suit_sounds(self, suit) -> None:  # noqa: ANN001
        """Kit chimes play through Rose's speaker (the same output as her voice and her earcons), quietly."""

        def wanted() -> bool:
            return getattr(suit, "_voice_on", None) is True or self._explicit(self.ctx.settings, "suit_sounds", "on")

        def play(data, rate: int) -> None:  # noqa: ANN001
            if wanted():
                self.play_chime(data, rate)

        suit._player = play
        suit._player_loaded = True

    def play_chime(self, data, rate: int) -> bool:  # noqa: ANN001
        """Write a float chime to Rose's speaker (24 kHz int16), no louder than her own earcons. Skipped while she
        speaks, when earcons are off, or with no speaker."""
        import numpy as np

        speaker = getattr(self.a, "speaker", None)
        if speaker is None:
            return False
        on, volume = self.earcons()
        if not on:
            return False
        try:
            if self.a.speaking():
                return False
        except Exception:  # noqa: BLE001
            pass
        x = np.asarray(data, dtype=np.float32).reshape(-1)
        if not x.size:
            return False
        out_rate = 24000
        n = max(1, int(len(x) * out_rate / max(1, int(rate))))
        y = np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x)
        peak = float(np.max(np.abs(y))) or 1.0
        if peak > volume:
            y = y * (volume / peak)
        speaker.write((np.clip(y, -1, 1) * 32767).astype(np.int16).tobytes())
        return True

    def _adapt_ambient(self, amb) -> None:  # noqa: ANN001
        """The ambient display was served by the first Rose's messaging bridge; here it is one of the kit's pages."""
        from rosekit.core.pages import get_pages

        pages = get_pages(self.ctx)
        html = str(getattr(sys.modules.get(type(amb).__module__), "PAGE", "") or self.ctx.extras.get("ambient_page", ""))
        if not html:
            return
        pages.add("ambient", html.replace("fetch('/ambient.json')", "fetch('/p/ambient/state.json')"), "Rose ambient")
        amb.url = lambda: pages.url("ambient")

    def _ensure_ambient_feed(self) -> None:
        if self._ambient_task is not None and not self._ambient_task.done():
            return
        if not self.ctx or not callable(self.ctx.extras.get("ambient_data")):
            return
        try:
            self._ambient_task = asyncio.get_running_loop().create_task(self._ambient_feed())
        except RuntimeError:
            if self.loop is not None:
                self.loop.call_soon_threadsafe(self._ensure_ambient_feed)

    async def _ambient_feed(self, every: float = 300.0) -> None:
        from rosekit.core.pages import get_pages

        while True:
            try:
                data = await self.ctx.extras["ambient_data"]()
                state = get_pages(self.ctx).state("ambient")
                state.clear()
                state.update(data or {})
            except Exception:  # noqa: BLE001
                log.debug("ambient refresh failed", exc_info=True)
            await asyncio.sleep(every)

    def _adapt_hud(self, hud) -> None:  # noqa: ANN001
        """No Tk window here: the HUD is Rose's local page, opened in his browser (hud.py falls back to it when
        there's no tk_call)."""
        self.ctx.extras.pop("tk_call", None)

    # ---- Rose's side --------------------------------------------------------------------------------
    def _explicit(self, settings, section: str, key: str) -> bool:  # noqa: ANN001
        """True when the kit's settings file itself turns this on (not just the default)."""
        path = getattr(settings, "path", None)
        try:
            from rosekit.core import paths
            path = path or paths.settings_file()
            mtime = path.stat().st_mtime
        except Exception:  # noqa: BLE001
            return False
        if self._suit_explicit_cache and self._suit_explicit_cache[0] == mtime:
            return self._suit_explicit_cache[1]
        value = False
        try:
            import tomllib
            raw = tomllib.loads(path.read_text(encoding="utf-8"))
            value = raw.get(section, {}).get(key) is True
        except Exception:  # noqa: BLE001
            value = False
        self._suit_explicit_cache = (mtime, value)
        return value

    def _rose_customize(self, key: str, value: str) -> str:
        tb = getattr(self.a, "tools", None)
        fn = getattr(tb, "_customize", None)
        if callable(fn):
            return fn({"action": "set", "key": key, "value": value})
        import interaction
        return interaction.set_value(key, value)

    def _rose_catch_up(self, since: float) -> str:
        import briefing
        since = since or briefing.last_seen(self.a)
        return briefing.text(self.a, since, "while he was away")


# ---- helpers ------------------------------------------------------------------------------------------
def _rose_open_url(url: str) -> Any:
    if sys.platform.startswith("linux"):
        import desktop
        return desktop.open_url(url)
    from rosekit.desktop.extras import open_path
    orig = getattr(open_path, "_rose_orig", open_path)
    return orig(url)


def _rose_prefs() -> dict:
    import interaction
    return interaction.get()


def _rose_reminders_today() -> int | None:
    import agenda
    from datetime import datetime
    now = datetime.now()
    n = 0
    for r in agenda.reminder_rows():
        try:
            at = float(r["at"])
        except (KeyError, TypeError, ValueError, IndexError):
            continue
        if at >= now.timestamp() and datetime.fromtimestamp(at).date() == now.date():
            n += 1
    return n


def _earcons() -> tuple[bool, float]:
    try:
        import config
        return bool(config.EARCONS), max(0.0, min(0.25, float(config.EARCON_VOLUME)))
    except Exception:  # noqa: BLE001
        return True, 0.18


def _user_name() -> str:
    try:
        import config
        return str(getattr(config, "USER_NAME", "") or "")
    except Exception:  # noqa: BLE001
        return ""


def _set(settings, section: str, key: str, value: Any) -> None:  # noqa: ANN001
    try:
        settings.set(section, key, value)
    except Exception:  # noqa: BLE001
        log.debug("kit screen: couldn't set %s.%s", section, key)


def _setting(ctx, section: str, key: str, default: Any) -> Any:  # noqa: ANN001
    try:
        return ctx.settings.get(section, key)
    except Exception:  # noqa: BLE001
        return default


def _replace_tool(ctx, name: str, handler, description: str = "") -> bool:  # noqa: ANN001
    t = ctx.tools.get(name) if ctx else None
    if t is None:
        return False
    t.handler = handler
    if description:
        t.description = description
    return True


# ---- the hooks kit_host.py calls (one marked line each) ----------------------------------------------------
def screen_for(host) -> Screen:  # noqa: ANN001
    s = host.__dict__.get("screen")
    if s is None:
        s = host.screen = Screen(host)
    return s


def install(host, ctx) -> Screen:  # noqa: ANN001
    s = screen_for(host)
    s.install(ctx)
    return s


def adapt(host) -> None:  # noqa: ANN001
    screen_for(host).adapt(host.skills)


def uninstall(host) -> None:  # noqa: ANN001
    s = host.__dict__.get("screen")
    if s is not None:
        s.uninstall()


async def say(host, text: str) -> None:  # noqa: ANN001
    await screen_for(host).say(text)


def show(host, kind: str, text: str) -> None:  # noqa: ANN001
    screen_for(host).show(kind, text)

"""Focus mode: "focus for 50 minutes". Rose holds back everything that isn't urgent (finished jobs, narration),
nudges him once if a distracting site or app takes the screen, and at the end says what came in meanwhile.
Ask "how long is left?" any time; "stop focus" ends it early."""
import asyncio
import subprocess
import logging
import re
import time

import config

log = logging.getLogger("rose.focus")
NUDGE_GAP_S = 180


class Focus:
    def __init__(self, a):
        self.a = a
        self.until = 0.0
        self.started = 0.0
        self.held: list = []                     # jobs that finished during the session
        self.task: asyncio.Task | None = None
        self.last_nudge = 0.0
        self.muted_streams: list[int] = []         # sound streams silenced for this session (focus_apps)
        self.music = False                         # the focus playlist was started by this session
        self.block = re.compile("|".join(re.escape(d) for d in config.FOCUS_DISTRACTIONS), re.I) \
            if config.FOCUS_DISTRACTIONS else None

    @property
    def active(self) -> bool:
        return time.time() < self.until

    def remaining(self) -> str:
        if not self.active:
            return "off"
        return f"{int((self.until - time.time()) // 60) + 1} min left"

    def start(self, minutes: float) -> str:
        minutes = max(1.0, min(float(minutes or 50), 240.0))
        self.started, self.until, self.held = time.time(), time.time() + minutes * 60, []
        if self.task:
            self.task.cancel()
        self.task = asyncio.get_running_loop().create_task(self._watch())
        self.music = False
        import interaction
        if interaction.get().get("focus_playlist"):
            asyncio.get_running_loop().create_task(self._music(interaction.get()["focus_playlist"]))
        log.info("focus for %d min", minutes)
        return (f"Focus mode for {int(minutes)} minutes: I'll hold everything that isn't urgent and tell you "
                "at the end what came in.")

    async def _music(self, what: str):
        """His focus playlist: a Spotify link, or words to search, opened in Chrome and played."""
        import urllib.parse
        import desktop
        from browser_bridge import bridge
        url = what if what.startswith("http") else "https://open.spotify.com/search/" + urllib.parse.quote(what)
        try:
            out = await bridge.call("open", timeout=20, url=url)
            if str(out).startswith("error"):
                log.info("focus music: %s", str(out)[:100])
                return
            await asyncio.sleep(4)
            await asyncio.to_thread(desktop.media, "play")
            self.music = True
        except Exception as e:                                       # noqa: BLE001
            log.info("focus music: %s", e)

    def stop(self, early: bool = True) -> str:
        if not self.active and not self.held:
            return "Focus mode isn't on."
        mins = int((time.time() - self.started) / 60)
        self.until = 0.0
        if getattr(self, "music", False):
            self.music = False
            try:
                import desktop
                desktop.media("pause")
            except Exception as e:                                   # noqa: BLE001
                log.debug("focus: couldn't pause the music: %s", e)
        try:
            self._restore_apps()
        except Exception as e:
            log.debug("focus: couldn't restore apps: %s", e)
        if self.task and early:
            self.task.cancel()
        held, self.held = self.held, []
        for job in held:
            asyncio.get_running_loop().create_task(self.a.deliver_job(job))
        news = f" {len(held)} things finished meanwhile; I'll tell you about them now." if held else " Nothing came in meanwhile."
        return f"Focus session over after {mins} minutes.{news}"

    def hold(self, job) -> bool:
        """Called for a finished job: True means it waits until the session ends (failures still get through)."""
        if not self.active or job.status == "failed":
            return False
        self.held.append(job)
        return True

    # ---- per-app rules: only the apps he chose are silenced (interaction focus_apps) --------------------------------
    def _silence_apps(self):
        """Mutes the sound of the chosen apps' streams that are playing (and remembers them, to unmute after)."""
        import interaction
        import media_aware
        apps = interaction.get()["focus_apps"]
        if not apps:
            return
        for st in media_aware.foreign_streams():
            if st["index"] not in self.muted_streams and interaction._has(apps, st.get("app", "")):
                subprocess.run(["pactl", "set-sink-input-mute", str(st["index"]), "1"], capture_output=True, timeout=5)
                self.muted_streams.append(st["index"])
                log.info("focus: silenced %s", st.get("app"))

    def _restore_apps(self):
        for idx in self.muted_streams:
            subprocess.run(["pactl", "set-sink-input-mute", str(idx), "0"], capture_output=True, timeout=5)
        self.muted_streams = []

    async def _watch(self):
        try:
            while self.active:
                try:
                    await asyncio.to_thread(self._silence_apps)
                except Exception as e:
                    log.debug("focus: couldn't silence apps: %s", e)
                await asyncio.sleep(10)
                if self.block and time.time() - self.last_nudge > NUDGE_GAP_S:
                    where = self._screen()
                    hit = self.block.search(where) if where else None
                    if hit:
                        self.last_nudge = time.time()
                        self.a.wake.wake("focus nudge")
                        await self.a.notify(
                            f"[Focus mode - a system note] He is in a focus session ({self.remaining()}) but "
                            f"{hit.group(0)} is on his screen. In ONE friendly sentence of at most 12 words, nudge "
                            "him back to work. Do not call tools.")
            import sounds
            sounds.play(self.a, "done")
            self.a.wake.wake("focus over")
            await self.a.notify(f"[Focus mode - a system note] The focus session has ended. Tell him: {self.stop(early=False)}")
        except asyncio.CancelledError:
            pass

    def _screen(self) -> str:
        parts = []
        try:
            from browser_bridge import bridge
            parts.append(bridge.screen_note() or "")
        except Exception:
            pass
        try:
            import deskctx
            w = deskctx.current()
            parts.append(f'{w.get("app", "")} {w.get("title", "")}')
        except Exception:
            pass
        return " ".join(parts)

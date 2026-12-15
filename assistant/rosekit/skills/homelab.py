"""anton at a glance, plus Traze built in: Rose watches your homelab's
containers and tunnels and tells you the moment one drops (once, not every
five minutes). Restarting anything asks you first."""

from __future__ import annotations

import asyncio
import logging
import re
import shlex
import time

from ..core.skills import Skill
from ..core.tools import tool

_NAME_OK = re.compile(r"^[A-Za-z0-9_.@-]+$")
log = logging.getLogger("rose.homelab")


class Homelab(Skill):
    name = "homelab"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.task: asyncio.Task | None = None
        self.last: dict[str, bool] = {}
        self.down_since: dict[str, float] = {}
        self.reached = False   # anton answered at least once since start (until then, problems aren't spoken)

    # -- settings -----------------------------------------------------------
    def _cfg(self, key: str):  # noqa: ANN202
        return self.ctx.settings.get("homelab", key)

    @property
    def host(self) -> str:
        user = self._cfg("ssh_user")
        return f"{user}@{self._cfg('host')}" if user else str(self._cfg("host"))

    def link(self):  # noqa: ANN201
        """Rose's own way to reach this machine (her MACHINES / ANTON_HOST and SSH keys), when she has one."""
        machines = self.ctx.extras.get("rose_machines")
        if machines is None or not self._cfg("host"):
            return None
        try:
            return machines.link(str(self._cfg("host")), str(self._cfg("ssh_user") or ""))
        except Exception:  # noqa: BLE001
            return None

    async def ssh(self, command: str, timeout: float = 20) -> tuple[int, str]:
        if not self._cfg("host"):
            return 255, "No homelab host is set in Rose's settings."
        link = self.link()
        if link is not None:
            return await link.ssh(command, timeout)
        argv = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=6", self.host, command]
        try:
            proc = await asyncio.create_subprocess_exec(*argv, stdout=asyncio.subprocess.PIPE,
                                                        stderr=asyncio.subprocess.STDOUT)
        except FileNotFoundError:
            return 127, "ssh isn't installed on this computer."
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), timeout)
        except asyncio.TimeoutError:
            proc.kill()
            return 124, f"{self._cfg('host')} didn't answer in {int(timeout)} seconds."
        return proc.returncode or 0, out.decode(errors="replace").strip()

    # -- checks --------------------------------------------------------------
    async def container_states(self) -> dict[str, bool]:
        code, out = await self.ssh("docker ps --format '{{.Names}}\t{{.Status}}'")
        if code != 0:
            raise ConnectionError(out)
        running = {}
        for line in out.splitlines():
            name, _, status = line.partition("\t")
            running[name.strip()] = status.startswith("Up") and "unhealthy" not in status
        watch = [str(c) for c in self._cfg("containers")] or list(running)
        return {c: running.get(c, False) for c in watch}

    async def tunnel_states(self) -> dict[str, bool]:
        """A tunnel is "name=check". The check is a systemd unit or container on
        the host (cloudflared, autossh...), or an https URL that must answer."""
        states: dict[str, bool] = {}
        for item in self._cfg("tunnels"):
            name, _, check = str(item).partition("=")
            name, check = name.strip(), (check or name).strip()
            if check.startswith("http"):
                states[name] = await self._url_ok(check)
            elif _NAME_OK.match(check):
                code, out = await self.ssh(
                    f"systemctl is-active {shlex.quote(check)} 2>/dev/null || "
                    f"docker inspect -f '{{{{.State.Running}}}}' {shlex.quote(check)} 2>/dev/null")
                # "systemctl is-active" prints "inactive" for a Docker tunnel before
                # docker inspect prints "true", so any line saying up counts.
                states[name] = code != 255 and any(l.strip() in ("active", "true") for l in out.splitlines())
            else:
                states[name] = False
        return states

    async def _url_ok(self, url: str) -> bool:
        import httpx

        try:
            async with httpx.AsyncClient(timeout=8, follow_redirects=True) as c:
                r = await c.get(url)
            return r.status_code < 500
        except httpx.HTTPError:
            return False

    async def check(self) -> dict[str, bool]:
        states = {f"container {k}": v for k, v in (await self.container_states()).items()}
        states.update({f"tunnel {k}": v for k, v in (await self.tunnel_states()).items()})
        return states

    # -- watcher (Traze) ----------------------------------------------------------
    async def start(self) -> None:
        if self._cfg("host"):
            self.task = asyncio.get_running_loop().create_task(self._watch())

    async def stop(self) -> None:
        if self.task:
            self.task.cancel()

    async def _watch(self) -> None:
        unreachable_told = False
        while True:
            try:
                states = await self.check()
                if unreachable_told:
                    unreachable_told = False
                    await self._notice(f"{self._cfg('host')} is reachable again.", spoken=self.reached)
                for name, up in states.items():
                    before = self.last.get(name)
                    if before is not None and before != up:
                        if up:
                            mins = int((time.time() - self.down_since.pop(name, time.time())) // 60)
                            await self._notice(f"The {name} is back up after {mins} minutes.")
                        else:
                            self.down_since[name] = time.time()
                            await self._notice(f"The {name} on {self._cfg('host')} just went down.")
                    elif before is None and not up:
                        self.down_since[name] = time.time()
                        await self._notice(f"The {name} on {self._cfg('host')} is down.", spoken=self.reached)
                self.last = states
                self.reached = True
            except ConnectionError as exc:
                if not unreachable_told:
                    unreachable_told = True
                    # At start-up (anton never answered yet) this is shown once on the screen and logged, not
                    # spoken: anton may simply be off, or this computer away from home.
                    log.info("homelab %s not reachable: %s", self._cfg("host"), str(exc)[:200])
                    await self._notice(f"I can't reach {self._cfg('host')}. {exc}", spoken=self.reached)
            except Exception:  # noqa: BLE001
                pass
            await asyncio.sleep(max(1, int(self._cfg("watch_minutes"))) * 60)

    async def _notice(self, text: str, spoken: bool = True) -> None:
        self.ctx.activity.record("homelab", text)
        await self.ctx.bus.emit("notice", kind="homelab", priority="high" if spoken else "normal", text=text)

    # -- tools --------------------------------------------------------------------
    @tool("homelab_status", "anton at a glance: uptime, load, disk, memory, containers and tunnels.")
    async def homelab_status(self) -> str:
        code, out = await self.ssh("uptime -p; cat /proc/loadavg | cut -d' ' -f1-3; "
                                   "df -h / | awk 'NR==2{print $5\" disk used\"}'; "
                                   "free -m | awk '/Mem:/{printf \"%d%% memory used\\n\", $3*100/$2}'")
        if code != 0:
            return out
        try:
            states = await self.check()
        except ConnectionError as exc:
            return f"{out}. Containers: {exc}"
        down = [n for n, up in states.items() if not up]
        health = "Everything is up." if not down else "Down: " + ", ".join(down) + "."
        lines = out.splitlines()
        return f"{self._cfg('host')} is {lines[0] if lines else 'up'}. Load {' '.join(lines[1:2])}. " \
               f"{' '.join(lines[2:])}. {len(states)} things watched. {health}"

    @tool("restart_container", "Restart a container on the homelab. Asks the owner first.",
          {"name": {"type": "string"}}, ["name"], action_kind="restart_service",
          summarize=lambda a: f"Restart {a.get('name')} on the homelab")
    async def restart_container(self, name: str) -> str:
        if not _NAME_OK.match(name):
            return "That doesn't look like a container name."
        code, out = await self.ssh(f"docker restart {shlex.quote(name)}", timeout=90)
        return f"Restarted {name}." if code == 0 else f"Restart failed: {out[-300:]}"

    @tool("restart_tunnel", "Restart a watched tunnel's service on the homelab. Asks the owner first.",
          {"name": {"type": "string"}}, ["name"], action_kind="restart_service",
          summarize=lambda a: f"Restart tunnel {a.get('name')}")
    async def restart_tunnel(self, name: str) -> str:
        for item in self._cfg("tunnels"):
            n, _, check = str(item).partition("=")
            if n.strip().lower() == name.lower():
                check = (check or n).strip()
                if check.startswith("http") or not _NAME_OK.match(check):
                    return f"I only know how to check {n}, not restart it."
                code, out = await self.ssh(
                    f"sudo -n systemctl restart {shlex.quote(check)} 2>/dev/null || docker restart {shlex.quote(check)}",
                    timeout=90)
                return f"Restarted {n}." if code == 0 else f"Restart failed: {out[-300:]}"
        return f"There's no tunnel called {name} in Rose's settings."

    @tool("run_photo_backup", "Run the Immich photo backup command set in Rose's settings.")
    async def run_photo_backup(self) -> str:
        cmd = str(self._cfg("immich_backup_cmd") or "")
        if not cmd:
            return "No backup command is set in Rose's settings."
        code, out = await self.ssh(cmd, timeout=3600)
        return "The photo backup finished." if code == 0 else f"The backup failed: {out[-300:]}"

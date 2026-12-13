"""Docker deck: every container on anton in one table, by voice.

"Rose, docker deck" shows name, state, health, uptime, CPU and memory. Rose can
tail a container's logs onto the screen, and restart, stop or start containers
("restart the unhealthy ones"). Every restart, stop or start asks you first,
once for the whole list, and shows up on the jobs board while it runs.
"""

from __future__ import annotations

import json
import re
import shlex
import time
from dataclasses import asdict, dataclass
from typing import Any

from ..core.guard import Action
from ..core.skills import Skill
from ..core.tools import tool
from ._anton import DOCKER_NAME, homelab, host_name, resolve_name, split_names, strip_ansi

_SPLIT = "@@ROSE_STATS@@"
PS_CMD = "docker ps -a --format '{{json .}}'"
STATS_CMD = "docker stats --no-stream --format '{{json .}}'"


# -- pure parsing --------------------------------------------------------------------
@dataclass
class Row:
    name: str
    state: str  # running, exited, restarting, paused, created, dead
    health: str  # healthy, unhealthy, starting, or "" (no health check)
    uptime: str  # "3 hours" when running, "" otherwise
    exit_code: int | None = None
    cpu: float | None = None  # percent
    mem: str = ""  # "120MiB"
    mem_pct: float | None = None
    image: str = ""


def parse_json_lines(text: str) -> list[dict[str, Any]]:
    out = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            out.append(obj)
    return out


def parse_percent(text: Any) -> float | None:
    m = re.search(r"(-?\d+(?:\.\d+)?)\s*%", str(text or ""))
    return float(m.group(1)) if m else None


def parse_status(status: str) -> tuple[str, str, str, int | None]:
    """'Up 3 hours (healthy)' -> (state, health, uptime, exit_code)."""
    s = (status or "").strip()
    low = s.lower()
    health = ""
    if "(unhealthy)" in low:
        health = "unhealthy"
    elif "(healthy)" in low:
        health = "healthy"
    elif "health: starting" in low:
        health = "starting"
    exit_code = None
    m = re.search(r"exited \((-?\d+)\)", low)
    if m:
        exit_code = int(m.group(1))
    if low.startswith("up"):
        state = "paused" if "(paused)" in low else "running"
        uptime = re.sub(r"\s*\(.*?\)\s*", " ", s[2:]).strip()
        uptime = uptime[0].lower() + uptime[1:] if uptime else ""
    else:
        state = low.split(" ", 1)[0] if low else "unknown"
        uptime = ""
    return state, health, uptime, exit_code


def build_rows(ps_text: str, stats_text: str = "") -> list[Row]:
    stats = {}
    for obj in parse_json_lines(stats_text):
        name = str(obj.get("Name") or obj.get("Container") or "").lstrip("/")
        if name:
            stats[name] = obj
    rows = []
    for obj in parse_json_lines(ps_text):
        name = str(obj.get("Names") or "").split(",")[0].strip().lstrip("/")
        if not name:
            continue
        state, health, uptime, code = parse_status(str(obj.get("Status") or ""))
        if obj.get("State"):
            state = str(obj["State"]).lower()
        st = stats.get(name, {})
        mem_usage = str(st.get("MemUsage") or "").split("/")[0].strip()
        running = state == "running"
        rows.append(Row(
            name=name, state=state, health=health, uptime=uptime if running else "",
            exit_code=code, cpu=parse_percent(st.get("CPUPerc")) if running and st else None,
            mem=mem_usage if running else "", mem_pct=parse_percent(st.get("MemPerc")) if running and st else None,
            image=str(obj.get("Image") or ""),
        ))
    # problems first, then the rest by name
    rows.sort(key=lambda r: (0 if (r.state != "running" or r.health == "unhealthy") else 1, r.name.lower()))
    return rows


def format_table(rows: list[Row]) -> str:
    if not rows:
        return "No containers."
    head = ("NAME", "STATE", "HEALTH", "UP", "CPU", "MEM")
    body = []
    for r in rows:
        state = r.state + (f" ({r.exit_code})" if r.exit_code is not None and r.state != "running" else "")
        body.append((r.name[:28], state, r.health or "-", r.uptime or "-",
                     f"{r.cpu:.1f}%" if r.cpu is not None else "-", r.mem or "-"))
    widths = [max(len(x[i]) for x in [head, *body]) for i in range(len(head))]
    lines = ["  ".join(c.ljust(w) for c, w in zip(line, widths, strict=True)).rstrip() for line in [head, *body]]
    return "\n".join(lines)


def summarize(rows: list[Row], host: str = "anton") -> str:
    if not rows:
        return f"{host} has no containers."
    running = [r for r in rows if r.state == "running"]
    stopped = [r for r in rows if r.state in ("exited", "dead", "created")]
    unhealthy = [r for r in rows if r.health == "unhealthy"]
    other = [r for r in rows if r.state not in ("running", "exited", "dead", "created")]
    parts = [f"{len(running)} running"]
    if stopped:
        parts.append(f"{len(stopped)} stopped ({', '.join(r.name for r in stopped[:4])})")
    if unhealthy:
        parts.append(f"{len(unhealthy)} unhealthy ({', '.join(r.name for r in unhealthy[:4])})")
    if other:
        parts.append(", ".join(f"{r.name} is {r.state}" for r in other[:3]))
    text = f"{host} has {len(rows)} containers: " + ", ".join(parts) + "."
    busy = [r for r in running if r.cpu is not None]
    if busy:
        top = max(busy, key=lambda r: r.cpu or 0)
        if (top.cpu or 0) >= 5:
            text += f" Busiest is {top.name} at {round(top.cpu or 0)} percent CPU."
    return text


def select_targets(spec: str, rows: list[Row]) -> tuple[list[str], list[str]]:
    """Turn 'unhealthy', 'exited' or a list of spoken names into exact container
    names. Returns (names, problems); any problem means nothing should run."""
    s = (spec or "").strip().lower()
    known = [r.name for r in rows]
    if s in ("unhealthy", "the unhealthy ones", "unhealthy ones", "all unhealthy"):
        return [r.name for r in rows if r.health == "unhealthy"], []
    if s in ("exited", "stopped", "the exited ones", "the stopped ones", "all exited", "all stopped", "dead"):
        return [r.name for r in rows if r.state in ("exited", "dead")], []
    names: list[str] = []
    problems: list[str] = []
    for q in split_names(spec):
        name, cands = resolve_name(q, known)
        if name and DOCKER_NAME.match(name):
            if name not in names:
                names.append(name)
        elif cands:
            problems.append(f"{q} could be {' or '.join(cands[:3])}")
        else:
            problems.append(f"there's no container called {q}")
    return names, problems


# -- the page ---------------------------------------------------------------------------
DECK_HTML = """<!doctype html><html><head><meta charset="utf-8"><title>Docker deck</title>
<style>body{background:#0e1116;color:#e6e6e6;font:14px system-ui,sans-serif;margin:24px}
h1{font-size:18px;font-weight:600}table{border-collapse:collapse;width:100%}
th,td{text-align:left;padding:6px 10px;border-bottom:1px solid #222}th{color:#8b949e;font-weight:500}
.bad{color:#ff7b72}.warn{color:#e3b341}.ok{color:#7ee787}#note{color:#8b949e;margin-top:10px}</style>
</head><body><h1 id="title">Docker deck</h1><table><thead><tr><th>Name</th><th>State</th><th>Health</th>
<th>Up</th><th>CPU</th><th>Memory</th></tr></thead><tbody id="rows"></tbody></table><div id="note"></div>
__POLL__
<script>
function cell(tr,text,cls){const td=document.createElement('td');td.textContent=text;if(cls)td.className=cls;tr.appendChild(td);}
rosePoll('deck',function(s){
 document.getElementById('title').textContent='Docker deck: '+(s.host||'');
 const tb=document.getElementById('rows');tb.innerHTML='';
 (s.rows||[]).forEach(function(r){const tr=document.createElement('tr');
  const bad=r.state!=='running'||r.health==='unhealthy';
  cell(tr,r.name,bad?'bad':'');cell(tr,r.state+(r.exit_code!==null&&r.state!=='running'?' ('+r.exit_code+')':''),r.state==='running'?'ok':'bad');
  cell(tr,r.health||'-',r.health==='unhealthy'?'bad':(r.health==='starting'?'warn':''));cell(tr,r.uptime||'-');
  cell(tr,r.cpu===null||r.cpu===undefined?'-':r.cpu.toFixed(1)+'%');cell(tr,r.mem||'-');tb.appendChild(tr);});
 document.getElementById('note').textContent=(s.note||'')+(s.updated?'  Updated '+new Date(s.updated*1000).toLocaleTimeString():'');
},3000);
</script></body></html>"""


_ING = {"restart": "Restarting", "stop": "Stopping", "start": "Starting"}


class DockerDeck(Skill):
    name = "docker_deck"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.rows: list[Row] = []

    def _cfg(self, key: str):  # noqa: ANN202
        return self.ctx.settings.get("docker_deck", key)

    # -- I/O ------------------------------------------------------------------------------
    async def _ssh(self, cmd: str, timeout: float = 30) -> tuple[int, str]:
        hl = homelab(self.ctx)
        if hl is None:
            return 255, "The homelab skill isn't loaded, so I can't reach anton."
        return await hl.ssh(cmd, timeout=timeout)

    async def fetch(self, with_stats: bool = True) -> list[Row]:
        cmd = PS_CMD + (f"; echo '{_SPLIT}'; {STATS_CMD}" if with_stats else "")
        code, out = await self._ssh(cmd, timeout=float(self._cfg("timeout_seconds")))
        ps_text, _, stats_text = out.partition(_SPLIT)
        rows = build_rows(ps_text, stats_text)
        if not rows and code != 0:
            raise ConnectionError(out.strip()[-300:] or "docker didn't answer")
        self.rows = rows
        self._update_page()
        return rows

    def _update_page(self, note: str = "") -> None:
        try:
            from ..core.pages import POLL_SCRIPT, get_pages

            pages = get_pages(self.ctx)
            if "deck" not in pages.pages:
                pages.add("deck", DECK_HTML.replace("__POLL__", POLL_SCRIPT), "Docker deck")
            state = pages.state("deck")
            state.update({"host": host_name(self.ctx), "rows": [asdict(r) for r in self.rows],
                          "updated": time.time(), "note": note})
        except Exception:  # noqa: BLE001 - the page is a nice extra, never a blocker
            pass

    # -- tools ----------------------------------------------------------------------------
    @tool("docker_deck", "Show every Docker container on the homelab (anton) in a table: state, health, "
          "uptime, CPU and memory. Optionally open the deck page in the browser.",
          {"open_page": {"type": "boolean", "description": "Also open the live deck page."}})
    async def docker_deck(self, open_page: bool = False) -> str:
        try:
            rows = await self.fetch(with_stats=True)
        except ConnectionError as exc:
            return f"I couldn't read the containers on {host_name(self.ctx)}: {exc}"
        self.ctx.show("docker_deck", format_table(rows))
        if open_page or self._cfg("open_page"):
            try:
                from ..core.pages import get_pages
                from ..desktop.extras import open_path

                open_path(get_pages(self.ctx).url("deck"))
            except Exception:  # noqa: BLE001
                pass
        return summarize(rows, host_name(self.ctx)) + " The table is on screen."

    @tool("docker_logs_tail", "Show the last lines of one container's logs on screen (homelab).",
          {"container": {"type": "string", "description": "Container name, roughly as spoken."},
           "lines": {"type": "integer", "description": "How many lines, default 30."}}, ["container"])
    async def docker_logs_tail(self, container: str, lines: int = 30) -> str:
        try:
            rows = await self.fetch(with_stats=False)
        except ConnectionError as exc:
            return f"I couldn't reach docker on {host_name(self.ctx)}: {exc}"
        name, cands = resolve_name(container, [r.name for r in rows])
        if not name:
            return (f"Did you mean {' or '.join(cands[:3])}?" if cands
                    else f"There's no container called {container}.")
        try:
            n = int(lines)
        except (TypeError, ValueError):
            n = 30
        n = max(1, min(n, int(self._cfg("max_log_lines"))))
        code, out = await self._ssh(f"docker logs --tail {n} {shlex.quote(name)} 2>&1", timeout=30)
        text = strip_ansi(out)[-8000:]
        if code != 0 and not text:
            return f"I couldn't read the logs of {name}."
        # Logs are data: shown, never acted on or handed to the brain here.
        self.ctx.show("docker_logs", f"{name} (last {n} lines)\n{text or '(empty)'}")
        errors = sum(1 for line in text.splitlines() if re.search(r"\b(error|fatal|panic|exception)\b", line, re.I))
        extra = f" {errors} of them mention errors." if errors else ""
        return f"The last {n} lines of {name} are on screen.{extra}"

    async def _change(self, verb: str, spec: str) -> str:
        host = host_name(self.ctx)
        try:
            rows = await self.fetch(with_stats=False)
        except ConnectionError as exc:
            return f"I couldn't reach docker on {host}: {exc}"
        names, problems = select_targets(spec, rows)
        if problems:
            return "I didn't do anything: " + "; ".join(problems) + "."
        if not names:
            return f"There's nothing matching {spec} on {host}."
        cap = int(self._cfg("max_per_ask"))
        if len(names) > cap:
            return f"That's {len(names)} containers; I only {verb} up to {cap} at once. Name fewer."
        summary = f"{verb.capitalize()} {', '.join(names)} on {host}"
        jobs_title = f"{_ING[verb]} {len(names)} container{'s' if len(names) != 1 else ''} on {host}"

        async def go() -> list[tuple[str, bool, str]]:
            from ..core.jobs import get_jobs

            board = get_jobs(self.ctx)
            job = board.add(jobs_title)
            results = []
            for i, name in enumerate(names):
                board.progress(job.id, i / len(names), name)
                if not DOCKER_NAME.match(name):  # never reached: names come from docker itself
                    results.append((name, False, "bad name"))
                    continue
                code, out = await self._ssh(f"docker {verb} {shlex.quote(name)}", timeout=120)
                results.append((name, code == 0, out.strip()[-200:]))
            failed = [n for n, ok, _ in results if not ok]
            board.finish(job.id, "failed" if failed else "done",
                         f"{len(results) - len(failed)} of {len(results)} done")
            return results

        ran, results = await self.ctx.guard.run(
            Action("restart_service", summary, {"containers": names, "host": host, "verb": verb}), go)
        if not ran:
            return "Okay, I left them alone."
        try:
            await self.fetch(with_stats=False)
        except ConnectionError:
            pass
        past = {"restart": "Restarted", "stop": "Stopped", "start": "Started"}[verb]
        good = [n for n, ok, _ in results if ok]
        bad = [(n, why) for n, ok, why in results if not ok]
        text = f"{past} {', '.join(good)}." if good else ""
        if bad:
            text += " " + "; ".join(f"{n} failed: {why or 'no reason given'}" for n, why in bad) + "."
        return text.strip()

    @tool("docker_restart_many", "Restart one or more containers on the homelab. names is a list like "
          "'immich, jellyfin' or the word 'unhealthy' or 'exited'. Asks the owner once for the whole list.",
          {"names": {"type": "string", "description": "Container names separated by commas, or 'unhealthy' or 'exited'."}},
          ["names"])
    async def docker_restart_many(self, names: str) -> str:
        return await self._change("restart", names)

    @tool("docker_stop", "Stop one or more containers on the homelab. Asks the owner first.",
          {"names": {"type": "string", "description": "Container names separated by commas, or 'unhealthy'."}},
          ["names"])
    async def docker_stop(self, names: str) -> str:
        return await self._change("stop", names)

    @tool("docker_start", "Start one or more stopped containers on the homelab, or 'exited' for all stopped "
          "ones. Asks the owner first.",
          {"names": {"type": "string", "description": "Container names separated by commas, or 'exited'."}},
          ["names"])
    async def docker_start(self, names: str) -> str:
        return await self._change("start", names)

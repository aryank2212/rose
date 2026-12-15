"""Smart home link: lights, fans and plugs through Home Assistant on anton.

"Turn off the bedroom light", "fan to high", "is the AC on?". Rose talks to
Home Assistant's REST API with a long-lived token (HOME_ASSISTANT_TOKEN in
Rose's secrets file). Lights, fans and plugs can be switched; the AC is read
only. Plugs that could power something risky (a heater, a geyser, an iron:
settings home.ask_for) ask you first. Alarms, locks and garage doors or
other covers are never touched. Every switch can be undone.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from urllib.parse import urlparse

import httpx

from ..core.guard import Action
from ..core.skills import Skill
from ..core.tools import tool

CONTROL = ("light", "fan", "switch")
READ_ONLY = ("climate",)
FORBIDDEN = ("lock", "cover", "alarm_control_panel")
KNOWN = CONTROL + READ_ONLY + FORBIDDEN
FORBIDDEN_WORDS = ("garage", "gate", "alarm")

DOMAIN_HINTS: dict[str, tuple[str, ...]] = {
    "light": ("light", "lights", "lamp", "lamps", "bulb", "bulbs", "led", "leds", "strip"),
    "fan": ("fan", "fans"),
    "switch": ("plug", "plugs", "socket", "sockets", "switch", "outlet"),
    "climate": ("ac", "aircon", "air", "conditioner", "thermostat", "heating", "climate", "hvac"),
    "lock": ("lock", "locks", "deadbolt"),
    "cover": ("garage", "blind", "blinds", "shutter", "shutters", "curtain", "curtains", "gate", "cover"),
    "alarm_control_panel": ("alarm", "security"),
}
_STOP = {"the", "my", "a", "an", "in", "on", "of", "please", "turn", "switch", "set", "room", "to"}
DOMAIN_SPOKEN = {"light": "lights", "fan": "fans", "switch": "plugs", "climate": "climate"}


def words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower().replace("_", " "))


def domain_of(entity_id: str) -> str:
    return entity_id.split(".", 1)[0]


def friendly(entity: dict) -> str:
    name = (entity.get("attributes") or {}).get("friendly_name")
    if name:
        return str(name)
    return entity.get("entity_id", "").split(".", 1)[-1].replace("_", " ").title()


def _hinted_domains(tokens: list[str]) -> set[str]:
    return {d for d, hints in DOMAIN_HINTS.items() if any(t in hints for t in tokens)}


def score_entity(entity: dict, spoken: str, area: str = "") -> float:
    """How well a spoken name fits an entity, 0 to about 1.2."""
    eid = entity.get("entity_id", "")
    name = friendly(entity).lower()
    q = " ".join(words(spoken))
    if not q:
        return 0.0
    obj = eid.split(".", 1)[-1].replace("_", " ")
    if q in (name, obj, eid.lower()):
        return 1.2
    ent_tokens = set(words(name)) | set(words(obj)) | set(words(area))
    q_tokens = [t for t in q.split() if t not in _STOP]
    hinted = _hinted_domains(q_tokens)
    content = [t for t in q_tokens if not any(t in h for h in DOMAIN_HINTS.values()) or t in ent_tokens]
    if content:
        hits = 0.0
        for t in content:
            if t in ent_tokens:
                hits += 1
            elif difflib.get_close_matches(t, list(ent_tokens), n=1, cutoff=0.8):
                hits += 0.8
        coverage = hits / len(content)
    else:
        coverage = 0.5 if hinted else 0.0  # only "the light": a weak guess, fine if it's the only one
    ratio = difflib.SequenceMatcher(None, q, name).ratio()
    score = 0.7 * coverage + 0.3 * ratio
    dom = domain_of(eid)
    if hinted:
        score += 0.15 if dom in hinted else -0.3
    return score


@dataclass
class Match:
    entity: dict | None = None
    others: list[dict] = field(default_factory=list)  # close runners-up when it's ambiguous


def match_entity(states: list[dict], spoken: str, areas: dict[str, str] | None = None,
                 domains: tuple[str, ...] = KNOWN, threshold: float = 0.55) -> Match:
    """Pick the entity a spoken name means, or report a tie."""
    areas = areas or {}
    scored = []
    for e in states:
        eid = e.get("entity_id", "")
        if domain_of(eid) not in domains:
            continue
        s = score_entity(e, spoken, areas.get(eid, ""))
        if s >= threshold:
            scored.append((s, e))
    if not scored:
        return Match()
    scored.sort(key=lambda se: -se[0])
    best_s, best = scored[0]
    ties = [e for s, e in scored[1:] if best_s - s < 0.05]
    return Match(entity=best, others=ties)


def is_forbidden(entity: dict) -> bool:
    if domain_of(entity.get("entity_id", "")) in FORBIDDEN:
        return True
    toks = set(words(friendly(entity))) | set(words(entity.get("entity_id", "")))
    return any(w in toks for w in FORBIDDEN_WORDS)


def needs_ask(entity: dict, ask_for: list) -> bool:
    """True when switching this one should ask first (a plug that powers a heater, say)."""
    eid = entity.get("entity_id", "").lower()
    text = " " + " ".join(words(friendly(entity)) + words(eid)) + " "
    for item in ask_for or []:
        item = str(item).lower().strip()
        if not item:
            continue
        if item == eid:
            return True
        if "." not in item and f" {' '.join(words(item))} " in text:
            return True
    return False


LEVEL_WORDS = {
    "off": 0, "minimum": 10, "min": 10, "dim": 20, "low": 33, "half": 50, "medium": 66, "mid": 66,
    "high": 100, "bright": 100, "full": 100, "max": 100, "maximum": 100,
}


def parse_level(text: str) -> int | None:
    """"40", "40%", "half", "high" -> a percent from 0 to 100."""
    low = str(text).lower()
    m = re.search(r"-?\d+(?:\.\d+)?", low)
    if m:
        return max(0, min(100, round(float(m.group(0)))))
    for w in words(low):
        if w in LEVEL_WORDS:
            return LEVEL_WORDS[w]
    return None


def light_pct(entity: dict) -> int | None:
    b = (entity.get("attributes") or {}).get("brightness")
    return round(int(b) * 100 / 255) if isinstance(b, (int, float)) else None


def describe(entity: dict) -> str:
    """One spoken line about an entity's state."""
    name = friendly(entity)
    state = str(entity.get("state", "unknown"))
    attrs = entity.get("attributes") or {}
    dom = domain_of(entity.get("entity_id", ""))
    if state in ("unavailable", "unknown"):
        return f"{name} is {state} right now."
    if dom == "light" and state == "on":
        pct = light_pct(entity)
        return f"{name} is on" + (f" at {pct}%." if pct is not None else ".")
    if dom == "fan" and state == "on":
        pct = attrs.get("percentage")
        return f"{name} is on" + (f" at {pct}% speed." if isinstance(pct, (int, float)) else ".")
    if dom == "climate":
        if state == "off":
            return f"{name} is off."
        target, now = attrs.get("temperature"), attrs.get("current_temperature")
        line = f"{name} is set to {state.replace('_', ' ')}"
        if target is not None:
            line += f" at {target} degrees"
        if now is not None:
            line += f", and it's {now} in the room"
        return line + "."
    return f"{name} is {state.replace('_', ' ')}."


def join_and(parts: list[str]) -> str:
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]


AREA_TEMPLATE = (
    "{% set ns = namespace(items=[]) %}{% for s in states %}"
    "{% if s.domain in ['light','fan','switch','climate','lock','cover'] %}"
    "{% set a = area_name(s.entity_id) %}{% if a %}{% set ns.items = ns.items + [[s.entity_id, a]] %}"
    "{% endif %}{% endif %}{% endfor %}{{ ns.items | tojson }}"
)


class HomeError(RuntimeError):
    """A spoken reason Home Assistant couldn't help."""


class HomeAssistant:
    """Thin async client for the parts of the REST API Rose uses."""

    def __init__(self, url: str, token: str, timeout: float = 8.0,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.url = url.rstrip("/")
        self.token = token
        self.timeout = timeout
        self.transport = transport

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=self.url, timeout=self.timeout, transport=self.transport,
                                 headers={"Authorization": f"Bearer {self.token}",
                                          "Content-Type": "application/json"})

    async def _request(self, method: str, path: str, **kw) -> httpx.Response:  # noqa: ANN003
        host = urlparse(self.url).hostname or self.url
        try:
            async with self._client() as client:
                r = await client.request(method, path, **kw)
        except httpx.TimeoutException:
            raise HomeError(f"Home Assistant at {host} didn't answer in time.") from None
        except httpx.HTTPError:
            raise HomeError(f"I couldn't reach Home Assistant at {host}.") from None
        if r.status_code in (401, 403):
            raise HomeError("Home Assistant turned down the token. Check HOME_ASSISTANT_TOKEN in Rose's secrets.")
        if r.status_code >= 400:
            raise HomeError(f"Home Assistant said error {r.status_code}.")
        return r

    async def states(self) -> list[dict]:
        data = (await self._request("GET", "/api/states")).json()
        return [e for e in data if isinstance(e, dict)] if isinstance(data, list) else []

    async def state(self, entity_id: str) -> dict:
        return (await self._request("GET", f"/api/states/{entity_id}")).json()

    async def call(self, domain: str, service: str, data: dict) -> None:
        await self._request("POST", f"/api/services/{domain}/{service}", json=data)

    async def areas(self) -> dict[str, str]:
        try:
            r = await self._request("POST", "/api/template", json={"template": AREA_TEMPLATE})
            import json  # noqa: PLC0415

            return {str(k): str(v) for k, v in json.loads(r.text)}
        except Exception:  # noqa: BLE001 - areas are a nice extra, names alone still work
            return {}


class SmartHome(Skill):
    name = "smart_home"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.transport: httpx.AsyncBaseTransport | None = None  # tests put a mock here
        self._areas: dict[str, str] | None = None

    # -- plumbing -------------------------------------------------------------------
    def _ha(self) -> HomeAssistant:
        token = self.ctx.settings.secret("HOME_ASSISTANT_TOKEN")
        if not token:
            raise HomeError("I need a Home Assistant token: make a long-lived token in your Home Assistant "
                            "profile and put it in Rose's secrets as HOME_ASSISTANT_TOKEN.")
        url = str(self.ctx.settings.get("home", "url")).strip()
        machines = self.ctx.extras.get("rose_machines")  # Rose 1.x: the default address means Rose's own anton
        if machines is not None:
            url = machines.ha_url(url, str(self.ctx.settings.get("homelab", "host") or "anton"))
        if not re.match(r"https?://", url):
            raise HomeError("The Home Assistant address in settings should start with http.")
        return HomeAssistant(url, token, float(self.ctx.settings.get("home", "timeout")), self.transport)

    async def _find(self, ha: HomeAssistant, device: str) -> tuple[dict | None, str]:
        states = await ha.states()
        if self._areas is None:
            self._areas = await ha.areas()
        m = match_entity(states, device, self._areas)
        if m.entity is None:
            return None, f"I couldn't find {device} in Home Assistant."
        if m.others:
            names = list(dict.fromkeys([friendly(m.entity)] + [friendly(e) for e in m.others[:2]]))
            if len(names) > 1:
                return None, f"Did you mean {', '.join(names[:-1])} or {names[-1]}?"
        return m.entity, ""

    def _refusal(self, entity: dict) -> str:
        name = friendly(entity)
        dom = domain_of(entity.get("entity_id", ""))
        if dom == "lock":
            return f"I don't operate locks, so {name} stays as it is. Use the Home Assistant app for that."
        if dom == "alarm_control_panel":
            return f"I don't touch the alarm. Use the Home Assistant app for {name}."
        return (f"I don't move garage doors, gates or covers, because someone could get hurt or the house "
                f"left open. Use the Home Assistant app for {name}.")

    async def _guarded(self, entity: dict, summary: str, fn) -> tuple[bool, object]:  # noqa: ANN001
        if needs_ask(entity, self.ctx.settings.get("home", "ask_for")):
            return await self.ctx.guard.run(Action("power", summary, {"entity_id": entity.get("entity_id", "")}), fn)
        return True, await fn()

    def _push_undo(self, ha: HomeAssistant, entity: dict, what: str, risky: bool) -> None:
        """Remember how the device was, so "undo that" puts it back."""
        eid = entity.get("entity_id", "")
        dom = domain_of(eid)
        state = entity.get("state")
        if state not in ("on", "off"):
            return
        data: dict = {"entity_id": eid}
        if state == "on" and dom == "light" and light_pct(entity) is not None:
            data["brightness_pct"] = max(1, light_pct(entity) or 1)
        pct = (entity.get("attributes") or {}).get("percentage")
        if state == "on" and dom == "fan" and isinstance(pct, (int, float)) and pct > 0:
            data["percentage"] = int(pct)
        service = "turn_on" if state == "on" else "turn_off"

        async def revert() -> str:
            await ha.call(dom, service, data)
            return f"{friendly(entity)} is back {state}."

        self.ctx.undo.push(what, revert, kind="power" if risky else "")

    # -- tools ------------------------------------------------------------------------------
    @tool(
        "home_devices",
        "List the lights, fans, plugs and climate devices Home Assistant knows about.",
        {"kind": {"type": "string", "description": "Optional: lights, fans, plugs or climate."}},
    )
    async def home_devices(self, kind: str = "") -> str:
        try:
            states = await self._ha().states()
        except HomeError as exc:
            return str(exc)
        wanted = CONTROL + READ_ONLY
        hinted = _hinted_domains(words(kind)) & set(wanted)
        if hinted:
            wanted = tuple(d for d in wanted if d in hinted)
        groups = []
        for dom in wanted:
            names = sorted(friendly(e) for e in states if domain_of(e.get("entity_id", "")) == dom)
            if names:
                shown = names[:8]
                more = f" and {len(names) - 8} more" if len(names) > 8 else ""
                groups.append(f"{DOMAIN_SPOKEN[dom].capitalize()}: {', '.join(shown)}{more}.")
        return " ".join(groups) if groups else "Home Assistant has no lights, fans or plugs I can see."

    @tool(
        "home_turn",
        "Turn a light, fan or plug on or off through Home Assistant, e.g. 'turn off the bedroom light'.",
        {"device": {"type": "string", "description": "The device as the owner said it."},
         "state": {"type": "string", "enum": ["on", "off"]}},
        ["device", "state"],
    )
    async def home_turn(self, device: str, state: str) -> str:
        state = "on" if str(state).lower().strip() in ("on", "true", "1", "start") else "off"
        try:
            ha = self._ha()
            entity, problem = await self._find(ha, device)
            if entity is None:
                return problem
            name, eid = friendly(entity), entity["entity_id"]
            dom = domain_of(eid)
            if is_forbidden(entity):
                return self._refusal(entity)
            if dom in READ_ONLY:
                return f"I can read {name} but I don't change it. {describe(entity)}"
            if dom not in CONTROL:
                return f"I can only switch lights, fans and plugs, not {name}."
            if entity.get("state") == state:
                return f"{name} is already {state}."
            risky = needs_ask(entity, self.ctx.settings.get("home", "ask_for"))

            async def flip() -> None:
                await ha.call(dom, f"turn_{state}", {"entity_id": eid})

            ran, _ = await self._guarded(entity, f"Turn {state} {name} (Home Assistant)", flip)
            if not ran:
                return f"Okay, I left {name} {entity.get('state', 'as it is')}."
            self._push_undo(ha, entity, f"turning {name} {state}", risky)
            self.ctx.activity.record("home", f"Turned {state} {name}")
            return f"{name} is {state}."
        except HomeError as exc:
            return str(exc)

    @tool(
        "home_set",
        "Set a light's brightness or a fan's speed through Home Assistant, e.g. 'bedroom light to 40%', "
        "'fan on high'.",
        {"device": {"type": "string"},
         "level": {"type": "string", "description": "A percent like 40, or low, medium, high, half, dim, max."}},
        ["device", "level"],
    )
    async def home_set(self, device: str, level: str) -> str:
        try:
            ha = self._ha()
            entity, problem = await self._find(ha, device)
            if entity is None:
                return problem
            name, eid = friendly(entity), entity["entity_id"]
            dom = domain_of(eid)
            if is_forbidden(entity):
                return self._refusal(entity)
            if dom in READ_ONLY:
                return f"I can read {name} but I don't change it. {describe(entity)}"
            attrs = entity.get("attributes") or {}
            presets = [str(p) for p in attrs.get("preset_modes") or []]
            preset = next((p for p in presets if p.lower() == str(level).lower().strip()), None)
            pct = parse_level(level)
            if dom == "light":
                if pct is None:
                    return "Say a brightness, like 40 percent or half."
                service, data, spoken = ("turn_off", {"entity_id": eid}, "off") if pct == 0 else \
                    ("turn_on", {"entity_id": eid, "brightness_pct": pct}, f"at {pct}%")
            elif dom == "fan":
                if preset:
                    service, data, spoken = "set_preset_mode", {"entity_id": eid, "preset_mode": preset}, f"on {preset}"
                elif pct is None:
                    return "Say a speed, like low, medium, high or a percent."
                elif pct == 0:
                    service, data, spoken = "turn_off", {"entity_id": eid}, "off"
                else:
                    service, data, spoken = "set_percentage", {"entity_id": eid, "percentage": pct}, f"at {pct}%"
            else:
                return f"{name} only turns on and off."
            risky = needs_ask(entity, self.ctx.settings.get("home", "ask_for"))

            async def apply() -> None:
                await ha.call(dom, service, data)

            ran, _ = await self._guarded(entity, f"Set {name} {spoken} (Home Assistant)", apply)
            if not ran:
                return f"Okay, I left {name} as it is."
            self._push_undo(ha, entity, f"setting {name} {spoken}", risky)
            self.ctx.activity.record("home", f"Set {name} {spoken}")
            return f"{name} is {spoken}."
        except HomeError as exc:
            return str(exc)

    @tool(
        "home_state",
        "Say whether a light, fan, plug or the AC is on, and its level or temperature.",
        {"device": {"type": "string"}},
        ["device"],
    )
    async def home_state(self, device: str) -> str:
        try:
            ha = self._ha()
            entity, problem = await self._find(ha, device)
            return describe(entity) if entity is not None else problem
        except HomeError as exc:
            return str(exc)

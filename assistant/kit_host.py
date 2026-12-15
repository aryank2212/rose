"""The feature kit: the features Aryan picked for the first Rose (rounds two to four and the Iron Man set), running
inside Rose 1.x beside CLOVE's own tools, which keep working exactly as before.

The kit lives in the ``rosekit`` package (the first Rose's skills, unchanged in how they behave). It runs on Rose's
own event loop with a shared context whose voice, screen, brain and approvals are Rose's:

* the model reaches it through two tools, ``kit_find`` (which features fit a request) and ``kit_run`` (run one), so
  the Gemini Live session still sends a small tool list on every turn;
* anything the kit asks about (sending, installing, restarting, running code it wrote, owner-only switches) goes
  through Rose's plan approval: a card on Rose Notch and his spoken yes or no. A tool waiting for that answer keeps
  running in the background and its result arrives as a system note when it finishes;
* the kit's settings and data stay in their own folders (~/.config/rose/kit, ~/.local/share/rose/kit), and it never
  sees the Gemini key: its brain is Rose's own Gemini client.

ROSE_KIT=0 in .env turns the whole kit off.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from typing import Any

from kit_voice import KIT_HIDDEN_TOOLS, KitVoice, hidden_reply  # kit_voice
import kit_overlap  # kit_overlap

log = logging.getLogger("rose.kit")

ASK_TIMEOUT_S = 180.0          # how long a kit question waits for his yes before it counts as a no
QUICK_S = 25.0                 # a kit tool that takes longer than this finishes in the background
# Skills that would duplicate something Rose (CLOVE) already does her own way; Rose's version stays in charge.
SKIP_SKILLS = {"basics", "messages", "selfcheck", "boot_core"}
ENABLED = os.environ.get("ROSE_KIT", "1").strip().lower() not in ("0", "off", "false", "no")
TOOL_NAME = re.compile(r"^[a-z][a-z0-9_]{1,63}$")          # kit_homelab: what a kit tool name looks like
MAX_ARGS_BYTES = 20000                                    # kit_homelab: a kit call's arguments, as JSON


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) > 2}


class KitBrain:
    """The kit's brain is Rose's: her Gemini client (the key stays in Rose's .env, the kit never reads it)."""

    name = "rose"

    def __init__(self, a) -> None:
        self.a = a

    def _client(self):
        client = getattr(self.a, "client", None)
        if client is None:
            from rosekit.brain.base import BrainError
            raise BrainError("I need the Gemini brain for that, and it isn't set up (no key, or offline mode).")
        return client

    async def complete(self, prompt: str, system: str = "") -> str:
        import config
        import llm
        from google.genai import types
        cfg = types.GenerateContentConfig(system_instruction=system or None, temperature=0.4)
        try:
            _model, text = await llm.hedged(self._client(), list(config.HYBRID_MODELS), prompt, cfg)
        except Exception as exc:  # noqa: BLE001
            from rosekit.brain.base import BrainError
            raise BrainError(f"Gemini didn't answer: {str(exc)[:160]}") from exc
        return (text or "").strip()

    async def see(self, prompt: str, image: bytes, mime: str = "image/png", system: str = "") -> str:
        import config
        import llm
        from google.genai import types
        cfg = types.GenerateContentConfig(system_instruction=system or None, temperature=0.3)
        contents = [types.Content(role="user", parts=[types.Part.from_bytes(data=image, mime_type=mime),
                                                      types.Part.from_text(text=prompt)])]
        try:
            _model, text = await llm.hedged(self._client(), list(config.VISION_MODELS), contents, cfg)
        except Exception as exc:  # noqa: BLE001
            from rosekit.brain.base import BrainError
            raise BrainError(f"Gemini couldn't look at it: {str(exc)[:160]}") from exc
        return (text or "").strip()

    async def ping(self) -> str:
        self._client()
        return "ok"

    def stream(self, system, history, tools):  # noqa: ANN001, ANN201 - the kit never holds its own conversation
        from rosekit.brain.base import BrainError
        raise BrainError("The kit talks through Rose's own brain.")


class KitHost:
    def __init__(self, a) -> None:
        self.a = a
        self.ctx = None
        self.skills = None
        self.ready = asyncio.Event() if _loop_running() else None
        self.error = ""
        self.waiting: dict[str, dict] = {}     # action id -> the question shown to him
        self.background: set[asyncio.Task] = set()
        self.voice = KitVoice(a)               # kit_voice: the kit's voice features in Rose's own audio

    # ---- start ---------------------------------------------------------------------------------------
    async def run(self) -> None:
        if self.ready is None:
            self.ready = asyncio.Event()
        if not ENABLED:
            self.error = "the feature kit is off (ROSE_KIT=0)"
            self.ready.set()
            return
        try:
            await self.start()
        except Exception as exc:  # noqa: BLE001 - the kit must never stop Rose herself
            log.exception("feature kit failed to start")
            self.error = f"the feature kit couldn't start: {str(exc)[:160]}"
        finally:
            self.ready.set()

    async def start(self, voice: bool = True) -> None:
        from rosekit.core import paths
        from rosekit.core.context import Context
        from rosekit.core.settings import Settings
        from rosekit.core.skills import SkillManager

        paths.ensure_dirs()
        settings = Settings.load()
        ctx = Context(settings=settings)
        ctx.guard.timeout = ASK_TIMEOUT_S
        ctx.brain = KitBrain(self.a)
        import kit_homelab  # kit_homelab: Rose's anton setup, rose-core self-upgrade, secrets out of logs
        kit_homelab.attach(ctx)  # kit_homelab
        try:
            from rosekit.desktop import make_desktop
            ctx.desktop = make_desktop(settings.get("desktop", "backend"))
        except Exception as exc:  # noqa: BLE001
            log.warning("kit desktop control unavailable: %s", exc)
        import kit_screen  # kit_screen
        kit_screen.install(self, ctx)  # kit_screen: the kit's voice and screen, page opener, quiet defaults
        ctx.guard.add_approver(self._approver)
        ctx.bus.on("notice", self._on_notice)
        ctx.extras["ask_text"] = self._ask_text
        ctx.extras["rose"] = self.a
        self.voice.attach(ctx)                 # kit_voice
        self.ctx = ctx
        import kit_messages; kit_messages.attach(self)  # noqa: E702  # kit_messages: Rose's messages feed the kit
        self.skills = SkillManager(ctx, paths.skills_dir())
        ctx.extras["skills_failed"] = self.skills.failed
        ctx.extras["skill_manager"] = self.skills
        try:
            from rosekit.core.pages import get_pages
            pages = get_pages(ctx)
            await pages.start(phone=bool(settings.get("owner_only", "phone_hud")))
        except Exception as exc:  # noqa: BLE001
            log.warning("kit pages couldn't start: %s", exc)
        await self.skills.load_builtin(only=self._builtin_names())
        kit_screen.adapt(self)  # kit_screen: Rose's own boot, welcome back, persona, earcons, pages
        self.skills.start_watching()
        await self.voice.loaded(self.skills)   # kit_voice
        kit_overlap.install(self)  # kit_overlap: CLOVE owns what both have; the kit adds its part
        ctx.bus.emit_soon("rose.started", source="kit")
        n = len(ctx.tools.names)
        log.info("feature kit ready: %d skills, %d tools, %d failed (%s)", len(self.skills.skills), n,
                 len(self.skills.failed), ", ".join(sorted(self.skills.failed))[:300])

    @staticmethod
    def _builtin_names() -> set[str]:
        import pkgutil
        import rosekit.skills as pkg
        return {i.name for i in pkgutil.iter_modules(pkg.__path__)
                if not i.name.startswith("_") and i.name not in SKIP_SKILLS}

    async def stop(self) -> None:
        if not self.ctx:
            return
        kit_overlap.uninstall()  # kit_overlap
        import kit_messages; kit_messages.detach(self)  # noqa: E702  # kit_messages
        self.voice.detach()                    # kit_voice (undo in reverse: voice wraps the screen)
        __import__("kit_screen").uninstall(self)  # kit_screen
        pages = self.ctx.extras.get("pages")
        if pages:
            try:
                await pages.stop()
            except Exception:  # noqa: BLE001
                pass
        for name in list(self.skills.skills):
            await self.skills.remove(name)

    # ---- what the kit says and shows ------------------------------------------------------------------
    async def _say(self, text: str) -> None:
        """The kit wants something said: Rose says it in her own voice (English only, like everything she says)."""
        text = _clean(str(text or "").strip())  # kit_homelab
        if text:
            await __import__("kit_screen").say(self, text)  # kit_screen

    def _show(self, kind: str, text: str) -> None:
        text = _clean(str(text or "").strip())  # kit_homelab
        if text:
            __import__("kit_screen").show(self, kind, text)  # kit_screen: Rose Notch, Rose's window, throttled

    async def _on_notice(self, event: Any) -> None:
        text = str(_get(event, "text", "")).strip()
        if not text:
            return
        if kit_overlap.screen_notice(self, text, str(_get(event, "priority", "normal")),  # kit_overlap: mute/DND/focus
                                     str(_get(event, "kind", "notice"))):
            return
        if _get(event, "priority", "normal") in ("high", "urgent"):
            await self._say(text)
        else:
            self._show(str(_get(event, "kind", "notice")), text)

    async def _ask_text(self, text: str, source: str = "text") -> str:
        await self.a.send_text(text)
        return "Asked Rose."

    # ---- approvals: Rose's plan card and his yes -------------------------------------------------------
    async def _approver(self, action) -> bool | None:
        """A kit action needs his yes: show it as a Rose plan (Notch card + the window), ask him through the model,
        and wait for the answer that plan gets. Only this plan's own yes counts: an approval window Rose's earlier
        plan opened (approved_until) is closed while the kit asks, a plan that replaces this one is a no, and a
        question that ends unanswered is taken down so a late yes can't approve anything."""
        tb = self.a.tools
        summary = _clean(str(getattr(action, "summary", "") or getattr(action, "kind", "do this")))  # kit_homelab
        lines = [ln.rstrip() for ln in summary.splitlines() if ln.strip()] or ["do this"]
        steps = [{"text": ln[:300], "status": "pending", "note": ""} for ln in lines[:40]]
        if len(lines) > 40:
            steps.append({"text": f"... and {len(lines) - 40} more lines", "status": "pending", "note": ""})
        plan = {"title": "Rose needs your yes", "steps": steps, "approval": "pending",
                "kit_action": getattr(action, "id", ""), "managed": True}
        tb.plan = plan
        tb.approved_until = 0       # kit_homelab: no earlier yes carries over to this question
        tb._push_plan()
        try:
            self.a.notch.ask_approval(plan)
        except Exception:  # noqa: BLE001
            pass
        self.waiting[plan["kit_action"]] = plan
        head = lines[0][:240] + (" (the rest is on the screen)" if len(lines) > 1 or len(lines[0]) > 240 else "")
        await self.a.notify(f"[System note] Before it does this, his yes is needed: {head}. Ask him in one short "
                            "sentence. His yes or no is recorded by itself (or call record_approval).")
        end = time.monotonic() + ASK_TIMEOUT_S
        try:
            while time.monotonic() < end:
                if tb.plan is not plan:
                    return False      # kit_homelab: replaced by another question: not a yes
                if plan.get("approval") == "approved":
                    tb.approved_until = 0     # his yes covers this one kit action, not Rose's own risky tools
                    return True
                if plan.get("approval") == "declined":
                    return False
                await asyncio.sleep(0.1)
            return None
        finally:
            self.waiting.pop(plan["kit_action"], None)
            if tb.plan is plan and plan.get("approval") == "pending":   # kit_homelab: unanswered: take it down
                plan["approval"] = "expired"
                tb.approved_until = 0
                try:
                    tb._push_plan()
                    self.a.notch.approval_settled()
                except Exception:  # noqa: BLE001
                    pass

    # ---- the two tools the model sees -----------------------------------------------------------------
    def _tools(self) -> list:
        if not self.ctx:
            return []
        tb = self.ctx.tools
        return [t for n in tb.names if (t := tb.get(n)) is not None and _callable(t)
                and n not in KIT_HIDDEN_TOOLS and kit_overlap.visible(n)]  # kit_homelab, kit_voice, kit_overlap

    async def _wait_ready(self) -> str:
        if self.ready is not None and not self.ready.is_set():
            try:
                await asyncio.wait_for(self.ready.wait(), 20)
            except asyncio.TimeoutError:
                return "error: the feature kit is still starting; try again in a moment"
        if not self.ctx:
            return f"error: {self.error or 'the feature kit is not running'}"
        return ""

    async def find(self, query: str, limit: int = 8) -> str:
        if (err := await self._wait_ready()):
            return err
        want = _words(query)
        scored = []
        for t in self._tools():
            hay = _words(f"{t.name.replace('_', ' ')} {t.description} {t.owner_skill.replace('_', ' ')}")
            name_hits = len(want & _words(t.name.replace("_", " ")))
            score = len(want & hay) + 2 * name_hits
            if score:
                scored.append((score, t))
        scored.sort(key=lambda x: (-x[0], x[1].name))
        if not scored:
            return kit_overlap.with_hint(query, f"No kit feature matches \"{query}\". Try other words, or use one "  # kit_overlap
                                         f"of your own tools. (The kit has {len(self._tools())} tools.)")
        lines = []
        for _s, t in scored[:max(1, min(int(limit or 8), 15))]:
            props = (t.parameters or {}).get("properties") or {}
            req = set((t.parameters or {}).get("required") or [])
            args = ", ".join(f"{k}{'' if k in req else '?'}: {(v or {}).get('type', 'string')}"
                             + (f" ({(v or {}).get('description')})" if (v or {}).get("description") else "")
                             for k, v in props.items())
            lines.append(f"- {t.name}({args}): {t.description}")
        return kit_overlap.with_hint(query, "Kit tools that fit (call kit_run with tool and args as a JSON object; "  # kit_overlap
                                     "? = optional):\n" + "\n".join(lines))

    async def run_tool(self, name: str, args: Any) -> str:
        if (err := await self._wait_ready()):
            return err
        name = str(name or "").strip()
        if isinstance(args, str):
            try:
                args = json.loads(args) if args.strip() else {}
            except json.JSONDecodeError:
                return "error: args must be a JSON object, like {\"city\": \"Delhi\"}"
        if not isinstance(args, dict):
            return "error: args must be a JSON object"
        if name in KIT_HIDDEN_TOOLS:                                   # kit_voice: Rose's own tool does it
            return hidden_reply(name)
        tools = {t.name: t for t in self._tools()}
        if not kit_overlap.visible(name):  # kit_overlap
            return f"error: Rose does this herself; use her own tool: {kit_overlap.KIT_HIDDEN_TOOLS[name]}"
        if name not in tools or not _callable(tools[name]):  # kit_homelab
            return f"error: the kit has no tool called {name}; use kit_find first"
        args, problem = _check_args(tools[name], args)  # kit_homelab
        if problem:
            return f"error: {problem}"
        task = asyncio.ensure_future(self.ctx.tools.call(name, args))
        end = time.monotonic() + QUICK_S
        while not task.done() and time.monotonic() < end and not self.waiting:
            await asyncio.wait({task}, timeout=0.2)       # a question for him ends the wait: the model must ask him
        if task.done():
            return self._result(name, task)
        self.background.add(task)
        task.add_done_callback(lambda t: (self.background.discard(t), asyncio.ensure_future(self._late(name, t))))
        if self.waiting:
            plan = next(iter(self.waiting.values()))
            return (f"NEEDS HIS YES: {plan['steps'][0]['text']}. It's shown on Rose Notch; ask him in one short "
                    "sentence and wait. When he answers, the result comes as a system note. Don't call it again.")
        return f"{name} is still working; its result comes as a system note when it's done."

    def _result(self, name: str, task: asyncio.Task) -> str:
        try:
            out = task.result()
        except Exception as exc:  # noqa: BLE001
            log.exception("kit tool %s failed", name)
            return f"error: {name} failed: {_clean(str(exc))[:200]}"
        if isinstance(out, (dict, list)):
            out = json.dumps(out, ensure_ascii=False, default=str)
        return _clean(str(out if out is not None else "Done."))[:4000]  # kit_homelab

    async def _late(self, name: str, task: asyncio.Task) -> None:
        if task.cancelled():
            return
        await self.a.notify(f"[System note] The kit tool {name} finished: {self._result(name, task)[:1500]} "
                            "Tell him the result in one or two short sentences.")


# ---- kit_homelab: what kit_run may call and with what --------------------------------------------------
def _clean(text: str) -> str:
    try:
        import kit_homelab
        return kit_homelab.redact(text)
    except Exception:  # noqa: BLE001
        return text


def _callable(t: Any) -> bool:
    """Not a hidden tool: a plain name, no owner-only switch in it, and not from a skill Rose keeps for herself."""
    from rosekit.core.tools import FORBIDDEN_TOOL_WORDS
    name = str(getattr(t, "name", ""))
    return (bool(TOOL_NAME.match(name)) and not any(w in name.lower() for w in FORBIDDEN_TOOL_WORDS)
            and getattr(t, "owner_skill", "") not in SKIP_SKILLS and callable(getattr(t, "handler", None)))


_TYPES = {"string": (str,), "integer": (int,), "number": (int, float), "boolean": (bool,), "array": (list,),
          "object": (dict,)}


def _check_args(t: Any, args: dict) -> tuple[dict, str]:
    """Only the arguments the tool declares, each of its declared kind. Anything else is dropped (and said)."""
    try:
        if len(json.dumps(args, default=str)) > MAX_ARGS_BYTES:
            return {}, "those arguments are too long"
    except (TypeError, ValueError):
        return {}, "args must be plain JSON values"
    props = (getattr(t, "parameters", None) or {}).get("properties") or {}
    out: dict = {}
    for key, value in args.items():
        if not isinstance(key, str) or key not in props:
            continue
        kind = str((props.get(key) or {}).get("type") or "")
        want = _TYPES.get(kind)
        if want and kind != "boolean" and isinstance(value, bool):
            return {}, f"{key} should be {kind}, not true/false"
        if want and not isinstance(value, want):
            if kind == "string" and isinstance(value, (int, float)):
                value = str(value)
            elif kind in ("integer", "number") and isinstance(value, str) \
                    and re.fullmatch(r"-?\d+(\.\d+)?", value.strip()):
                value = float(value) if kind == "number" else int(float(value))
            else:
                return {}, f"{key} should be {kind}"
        out[key] = value
    return out, ""


def _get(event: Any, key: str, default: Any = None) -> Any:
    if isinstance(event, dict):
        return event.get(key, default)
    data = getattr(event, "data", None)
    if isinstance(data, dict) and key in data:
        return data[key]
    return getattr(event, key, default)


def _loop_running() -> bool:
    try:
        asyncio.get_running_loop()
        return True
    except RuntimeError:
        return False

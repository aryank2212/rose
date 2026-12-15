"""ROSE on Rose Notch (notch/ in this repository): Rose reports its own work there the way a
coding agent does, as its own "ROSE" pill. What he asked, each tool as it runs, the reply, finished jobs, and a
plan waiting for approval, with Allow / Deny on Rose Notch that approve or reject it here.

Rose Notch listens on $XDG_RUNTIME_DIR/rose-notch.sock (one JSON line per event, the hook format of its
pipe.rs). A PermissionRequest keeps the connection open until someone clicks: Rose Notch writes back `allow` or
`deny`. If Rose Notch isn't running every call is a no-op, so Rose never waits on it.
"""
import asyncio
import json
import logging
import os
from pathlib import Path

log = logging.getLogger("rose.notch")
SOCK = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}") / "rose-notch.sock"
SESSION = "rose"
DECISION_WAIT_S = 105                # Rose Notch answers within its own 108 s


class Notch:
    def __init__(self, a):
        self.a = a
        self.pending: asyncio.Task | None = None      # the approval card on Rose Notch, if any
        self.started = False
        self.queue: asyncio.Queue | None = None       # events go out one at a time, in the order they happened
        self.worker: asyncio.Task | None = None

    @property
    def available(self) -> bool:
        return SOCK.exists()

    def _payload(self, event: str, **fields) -> dict:
        cwd = ""
        try:
            w = getattr(self.a, "dashboard", None)
            cwd = (w.last_ws if w else "") or str(Path.home())
        except Exception:
            cwd = str(Path.home())
        return {"hook_event_name": event, "session_id": SESSION, "cwd": cwd, "rose_agent": "rose", **fields}

    async def _write(self, payload: dict):
        """Connect and send one event line; returns the open connection, or None if Rose Notch isn't there."""
        try:
            r, w = await asyncio.wait_for(asyncio.open_unix_connection(str(SOCK)), 0.5)
            w.write((json.dumps(payload) + "\n").encode())
            await w.drain()
            return r, w
        except (OSError, asyncio.TimeoutError, ConnectionError):
            return None

    async def _drain(self):
        while True:
            payload, answer = await self.queue.get()
            conn = await self._write(payload)
            if answer is None:                            # fire and forget
                if conn:
                    conn[1].close()
            elif not conn:
                answer.set_result("")
            else:                                         # a card: its answer is awaited without holding up the queue
                asyncio.ensure_future(self._read_answer(conn, answer))

    @staticmethod
    async def _read_answer(conn, answer: asyncio.Future):
        r, w = conn
        try:
            line = await asyncio.wait_for(r.readline(), DECISION_WAIT_S)
            if not answer.done():
                answer.set_result(line.decode(errors="replace").strip())
        except (OSError, asyncio.TimeoutError, ConnectionError):
            if not answer.done():
                answer.set_result("")
        finally:
            w.close()

    def _enqueue(self, payload: dict, answer: asyncio.Future | None = None):
        if self.queue is None:
            self.queue = asyncio.Queue()
        if self.worker is None or self.worker.done():
            self.worker = asyncio.ensure_future(self._drain())
        if not self.started:
            self.started = True
            if payload["hook_event_name"] != "SessionStart":
                self.queue.put_nowait((self._payload("SessionStart"), None))
        self.queue.put_nowait((payload, answer))

    async def _send(self, payload: dict, wait: bool = False) -> str:
        if not wait:
            self._enqueue(payload)
            return ""
        answer = asyncio.get_running_loop().create_future()
        self._enqueue(payload, answer)
        return await answer

    def event(self, event: str, **fields):
        """Fire and forget, in order (call it from the event loop)."""
        if self.available:
            self._enqueue(self._payload(event, **fields))

    # ---- what Rose reports ------------------------------------------------------------------------
    def notice(self, app: str, kind: str, sender: str, text: str = ""):
        """A message or call for Rose Notch to show like a phone's notification, on the app's own pill.
        kind: message | ringing | call | ended | replied."""
        slug = "app-" + "".join(ch for ch in app.lower() if ch.isalnum())[:18]
        self.event("RoseNotification", rose_agent=slug, kind=kind, sender=sender[:80], text=text[:300])

    def prompt(self, text: str):
        self.event("UserPromptSubmit", prompt=text[:300])

    def tool_start(self, label: str, detail: str = ""):
        self.event("PreToolUse", tool_name=label[:60], tool_input={"command": detail[:120]} if detail else {})

    def tool_end(self, label: str, ok: bool):
        self.event("PostToolUse" if ok else "PostToolUseFailure", tool_name=label[:60], tool_input={})

    def reply(self, text: str):
        self.event("Stop", last_assistant_message=text[:400])

    def job_done(self, label: str, ok: bool, result: str):
        if ok:
            self.event("Stop", last_assistant_message=f"{label[:80]}: {result.splitlines()[0][:200] if result else 'done'}")
        else:
            self.event("StopFailure", message=f"{label[:80]} failed")

    # ---- live activities (notch/src/core/live.ts) ---------------------------------------------------
    def live(self, op: str, **fields):
        """Show something live on Rose Notch: a timer, a route, a stock, the voice conversation. One JSON line
        `{"live": {"op": …}}` on the same socket; fire and forget."""
        if self.available:
            if self.queue is None:
                self.queue = asyncio.Queue()
            if self.worker is None or self.worker.done():
                self.worker = asyncio.ensure_future(self._drain())
            self.queue.put_nowait(({"live": {"op": op, **fields}}, None))

    def voice(self, phase: str, heard: str = "", reply: str = ""):
        """Where the spoken conversation is: listening, thinking, working, speaking, or idle (over)."""
        state = (phase, heard, reply)
        if state == getattr(self, "_voice", None):
            return
        self._voice = state
        fields = {"phase": phase}
        if phase != "idle":
            fields.update(heard=heard[:200], reply=reply[:300])
        self.live("voice", **fields)

    # ---- approvals ---------------------------------------------------------------------------------
    def ask_approval(self, plan: dict):
        """A plan needs his yes: put an Allow / Deny card on Rose Notch. Whichever answer comes first wins, the
        notch's or his voice/window; the other is dropped."""
        if not self.available:
            return
        if self.pending and not self.pending.done():
            self.pending.cancel()
        steps = "; ".join(s["text"] for s in plan.get("steps", []))[:300]
        target = f"{plan.get('title', 'Plan')}: {steps}" if steps else plan.get("title", "Plan")
        self.pending = asyncio.ensure_future(self._approve(target))

    async def _approve(self, target: str):
        answer = await self._send(self._payload("PermissionRequest", tool_name="ROSE plan",
                                                tool_input={"command": target}), wait=True)
        plan = self.a.tools.plan
        if answer not in ("allow", "deny") or not plan or plan.get("approval") != "pending":
            return                                        # declined, timed out, or already answered elsewhere
        ok = answer == "allow"
        log.info("plan %s on Rose Notch", "approved" if ok else "rejected")
        self.a.caption("you", "Approved the plan on Rose Notch." if ok else "Rejected the plan on Rose Notch.", new=True)
        self.a.tools.set_approval(ok, "on Rose Notch")
        await self.a.send_text("(I approved the plan on Rose Notch, go ahead.)" if ok
                               else "(I rejected the plan on Rose Notch, don't do it.)")

    def approval_settled(self):
        """He answered by voice or in the window: take the card off Rose Notch."""
        if self.pending and not self.pending.done():
            self.pending.cancel()
            self.event("Interrupt")

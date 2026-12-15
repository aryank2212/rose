"""Twin mode: while it's on, every new WhatsApp or Instagram message gets a
reply drafted in your style and shown on the notch. Nothing is sent unless
you say "send it" (and then Allow). It never sends by itself; that is the
auto-texter's job, which only you can switch on in the settings window.
"""

from __future__ import annotations

from ..core.skills import Skill
from ..core.tools import tool


class Twin(Skill):
    name = "twin"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.on = False
        self.off = None
        self.pending: dict | None = None

    async def start(self) -> None:
        self.off = self.ctx.bus.on("message.received", self._got)

    async def stop(self) -> None:
        if self.off:
            self.off()

    async def _got(self, event) -> None:  # noqa: ANN001
        hub = self.ctx.messaging
        if not self.on or hub is None:
            return
        c = hub.store.contact(event.get("app", ""), event.get("handle", ""))
        if c is None:
            return
        try:
            text, _profile = await hub.draft(c, f"Reply naturally to their last message: {event.get('text', '')}")
        except Exception:  # noqa: BLE001 - no draft (e.g. one only the owner should answer): nothing to show
            return
        self.pending = {"app": c.app, "handle": c.handle, "label": c.label, "text": text}
        self.ctx.show("draft", f"Reply to {c.label}:\n{text}")

    @tool("twin_mode", "Turn twin mode on or off: drafts replies to new messages in the owner's style, never sends.",
          {"on": {"type": "boolean"}}, ["on"])
    async def twin_mode(self, on: bool) -> str:
        self.on = bool(on)
        if not on:
            self.pending = None
        return ("Twin mode on. I'll draft replies to new messages on your screen, and nothing goes out unless "
                "you tell me to send it." if on else "Twin mode off.")

    @tool("twin_send", "Send the reply twin mode drafted last (asks for Allow first).")
    async def twin_send(self) -> str:
        hub = self.ctx.messaging
        if not self.pending or hub is None:
            return "There's no drafted reply waiting."
        p = self.pending
        c = hub.store.contact(p["app"], p["handle"])
        if c is None:
            return "I lost track of who that was for."
        sent = await hub.send(c, p["text"], reason="twin mode draft")
        self.pending = None
        return f"Sent to {p['label']}." + ("" if sent.verified else " I couldn't confirm it arrived yet.")

    @tool("twin_skip", "Throw away the reply twin mode drafted.")
    async def twin_skip(self) -> str:
        self.pending = None
        return "Okay, dropped it."

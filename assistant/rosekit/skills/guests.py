"""Guest mode and voice profiles.

"Guest mode on" lets a friend talk to Rose: they get music, volume, the
weather, the time and space facts, and nothing else exists for them, so no
wording can reach your messages, files, accounts or settings. Only your own
voice can switch guest mode on or off (needs your voiceprint: rose enroll).

People you live with can be enrolled by name (rose enroll --name Riya) so
Rose greets them by name. A named voice never gets your powers.
"""

from __future__ import annotations

from ..core.skills import Skill
from ..core.tools import tool


class Guests(Skill):
    name = "guests"

    def _voice_id(self):  # noqa: ANN202
        app = self.ctx.extras.get("voice_loop")
        return getattr(app, "voice_id", None) if app else None

    @tool("guest_mode", "Let a friend use Rose with a small safe set of tools, or stop that.",
          {"on": {"type": "boolean"}}, ["on"])
    async def guest_mode(self, on: bool) -> str:
        vid = self._voice_id()
        if on and (vid is None or not vid.enrolled):
            return ("Guest mode needs your voiceprint first, so I can tell you apart. Run rose enroll once, then "
                    "turn on the voice check in settings.")
        self.ctx.extras["guest_mode"] = bool(on)
        self.ctx.show("mode", "Guest mode" if on else "")
        if on:
            tools = ", ".join(t.replace("_", " ") for t in self.ctx.settings.get("voice", "guest_tools")[:5])
            return f"Guest mode on. Friends can ask me for things like {tools}. Say guest mode off when they leave."
        return "Guest mode off."

    @tool("known_voices", "Whose voices Rose knows besides the owner's.")
    async def known_voices(self) -> str:
        vid = self._voice_id()
        if vid is None:
            return "The voice check is off, so I don't tell voices apart."
        names = sorted(vid.others)
        mine = "I know your voice" if vid.enrolled else "I don't have your voiceprint yet"
        return f"{mine}." + (f" I also know {', '.join(n.title() for n in names)}." if names else "")

    @tool("forget_voice", "Forget a named guest voice.", {"name": {"type": "string"}}, ["name"])
    async def forget_voice(self, name: str) -> str:
        vid = self._voice_id()
        if vid is None or not vid.forget(name):
            return f"I don't have a voice called {name}."
        return f"I've forgotten {name.title()}'s voice."

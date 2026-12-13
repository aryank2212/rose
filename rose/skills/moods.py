"""Moods: "coding mode", "gaming mode", "wind down". Each sets the theme,
do-not-disturb, brightness and music the way you wrote it in settings, and
"undo" puts everything back the way it was.
"""

from __future__ import annotations

from ..core.skills import Skill
from ..core.tools import tool
from ..desktop import extras


def parse_mood(text: str) -> dict[str, str]:
    out = {}
    for part in text.split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip().lower()] = v.strip()
    return out


class Moods(Skill):
    name = "moods"

    @tool("set_mood", "Switch the laptop to a mood: coding, gaming or wind_down (or one you added).",
          {"mood": {"type": "string"}}, ["mood"])
    async def set_mood(self, mood: str) -> str:
        key = mood.lower().replace(" ", "_").replace("-", "_").removesuffix("_mode")
        moods = self.ctx.settings["moods"]
        if key not in moods:
            return f"I know these moods: {', '.join(moods)}."
        want = parse_mood(moods[key])
        d = self.ctx.desktop
        done, reverts = [], []
        if "theme" in want:
            before = await extras.get_dark_theme()
            msg = await extras.set_theme(want["theme"] != "light")
            done.append(msg)
            if before is not None:
                reverts.append(lambda b=before: extras.set_theme(b))
        if "dnd" in want:
            done.append(await extras.set_dnd(want["dnd"] in ("on", "true", "yes")))
            reverts.append(lambda: extras.set_dnd(False))
        if "brightness" in want and d is not None and want["brightness"].isdigit():
            before_b = extras.volume_number(await d.set_brightness())
            done.append(await d.set_brightness(int(want["brightness"])))
            if before_b is not None:
                reverts.append(lambda b=before_b: d.set_brightness(b))
        music = want.get("music", "")
        if music and d is not None:
            # A playlist link or file opens in its player; a bare word resumes what's loaded.
            if "://" in music or "/" in music or "\\" in music:
                extras.open_path(music)
            else:
                await d.media("play")
            reverts.append(lambda: d.media("pause"))
            done.append("music on")

        async def revert() -> None:
            for r in reverts:
                await r()

        if reverts:
            self.ctx.undo.push(f"{key.replace('_', ' ')} mode", revert)
        self.ctx.show("mode", key.replace("_", " ").title())
        return f"{key.replace('_', ' ').capitalize()} mode on."

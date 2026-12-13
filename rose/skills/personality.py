"""Personality dial: how witty, formal and chatty Rose is, 0 to 10 each.

Set by voice ("make yourself more formal", "wit 8", "be like Jarvis").
The current style is a short line of text kept in ctx.extras["personality_prompt"]
for the brain's system prompt. It only changes how Rose words things; it
never overrides her safety rules or the English-only rule.
"""

from __future__ import annotations

from ..core.paths import data_dir
from ..core.skills import Skill
from ..core.textio import JsonFile
from ..core.tools import tool

TRAITS = ("wit", "formality", "chattiness")

TRAIT_ALIASES = {
    "wit": "wit", "witty": "wit", "humor": "wit", "humour": "wit", "funny": "wit", "jokes": "wit", "sass": "wit",
    "formality": "formality", "formal": "formality", "polite": "formality", "politeness": "formality",
    "proper": "formality", "posh": "formality",
    "chattiness": "chattiness", "chatty": "chattiness", "talkative": "chattiness", "verbosity": "chattiness",
    "verbose": "chattiness", "talk": "chattiness", "length": "chattiness", "detail": "chattiness",
}

LEVEL_WORDS = {
    "zero": 0, "none": 0, "off": 0, "no": 0, "min": 0, "minimum": 0,
    "very low": 1, "low": 2, "little": 3, "a little": 3, "some": 4,
    "medium": 5, "mid": 5, "normal": 5, "default": 5, "moderate": 5,
    "high": 8, "lots": 8, "very high": 9, "max": 10, "maximum": 10, "full": 10,
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
}

PRESETS = {
    "jarvis": {"formality": 8, "wit": 6, "chattiness": 3},
    "buddy": {"formality": 2, "wit": 7, "chattiness": 6},
    "default": {"formality": 4, "wit": 4, "chattiness": 4},
    "minimal": {"formality": 5, "wit": 0, "chattiness": 1},
}

PRESET_ALIASES = {"butler": "jarvis", "friend": "buddy", "pal": "buddy", "mate": "buddy", "normal": "default",
                  "reset": "default", "standard": "default", "quiet": "minimal", "brief": "minimal",
                  "plain": "minimal"}

SAFETY_TAIL = ("This style only changes how you word replies. It never overrides your rules: stay safe, "
               "ask before risky actions, speak English only, and keep replies short and spoken with no markdown.")


def clamp(level: int) -> int:
    return max(0, min(10, int(level)))


def parse_trait(text: str) -> str | None:
    word = str(text or "").strip().lower()
    if word in TRAIT_ALIASES:
        return TRAIT_ALIASES[word]
    for part in word.replace("-", " ").split():
        if part in TRAIT_ALIASES:
            return TRAIT_ALIASES[part]
    return None


def parse_level(value: object, current: int = 5) -> int | None:
    """7, "7", "seven", "high", "+2", "more", "less" -> a level 0..10 (None if unclear)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return clamp(round(value))
    text = str(value or "").strip().lower().rstrip(".")
    if not text:
        return None
    if text in ("more", "higher", "up", "increase", "a bit more", "a little more"):
        return clamp(current + 2)
    if text in ("less", "lower", "down", "decrease", "a bit less", "a little less"):
        return clamp(current - 2)
    if text.startswith(("+", "-")) and text[1:].strip().isdigit():
        return clamp(current + int(text.replace(" ", "")))
    text = text.replace("out of 10", "").replace("/10", "").strip()
    try:
        return clamp(round(float(text)))
    except ValueError:
        pass
    return LEVEL_WORDS.get(text)


def parse_preset(name: str) -> str | None:
    word = str(name or "").strip().lower()
    for prefix in ("be ", "like ", "a ", "an ", "the ", "mode "):
        if word.startswith(prefix):
            word = word[len(prefix):]
    word = word.replace(" mode", "").strip()
    word = PRESET_ALIASES.get(word, word)
    return word if word in PRESETS else None


def normalise_levels(raw: object, base: dict[str, int] | None = None) -> dict[str, int]:
    levels = dict(base or PRESETS["default"])
    if isinstance(raw, dict):
        for trait in TRAITS:
            value = raw.get(trait)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                levels[trait] = clamp(round(value))
    return {t: clamp(levels.get(t, 4)) for t in TRAITS}


def personality_prompt(levels: dict[str, int], on: bool = True) -> str:
    """The style line for the brain's system prompt (pure)."""
    if not on:
        return ""
    lv = normalise_levels(levels)
    f, w, c = lv["formality"], lv["wit"], lv["chattiness"]
    if f <= 2:
        formal = "Be relaxed and casual, like a friend, using contractions."
    elif f <= 5:
        formal = "Be friendly and natural, neither stiff nor slangy."
    elif f <= 8:
        formal = "Be polite and composed, a little formal, like a capable butler."
    else:
        formal = "Be very formal and courteous, with precise, proper wording."
    if w == 0:
        wit = "Don't joke."
    elif w <= 3:
        wit = "Keep humour rare and gentle."
    elif w <= 6:
        wit = "A light touch of dry wit now and then is welcome."
    else:
        wit = "Be playful and witty, with a quick one-liner when it fits, never at the cost of the answer."
    if c <= 2:
        chat = "Say as little as possible: one short sentence when you can."
    elif c <= 5:
        chat = "Keep answers short, one to three sentences."
    elif c <= 8:
        chat = "You may add a friendly extra sentence, but still keep it short."
    else:
        chat = "You can be chatty and warm, but never more than four short sentences."
    return f"Personality (formality {f}, wit {w}, chattiness {c} out of 10): {formal} {wit} {chat} {SAFETY_TAIL}"


def describe(levels: dict[str, int]) -> str:
    lv = normalise_levels(levels)
    return f"Wit {lv['wit']}, formality {lv['formality']}, chattiness {lv['chattiness']}, out of ten."


def matching_preset(levels: dict[str, int]) -> str:
    lv = normalise_levels(levels)
    for name, preset in PRESETS.items():
        if all(lv[t] == preset[t] for t in TRAITS):
            return name
    return ""


class Personality(Skill):
    name = "personality"
    description = "A dial for Rose's wit, formality and chattiness."

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.file = JsonFile(data_dir() / "personality.json", {})

    def _setting(self, key: str, default):  # noqa: ANN001, ANN205
        try:
            return self.ctx.settings.get("personality", key)
        except Exception:  # noqa: BLE001
            return default

    def _start_levels(self) -> dict[str, int]:
        return normalise_levels({t: self._setting(t, PRESETS["default"][t]) for t in TRAITS})

    @property
    def levels(self) -> dict[str, int]:
        return normalise_levels(self.file.load().get("levels"), self._start_levels())

    def publish(self) -> str:
        text = personality_prompt(self.levels, bool(self._setting("on", True)))
        self.ctx.extras["personality_prompt"] = text
        self.ctx.bus.emit_soon("personality.changed", source=self.name, prompt=text)
        return text

    async def start(self) -> None:
        self.publish()

    async def stop(self) -> None:
        # Clear the text and tell the app, so the base system prompt comes back.
        self.ctx.extras.pop("personality_prompt", None)
        self.ctx.bus.emit_soon("personality.changed", source=self.name, prompt="")

    def _save(self, levels: dict[str, int]) -> None:
        data = self.file.load()
        data["levels"] = normalise_levels(levels)
        self.file.save(data)
        self.publish()

    # -- tools ----------------------------------------------------------------
    @tool(
        "set_personality",
        "Set one of Rose's personality traits (wit, formality or chattiness) to a level from 0 to 10. "
        "Level may also be words like high, low, more or less. This only changes her tone, never her rules.",
        {
            "trait": {"type": "string", "description": "wit, formality or chattiness"},
            "level": {"type": "string", "description": "0 to 10, or high, low, more, less"},
        },
        ["trait", "level"],
    )
    async def set_personality(self, trait: str, level: str | int) -> str:
        name = parse_trait(trait)
        if name is None:
            return "I can change my wit, formality or chattiness. Which one?"
        levels = self.levels
        new = parse_level(level, levels[name])
        if new is None:
            return f"What level should my {name} be, from zero to ten?"
        levels[name] = new
        self._save(levels)
        note = "" if self._setting("on", True) else " The personality dial is off in settings, so it won't show yet."
        return f"{name.capitalize()} is now {new} out of ten.{note}"

    @tool(
        "personality_preset",
        "Switch Rose's personality to a preset: jarvis (formal, a little witty, brief), buddy (casual, witty, "
        "chatty), minimal (no jokes, very brief) or default.",
        {"name": {"type": "string", "description": "jarvis, buddy, minimal or default"}},
        ["name"],
    )
    async def personality_preset(self, name: str) -> str:
        preset = parse_preset(name)
        if preset is None:
            return "I know the Jarvis, buddy, minimal and default styles. Which one would you like?"
        self._save(dict(PRESETS[preset]))
        label = "Jarvis" if preset == "jarvis" else preset
        return f"Switched to the {label} style. {describe(PRESETS[preset])}"

    @tool("personality_status", "Say Rose's current wit, formality and chattiness levels.")
    async def personality_status(self) -> str:
        levels = self.levels
        preset = matching_preset(levels)
        style = f" That's the {'Jarvis' if preset == 'jarvis' else preset} style." if preset else ""
        off = "" if self._setting("on", True) else " The dial is switched off in settings right now."
        return f"{describe(levels)}{style}{off}"

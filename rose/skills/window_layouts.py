"""Window choreography: arrange windows by voice and keep named layouts.

"Put Firefox on the left and VS Code on the right", "terminal in the top
right", "code layout", "save this layout as study". Works on Hyprland
(hyprctl), X11 (wmctrl), KDE Wayland (kdotool, best effort) and Windows.
Every move can be undone: Rose remembers where each window was.

Layouts live in Rose's data folder as fractions of the screen, so a layout
saved on the laptop screen also fits a bigger monitor.
"""

from __future__ import annotations

import difflib
import re

from ..core import paths
from ..core.skills import Skill
from ..core.textio import JsonFile
from ..core.tools import tool
from ..desktop.base import Window, find_window
from . import _winctl
from ._winctl import Placed, Rect, Unsupported

# -- slots --------------------------------------------------------------------------
# Fractions of the usable screen: x, y, width, height.
SLOT_FRACTIONS: dict[str, tuple[float, float, float, float]] = {
    "left": (0, 0, 1 / 2, 1),
    "right": (1 / 2, 0, 1 / 2, 1),
    "top": (0, 0, 1, 1 / 2),
    "bottom": (0, 1 / 2, 1, 1 / 2),
    "full": (0, 0, 1, 1),
    "center": (0.15, 0.1, 0.7, 0.8),
    "left third": (0, 0, 1 / 3, 1),
    "center third": (1 / 3, 0, 1 / 3, 1),
    "right third": (2 / 3, 0, 1 / 3, 1),
    "left two thirds": (0, 0, 2 / 3, 1),
    "right two thirds": (1 / 3, 0, 2 / 3, 1),
    "top left": (0, 0, 1 / 2, 1 / 2),
    "top right": (1 / 2, 0, 1 / 2, 1 / 2),
    "bottom left": (0, 1 / 2, 1 / 2, 1 / 2),
    "bottom right": (1 / 2, 1 / 2, 1 / 2, 1 / 2),
}

# Spoken phrase -> slot. Longer phrases are tried first.
SLOT_WORDS: dict[str, str] = {
    "left half": "left", "left side": "left", "left": "left",
    "right half": "right", "right side": "right", "right": "right",
    "top half": "top", "upper half": "top", "top": "top",
    "bottom half": "bottom", "lower half": "bottom", "bottom": "bottom",
    "full screen": "full", "fullscreen": "full", "whole screen": "full", "entire screen": "full",
    "maximized": "full", "maximised": "full", "maximize": "full", "maximise": "full", "full": "full",
    "center": "center", "centre": "center", "middle": "center",
    "left third": "left third", "first third": "left third",
    "middle third": "center third", "center third": "center third", "centre third": "center third",
    "right third": "right third", "last third": "right third",
    "left two thirds": "left two thirds", "right two thirds": "right two thirds",
    "top left": "top left", "upper left": "top left", "left top": "top left",
    "top right": "top right", "upper right": "top right", "right top": "top right",
    "bottom left": "bottom left", "lower left": "bottom left", "left bottom": "bottom left",
    "bottom right": "bottom right", "lower right": "bottom right", "right bottom": "bottom right",
}
_SLOT_PATTERNS = [(re.compile(rf"\b{re.escape(p)}\b"), s) for p, s in sorted(SLOT_WORDS.items(), key=lambda kv: -len(kv[0]))]

_FILLER = re.compile(
    r"\b(please|can you|could you|i want|i'd like|put|move|place|snap|send|throw|stick|arrange|set|have|make|"
    r"tile|on|onto|to|in|into|at|the|of|screen|side|half|corner|quarter|window|one|a)\b"
)
_ACTIVE = {"", "this", "it", "this window", "current", "current window", "that", "focused", "me"}

ALIASES: dict[str, tuple[str, ...]] = {
    "vs code": ("code", "code-oss", "vscodium", "visual studio code"),
    "vscode": ("code", "code-oss", "vscodium", "visual studio code"),
    "visual studio code": ("code", "code-oss", "vscodium"),
    "code": ("code", "code-oss", "vscodium", "visual studio code"),
    "chrome": ("google-chrome", "chromium", "chrome"),
    "edge": ("msedge", "microsoft-edge"),
    "browser": ("firefox", "chromium", "google-chrome", "chrome", "brave-browser", "brave", "msedge", "zen"),
    "terminal": ("kitty", "alacritty", "foot", "wezterm", "ghostty", "gnome-terminal", "konsole",
                 "xterm", "windowsterminal", "terminal", "org.wezfurlong.wezterm"),
    "files": ("nautilus", "org.gnome.nautilus", "dolphin", "thunar", "nemo", "explorer"),
    "file manager": ("nautilus", "org.gnome.nautilus", "dolphin", "thunar", "nemo", "explorer"),
    "notes": ("obsidian", "notion", "notepad"),
    "music": ("spotify",),
}


def find_slot(text: str) -> tuple[str | None, str]:
    """The slot named in ``text`` and the text with that phrase removed."""
    low = text.lower().replace("-", " ")
    for pattern, slot in _SLOT_PATTERNS:
        m = pattern.search(low)
        if m:
            return slot, (low[: m.start()] + " " + low[m.end():])
    return None, low


def clean_name(text: str) -> str:
    text = _FILLER.sub(" ", text.lower())
    text = re.sub(r"[^\w .+#-]", " ", text)
    return re.sub(r"\s+", " ", text).strip(" .-")


def parse_arrangement(text: str) -> list[tuple[str, str | None]]:
    """Turn a spoken arrangement into ``[(window name, slot)]``.

    "Put Firefox on the left and VS Code on the right" ->
    ``[("firefox", "left"), ("vs code", "right")]``. A clause with no window
    ("put it on the left") gives "" for the window you're in. A slot of None
    means a window was named without a place.
    """
    low = text.lower().strip()
    if re.search(r"\b(side by side|next to each other)\b", low):
        rest = re.sub(r"\b(side by side|next to each other)\b", " ", low)
        names = [clean_name(p) for p in re.split(r"\s*(?:,|\band\b|&)\s*", rest)]
        names = [n for n in names if n]
        if len(names) >= 2:
            return [(names[0], "left"), (names[1], "right")]
    out: list[tuple[str, str | None]] = []
    for clause in re.split(r"\s*(?:,|;|\band then\b|\bthen\b|\band\b|&|\bwith\b)\s*", low):
        if not clause.strip():
            continue
        slot, rest = find_slot(clause)
        name = clean_name(rest)
        if slot is None and not name:
            continue
        out.append((name, slot))
    return out


def slot_rect(slot: str, area: Rect, gap: int = 0) -> Rect:
    """Pixel rectangle for a named slot inside the usable screen ``area``."""
    return frac_rect(SLOT_FRACTIONS[slot], area, gap)


def frac_rect(frac: tuple[float, float, float, float], area: Rect, gap: int = 0) -> Rect:
    ax, ay, aw, ah = area
    fx, fy, fw, fh = frac
    # Round the edges, not the sizes, so neighbouring slots meet exactly.
    x0, x1 = ax + round(fx * aw), ax + round((fx + fw) * aw)
    y0, y1 = ay + round(fy * ah), ay + round((fy + fh) * ah)
    gap = max(0, int(gap))
    return x0 + gap, y0 + gap, max(50, x1 - x0 - 2 * gap), max(50, y1 - y0 - 2 * gap)


def load_frac(value: object) -> tuple[float, float, float, float]:
    """A saved fraction list, made safe: numbers in 0..1 that stay on the screen."""
    try:
        fx, fy, fw, fh = (float(v) for v in value)  # type: ignore[union-attr]
    except (TypeError, ValueError):
        return 0.0, 0.0, 1.0, 1.0
    vals = [v if v == v and abs(v) != float("inf") else 0.0 for v in (fx, fy, fw, fh)]  # no NaN or inf
    fx, fy, fw, fh = (min(max(v, 0.0), 1.0) for v in vals)
    fx, fy = min(fx, 0.95), min(fy, 0.95)
    return fx, fy, min(max(fw, 0.05), 1.0 - fx), min(max(fh, 0.05), 1.0 - fy)


def rect_to_frac(rect: Rect, area: Rect) -> list[float]:
    ax, ay, aw, ah = area
    x, y, w, h = rect
    aw, ah = max(1, aw), max(1, ah)
    fx = min(max((x - ax) / aw, 0.0), 0.95)
    fy = min(max((y - ay) / ah, 0.0), 0.95)
    fw = min(max(w / aw, 0.05), 1.0 - fx)
    fh = min(max(h / ah, 0.05), 1.0 - fy)
    return [round(fx, 4), round(fy, 4), round(fw, 4), round(fh, 4)]


def match_window(windows: list[Window], name: str) -> Window | None:
    """Fuzzy match a spoken app name to a window (exact, contains, alias, then close spelling)."""
    name = name.lower().strip()
    if not name or not windows:
        return None
    hit = find_window(windows, name)
    if hit:
        return hit
    squashed = name.replace(" ", "")
    for alias_key in (name, squashed):
        for candidate in ALIASES.get(alias_key, ()):
            hit = find_window(windows, candidate)
            if hit:
                return hit
    hit = find_window(windows, squashed)
    if hit:
        return hit
    # Close spellings ("fire fox", "spotfy") against app names and title words.
    keys: dict[str, Window] = {}
    for w in windows:
        if w.app:
            keys.setdefault(w.app.lower(), w)
        for word in re.findall(r"[\w.+-]{3,}", w.title.lower()):
            keys.setdefault(word, w)
    close = difflib.get_close_matches(squashed, list(keys), n=1, cutoff=0.75)
    return keys[close[0]] if close else None


def layout_name_in(text: str, names: list[str]) -> str | None:
    """"code layout", "switch to my study layout" -> the saved name, if there is one."""
    low = re.sub(r"[^\w ]", " ", text.lower())
    low = re.sub(r"\b(apply|use|load|switch to|go to|set up|setup|restore|open|my|the|layout|please|windows)\b",
                  " ", low)
    low = re.sub(r"\s+", " ", low).strip()
    by_low = {n.lower(): n for n in names}
    return by_low.get(low)


def parse_presets(lines: list) -> dict[str, str]:
    """Settings presets look like "code = code on the left two thirds and firefox on the right third"."""
    out = {}
    for line in lines or []:
        name, sep, spec = str(line).partition("=")
        if sep and name.strip() and spec.strip():
            out[name.strip().lower()] = spec.strip()
    return out


SLOT_SPOKEN = {
    "left": "on the left", "right": "on the right", "top": "at the top", "bottom": "at the bottom",
    "full": "full screen", "center": "in the middle",
}


def spoken_slot(slot: str) -> str:
    return SLOT_SPOKEN.get(slot, f"in the {slot}")


def label(name: str, window: Window) -> str:
    text = name.strip() or window.app or window.title or "that window"
    if not text.islower():
        return text
    return " ".join(w.upper() if len(w) <= 2 else w.capitalize() for w in text.split())


def join_and(parts: list[str]) -> str:
    if len(parts) <= 1:
        return "".join(parts)
    return ", ".join(parts[:-1]) + " and " + parts[-1]


class WindowLayouts(Skill):
    name = "window_layouts"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.store = JsonFile(paths.data_dir() / "window_layouts.json", {})
        self._mover: _winctl.Mover | None = None

    def mover(self) -> _winctl.Mover:
        if self._mover is None:
            self._mover = _winctl.make_mover(self.ctx.platform, _winctl.current_kind(self.ctx))
        return self._mover

    def _gap(self) -> int:
        return int(self.ctx.settings.get("layouts", "gap"))

    def _layouts(self) -> dict:
        data = self.store.load()
        return data if isinstance(data, dict) else {}

    def _presets(self) -> dict[str, str]:
        return parse_presets(self.ctx.settings.get("layouts", "presets"))

    def _remember_undo(self, before: list[Placed], what: str) -> None:
        mover = self.mover()

        async def revert() -> str:
            for p in before:
                try:
                    await mover.restore(p)
                except Exception:  # noqa: BLE001 - a closed window just stays closed
                    continue
            return "Windows put back."

        self.ctx.undo.push(what, revert)

    # -- arranging ---------------------------------------------------------------------
    async def _place(self, plan: list[tuple[str, str]]) -> str:
        """Move windows into slots. ``plan`` is [(spoken window name, slot)]."""
        mover = self.mover()
        windows = await mover.windows(everywhere=True)
        active = await mover.active()
        area = await mover.area_for(active)
        gap = self._gap()
        free = list(windows)
        moves: list[tuple[str, Placed, str]] = []
        missing: list[str] = []
        for name, slot in plan:
            if name in _ACTIVE:
                hit = next((p for p in free if active and p.window.id == active.window.id), None)
            else:
                win = match_window([p.window for p in free], name)
                hit = next((p for p in free if win is not None and p.window.id == win.id), None)
            if hit is None:
                missing.append(name or "the window you're in")
                continue
            free.remove(hit)
            moves.append((name, hit, slot))
        if not moves:
            return f"I couldn't find {join_and(missing)} open." if missing else "There's nothing to move."
        before = [Placed(**{**p.__dict__, "extra": {}}) for _, p, _ in moves]
        done = []
        for name, p, slot in moves:
            await mover.move(p, slot_rect(slot, area, gap))
            done.append(f"{label(name, p.window)} {spoken_slot(slot)}")
        self._remember_undo(before, f"arranging {len(moves)} window{'s' if len(moves) != 1 else ''}")
        self.ctx.activity.record("windows", "Arranged windows: " + join_and(done))
        reply = join_and(done) + "."
        if missing:
            reply += f" I couldn't find {join_and(missing)}."
        return reply

    @tool(
        "arrange_windows",
        "Arrange open windows on the screen by voice, e.g. 'put Firefox on the left and VS Code on the right', "
        "'terminal in the top right', 'this window full screen', or a saved layout name like 'code layout'. "
        "Places: left, right, top, bottom, full, center, left/middle/right third, left/right two thirds, "
        "top left, top right, bottom left, bottom right.",
        {"instruction": {"type": "string", "description": "The arrangement in the owner's words."}},
        ["instruction"],
    )
    async def arrange_windows(self, instruction: str) -> str:
        try:
            names = list(self._layouts()) + list(self._presets())
            saved = layout_name_in(instruction, names)
            if saved:
                return await self._apply(saved)
            plan = parse_arrangement(instruction)
            unplaced = [n for n, s in plan if s is None]
            plan_ok = [(n, s) for n, s in plan if s is not None]
            if not plan_ok:
                return "Tell me where, like Firefox on the left and VS Code on the right."
            reply = await self._place(plan_ok)  # type: ignore[arg-type]
            if unplaced:
                reply += f" I didn't catch where to put {join_and(unplaced)}."
            return reply
        except Unsupported as exc:
            return str(exc)

    # -- layouts -----------------------------------------------------------------------------
    @tool(
        "save_layout",
        "Save where the windows on the current screen are as a named layout, e.g. 'save this layout as study'.",
        {"name": {"type": "string", "description": "A short name like study or code."}},
        ["name"],
    )
    async def save_layout(self, name: str) -> str:
        key = name.lower().rsplit(" as ", 1)[-1]  # "save this layout as study" -> "study"
        key = re.sub(r"\s+", " ", re.sub(r"\b(layout|my|the|this|called|named)\b|[^\w ]", " ", key)).strip()
        if not key:
            return "What should I call this layout?"
        try:
            mover = self.mover()
            wins = await mover.windows()
            active = await mover.active()
            area = await mover.area_for(active)
        except Unsupported as exc:
            return str(exc)
        wins = [p for p in wins if not p.minimized and p.rect[2] > 0 and p.rect[3] > 0]
        if not wins:
            return "There are no windows on this screen to save."
        entries = [{"app": p.window.app, "title": p.window.title[:80], "frac": rect_to_frac(p.rect, area),
                    **({"maximized": True} if p.maximized else {})}
                   for p in wins]
        data = self._layouts()
        replaced = key in data
        data[key] = {"windows": entries}
        self.store.save(data)
        self.ctx.activity.record("windows", f"Saved window layout {key}")
        return f"{'Updated' if replaced else 'Saved'} the {key} layout with {len(entries)} window{'s' if len(entries) != 1 else ''}."

    async def _apply(self, key: str) -> str:
        layouts = self._layouts()
        if key in layouts:
            return await self._apply_saved(key, layouts[key].get("windows", []))
        presets = self._presets()
        if key in presets:
            plan = [(n, s) for n, s in parse_arrangement(presets[key]) if s is not None]
            if not plan:
                return f"The {key} preset in settings doesn't name any places."
            return await self._place(plan)  # type: ignore[arg-type]
        return f"I don't have a layout called {key}."

    async def _apply_saved(self, key: str, entries: list[dict]) -> str:
        mover = self.mover()
        windows = await mover.windows(everywhere=True)
        active = await mover.active()
        area = await mover.area_for(active)
        free = list(windows)
        before: list[Placed] = []
        placed, missing = 0, []
        for e in entries:
            app = str(e.get("app", "")).lower()
            title = str(e.get("title", "")).lower()
            same_app = [p for p in free if app and p.window.app.lower() == app]
            if same_app:
                same_app.sort(key=lambda p: -difflib.SequenceMatcher(None, p.window.title.lower(), title).ratio())
                hit = same_app[0]
            else:
                win = match_window([p.window for p in free], app or title)
                hit = next((p for p in free if win is not None and p.window.id == win.id), None)
            if hit is None:
                missing.append(app or title or "a window")
                continue
            free.remove(hit)
            before.append(Placed(**{**hit.__dict__, "extra": {}}))
            frac = load_frac(e.get("frac", [0, 0, 1, 1]))
            await mover.move(hit, frac_rect(frac, area, self._gap()))
            if e.get("maximized") is True:
                await mover.maximize(hit)
            placed += 1
        if not placed:
            return f"None of the windows from the {key} layout are open."
        self._remember_undo(before, f"the {key} layout")
        self.ctx.activity.record("windows", f"Applied window layout {key}")
        reply = f"{key.capitalize()} layout: {placed} window{'s' if placed != 1 else ''} placed."
        if missing:
            unique = list(dict.fromkeys(missing))
            reply += f" {join_and(unique[:3])} {'isn' if len(unique) == 1 else 'aren'}'t open."
        return reply

    @tool(
        "apply_layout",
        "Put windows back into a saved layout or a preset from settings, e.g. 'study layout'.",
        {"name": {"type": "string"}},
        ["name"],
    )
    async def apply_layout(self, name: str) -> str:
        names = list(self._layouts()) + list(self._presets())
        key = layout_name_in(name, names) or name.lower().strip()
        try:
            return await self._apply(key)
        except Unsupported as exc:
            return str(exc)

    @tool("list_layouts", "Say which window layouts are saved.")
    async def list_layouts(self) -> str:
        saved = sorted(self._layouts())
        presets = sorted(set(self._presets()) - set(saved))
        if not saved and not presets:
            return "No layouts yet. Arrange your windows and say save this layout as a name."
        parts = []
        if saved:
            parts.append("Saved layouts: " + join_and(saved) + ".")
        if presets:
            parts.append("Presets: " + join_and(presets) + ".")
        return " ".join(parts)

    @tool("forget_layout", "Delete a saved window layout by name.", {"name": {"type": "string"}}, ["name"])
    async def forget_layout(self, name: str) -> str:
        data = self._layouts()
        key = layout_name_in(name, list(data)) or name.lower().strip()
        if key not in data:
            return f"I don't have a saved layout called {key}."
        old = data.pop(key)
        self.store.save(data)

        async def revert() -> str:
            again = self._layouts()
            again[key] = old
            self.store.save(again)
            return f"The {key} layout is back."

        self.ctx.undo.push(f"forgetting the {key} layout", revert)
        return f"Forgot the {key} layout."

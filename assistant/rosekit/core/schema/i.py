"""Settings for window layouts, the Home Assistant link and the translator lens."""

SCHEMA = {
    "layouts": {
        "gap": (int, 0, "Pixels of space around each window when Rose arranges windows."),
        "presets": (list, [
            "code = code on the left two thirds and firefox on the right third",
            "research = firefox on the left and obsidian on the right",
        ], "Built-in layouts as 'name = arrangement in words'. Saved layouts with the same name win."),
    },
    "home": {
        "url": (str, "http://anton:8123", "Home Assistant address (on your homelab)."),
        "ask_for": (list, ["heater", "geyser", "iron", "oven", "lock"],
                    "Entity ids or words: switching these on or off asks you first (a plug could power anything)."),
        "timeout": ((int, float), 8.0, "Seconds to wait for Home Assistant."),
    },
    "translator": {
        "seconds": (int, 20, "How long the English translation stays on screen."),
        "use_vision": (bool, True, "Read foreign text with the brain's vision first (tesseract often only knows English)."),
    },
}

"""Settings for the HUD, boot sequence, welcome back and mission clock (team a)."""

SCHEMA = {
    "hud": {
        "boot_sequence": (bool, True, "Say 'All systems online' and a short roll call when Rose starts."),
        "away_minutes": (int, 45, "Minutes without a voice command before Rose says welcome back."),
        "welcome_back": (bool, True, "Say one line on what happened while you were away."),
        "alpha": ((int, float), 0.85, "How solid the HUD overlay is, from 0.3 (faint) to 1.0 (solid)."),
        "refresh_seconds": ((int, float), 2.0, "How often the HUD page state is refreshed, in seconds."),
        "mission_badge": (bool, True, "Show the nearest mission countdown on the notch badge."),
    },
}

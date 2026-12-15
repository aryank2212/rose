"""Settings for team b's features: protocols, suit sounds and the agent squad."""

SCHEMA = {
    "protocols": {
        "countdown": (int, 3, "Seconds of spoken countdown before a protocol starts (0 to skip)."),
        "step_pause": ((int, float), 0.4, "Seconds to wait between protocol steps."),
        "focus_app": (str, "", "App the built-in focus protocol opens (empty skips that step)."),
    },
    "suit_sounds": {
        "on": (bool, True, "Play short chimes when Rose starts listening, finishes a job, warns or hits an error."),
        "volume": ((int, float), 0.25, "Chime volume from 0 to 1."),
    },
    "squad": {
        "max_jobs": (int, 4, "How many squad jobs run at the same time."),
        "job_timeout": (int, 120, "Seconds before one squad job is given up."),
    },
}

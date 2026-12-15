"""Settings for sound sense, clap wake, the personality dial and live captions."""

SCHEMA = {
    "sound_sense": {
        "on": (bool, False, "Listen for the cooker whistle, alarm beeps and the doorbell (off unless you switch it "
                            "on). Runs on this laptop only; no sound is ever saved or sent."),
        "kinds": (list, ["whistle", "alarm", "doorbell"], "Which sounds to notice: whistle, alarm, doorbell."),
        "cooldown_seconds": (int, 120, "Seconds before the same kind of sound is announced again."),
    },
    "clap_wake": {
        "on": (bool, False, "Wake Rose with a double clap (off unless you switch it on)."),
        "sensitivity": (int, 5, "How easily a clap counts, 1 (needs a loud clap) to 10 (a light clap)."),
    },
    "personality": {
        "on": (bool, True, "Let the personality dial shape how Rose talks."),
        "wit": (int, 4, "Starting wit level, 0 to 10."),
        "formality": (int, 4, "Starting formality level, 0 to 10."),
        "chattiness": (int, 4, "Starting chattiness level, 0 to 10."),
    },
    "captions": {
        "translate": (bool, True, "Turn speech in other languages into English captions (uses a multilingual "
                                  "Whisper model). Off: English speech only, with the English-only model."),
        "model": (str, "base", "Whisper model used when translating (tiny, base, small)."),
        "chunk_seconds": (int, 4, "Seconds of sound per caption, 3 to 5."),
        "font_size": (int, 26, "Caption text size."),
    },
}

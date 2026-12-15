"""Settings for team L's skills: decks, prototypes, file finder, price watch,
body breaks and easter eggs."""

SCHEMA = {
    "decks": {
        "folder": (str, "~/Documents/Rose/decks", "Where spoken outlines are saved as slide decks."),
        "format": (str, "auto", "auto (PowerPoint when python-pptx is installed, else HTML), pptx or html."),
        "open_after": (bool, True, "Open the deck when it's ready."),
    },
    "prototypes": {
        "folder": (str, "~/Documents/Rose/prototypes", "Where landing page prototypes are saved."),
        "open_after": (bool, True, "Open the prototype in the browser when it's ready."),
    },
    "finder": {
        "folders": (list, ["~/Documents", "~/Desktop", "~/Downloads", "~/code"],
                    "Folders the file finder indexes on this laptop."),
        "max_files": (int, 20000, "Most files the file finder indexes."),
        "max_kb": (int, 20, "How much of each file (in KB) is indexed."),
        "expand_query": (bool, True, "Ask the AI brain for related words for your search (only your words are sent, "
                                     "never file contents)."),
    },
    "price": {
        "check_hour": (int, 10, "Hour of the day (0 to 23) when watched prices are checked."),
        "timeout": ((int, float), 20.0, "Seconds to wait for a shop page."),
    },
    "breaks": {
        "enabled": (bool, True, "Remind you to rest your eyes, drink water and stretch while you work."),
        "eyes_minutes": (int, 20, "Minutes between eye breaks (the 20-20-20 rule)."),
        "water_minutes": (int, 60, "Minutes between water reminders."),
        "posture_minutes": (int, 45, "Minutes between posture and stretch reminders."),
        "idle_gap_minutes": (int, 5, "Being away this long counts as a break and resets the clocks."),
        "quiet": (str, "23:00-08:00", "No break reminders in this time window (HH:MM-HH:MM)."),
    },
    "eggs": {
        "enabled": (bool, True, "Hidden lines and science quotes when you finish something big."),
        "chance": ((int, float), 0.3, "Chance (0 to 1) of a quote after an achievement."),
        "cooldown_minutes": (int, 120, "Least minutes between two achievement quotes."),
    },
}

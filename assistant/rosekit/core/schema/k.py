"""Settings for the docker deck, log detective and backup guardian (team k)."""

SCHEMA = {
    "docker_deck": {
        "open_page": (bool, False, "Open the live Docker deck page every time you ask for the deck."),
        "max_per_ask": (int, 10, "Most containers Rose will restart, stop or start in one go."),
        "max_log_lines": (int, 200, "Most log lines Rose shows for one container."),
        "timeout_seconds": (int, 30, "How long Rose waits for docker on the homelab."),
    },
    "log_detective": {
        "since_hours": (int, 2, "How many hours of logs the log detective reads."),
        "max_lines": (int, 300, "Most log lines fetched from the homelab per look."),
        "keep_lines": (int, 40, "Grouped log lines kept for the explanation (worst first)."),
    },
    "backup": {
        "checks": (list, [], "Backups to check, each 'name|kind|target|max_age_hours'. Kinds: file, dir, "
                             "command, restic (homelab) and local (this laptop)."),
        "check_time": (str, "09:00", "When the daily backup check runs (local time, like 09:00)."),
        "daily": (bool, True, "Check backups once a day and tell you only if one is late or failing."),
        "include_immich": (bool, False, "Also check homelab.immich_backup_cmd. Leave off if that command runs a backup "
                                          "instead of printing the last backup time."),
        "immich_max_age_hours": (int, 26, "How old the Immich backup may get before it counts as late."),
        "timeout_seconds": (int, 60, "How long one backup check may take on the homelab."),
    },
}

"""Settings for the developer tools: project scaffolder, CI announcer, skill forge and self-upgrade."""

SCHEMA = {
    "scaffold": {
        "root": (str, "~/code", "Folder where new projects are created."),
        "default_kind": (str, "python", "Project kind when you don't say one: python, node, web, fastapi or cli."),
        "make_venv": (bool, True, "Create a .venv for new Python projects."),
    },
    "ci": {
        "repos": (list, [], "Repos whose GitHub Actions builds Rose announces, like rose or owner/rose. "
                            "Empty means the repos listed under [github] repos."),
        "minutes": (int, 3, "How often Rose checks your builds, in minutes."),
        "announce": (bool, True, "Tell you when a build passes or fails."),
        "explain_failures": (bool, True, "Read the end of a failed job's log and say in a sentence why it failed."),
    },
    "upgrade": {
        "repo": (str, "aryank2212/rose", "GitHub repo Rose updates from (owner/name)."),
        "weekly_check": (bool, True, "Check once a week for a newer Rose and tell you (never installs by itself)."),
    },
    "forge": {
        "max_bytes": (int, 40000, "Largest skill file the skill forge will keep."),
        "repair_tries": (int, 1, "How many times the forge asks the brain to fix code that failed the safety check."),
    },
}

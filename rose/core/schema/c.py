"""Settings for the security watchers (team c): threat board, network radar,
link and file scanner, scam shield. All of them only look and tell; none of
them blocks, bans, kills or changes anything."""

SCHEMA = {
    "threat": {
        "watch": (bool, True, "Watch the homelab for failed SSH logins, new open ports and odd traffic."),
        "minutes": (int, 10, "How often (and how far back) the threat board checks the homelab."),
        "failed_logins_notice": (int, 5, "Failed SSH logins in one check that earn a normal notice."),
        "failed_logins_high": (int, 20, "Failed SSH logins in one check that earn an urgent notice."),
        "traffic_factor": ((int, float), 5.0, "Flag traffic this many times above its recent average."),
    },
    "radar": {
        "watch": (bool, True, "Look for new devices on the Wi-Fi in the background."),
        "minutes": (int, 5, "How often the network radar looks at the neighbour table."),
        "active_sweep": (bool, False, "Linux only: ping the local /24 before reading the table (finds quiet devices)."),
        "sweep_concurrency": (int, 32, "How many pings run at once during an active sweep."),
    },
    "scanner": {
        "online": (bool, True, "Ask abuse.ch (URLhaus, MalwareBazaar) about links and file hashes."),
        "send_query": (bool, False, "Send a link's ?query part to URLhaus too (off keeps tokens private)."),
        "risk_threshold": (int, 3, "Heuristic score at which a link or file is called risky."),
    },
    "scam": {
        "watch": (bool, True, "Check incoming messages Rose already receives for scam signs."),
        "threshold": (int, 5, "Scam score at which Rose warns you about a message."),
    },
}

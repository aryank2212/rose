"""What left this PC today, and a switch so that nothing does.

Every call to a cloud service is counted (analytics kind "cloud"): the Gemini Live voice session, Gemini text models
(answers, summaries, drafts, memory learning), embeddings, Google Search lookups, coding agents that run in the cloud
(Claude, Codex, Gemini CLI) and Telegram. The Analytics page shows today's counts.

Offline mode ("nothing leaves this PC"): the Qwen brain answers, and lookups, watches, embeddings, memory learning, reply
drafts by model, Telegram forwarding and cloud coding agents are refused until it is turned off again.
"""
import time

import analytics
import interaction

SERVICES = {"gemini-live": "Gemini voice (live session)", "gemini-text": "Gemini text models", "gemini-embed": "Gemini embeddings",
            "google-search": "Google Search (live lookups)", "agent": "cloud coding agents", "telegram": "Telegram",
            "backup-text": "backup brain (your own second provider key)"}
CLOUD_AGENTS = ("claude", "codex", "gemini", "copilot", "kilo-cloud")


def record(service: str, detail: str = ""):
    analytics.record("cloud", service, True, 0, detail[:80])


def offline() -> bool:
    return bool(interaction.get().get("offline", False))


def refuse(what: str) -> str | None:
    """None if allowed; otherwise the sentence to give instead."""
    return f"error: offline mode is on, so {what} can't be used (nothing leaves this PC); say 'go online' to allow it" if offline() else None


def today(now: float | None = None) -> dict[str, int]:
    now = now or time.time()
    lt = time.localtime(now)
    start = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))
    out: dict[str, int] = {}
    for r in analytics.rows("cloud", since=start, limit=50_000):
        out[r["name"]] = out.get(r["name"], 0) + 1
    return out


def who_sees() -> str:
    """A friend build says plainly what its maker can see: nothing, since no link to them exists."""
    import config
    import friend_link
    paired = friend_link.who_sees()
    if not config.FRIEND:
        return paired
    maker = config.OWNER_NAME or "the person who made this build"
    return (f" This is a friend build made by {maker}. Your keys, files, memory and messages stay on this PC. {maker} "
            f"can't see or control it, unless you pair your ROSEs, and then only what you say yes to.") + paired


def text() -> str:
    t = today()
    mode = ("Offline mode is ON: nothing leaves this PC." if offline() else "Offline mode is off.") + who_sees()
    if not t:
        return f"Nothing has gone to a cloud service today. {mode}"
    return "Sent today: " + ", ".join(f"{SERVICES.get(k, k)} {v}x" for k, v in sorted(t.items(), key=lambda kv: -kv[1])) + f". {mode}"


def snapshot() -> dict:
    return {"offline": offline(), "who_sees": who_sees().strip(), "today": [{"service": SERVICES.get(k, k), "key": k, "count": v}
                                            for k, v in sorted(today().items(), key=lambda kv: -kv[1])]}

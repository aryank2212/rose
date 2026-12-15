"""One snapshot of everything ROSE has measured and learned, for the Analytics page and Rose Notch."""
import adapt
import analytics
import interaction
import memory
import predict
import research
import shortcuts


def snapshot(days: int = 7) -> dict:
    return {
        "analytics": analytics.summary(days),
        "habits": predict.snapshot(),
        "learned": adapt.snapshot(),
        "shortcuts": shortcuts.store.snapshot(),
        "watches": research.snapshot(),
        "settings": interaction.get(),
        "preferences": [{"key": p["key"], "value": p["value"], "source": p["source"]} for p in memory.preferences()],
        "memory": memory.counts(),
        "voice": voice(),
        "privacy": _safe(lambda: __import__("privacy").snapshot(), {"offline": False, "today": []}),
        "practice": _safe(lambda: __import__("coach").stats(), {}),
        "spending": _safe(lambda: __import__("expenses").summary("this month"), ""),
        "backups": _backups(),
    }


def _safe(fn, default):
    try:
        return fn()
    except Exception:                                                # noqa: BLE001
        return default


_bk = {"at": 0.0, "unpushed": []}


def _backups() -> dict:
    """Cheap: the last backup's time, and the projects with unpushed work (looked at most every ten minutes)."""
    import time
    import backups
    if time.time() - _bk["at"] > 600:
        _bk["at"], _bk["unpushed"] = time.time(), _safe(backups.unpushed, [])
    return {"last": backups.last_backup(), "unpushed": _bk["unpushed"][:8]}


def voice() -> dict:
    import voicegate
    g = voicegate.gate
    return {"learned": g.learned, "enabled": g.enabled, "samples": len(g.samples), "kind": g.kind, "enrolling": g.enrolling()}

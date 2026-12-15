"""Help with what is on the screen, read directly when possible: the focused Chrome tab's text through Rose Hands is
exact and instant; anything else (a terminal, an app) is looked at with a screenshot (look_at_screen)."""
import logging

log = logging.getLogger("rose.screenhelp")
LIMIT = 8000


async def read(question: str = "") -> tuple[str, str]:
    """(where it came from, the text). Empty text: use a screenshot instead."""
    import deskctx
    try:
        w = deskctx.current()
    except Exception:                                                # noqa: BLE001
        w = {}
    app = (w.get("app") or "").lower()
    if "chrom" in app or "brave" in app:
        try:
            from browser_bridge import bridge
            if bridge.connected:
                text = str(await bridge.call("text", timeout=10))
                if text and not text.startswith("error"):
                    return f"the Chrome tab \"{w.get('title', '')[:80]}\"", text[:LIMIT]
        except Exception as e:                                       # noqa: BLE001
            log.debug("screen help: no page text (%s)", e)
    return f"{w.get('app') or 'the screen'} \"{(w.get('title') or '')[:80]}\"", ""

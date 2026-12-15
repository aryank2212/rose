"""'Open Instagram' must just open it: the model is told to, is offered the tools, and the browser tool can do Instagram's
inbox and replies. Run: .venv/bin/python tests/test_open_sites.py"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import fastpath  # noqa: E402
import prompt  # noqa: E402
import toolpick  # noqa: E402
import tools  # noqa: E402

fails = 0


def check(name, ok):
    global fails
    print(("PASS " if ok else "FAIL ") + name)
    fails += not ok


p = prompt.system_prompt()
check("the prompt says to open at once, never to hunt the screen", "NEVER look_at_screen or point_at to open something" in p)
check("…and how to reply on Instagram", "ig_chat" in p and "ig_send" in p)
decls = {d.name: d for t in tools.TOOLS for d in t.function_declarations}
check("open_app says websites open in Chrome", "never look at the screen" in decls["open_app"].description)
check("the browser tool knows Instagram", "ig_chat" in decls["browser"].description)
act = decls["browser"].parameters.properties["action"]
check("…and offers ig_chat / ig_send", {"ig_chat", "ig_send"} <= set(act.enum or []))
pick = toolpick.Picker(list(decls.values()))
for text in ["open instagram", "open Instagram inbox", "reply to Arjun on instagram"]:
    n = pick.names_for(text)
    check(f"{text!r}: open_app and browser are offered", "open_app" in n and "browser" in n)
check("the local brain's fast path knows the web apps", {"instagram", "youtube", "gmail"} <= fastpath.WEB_APPS)
js = (Path(__file__).resolve().parent.parent / "chrome_extension/background.js").read_text()
check("the extension opens the Instagram inbox by name", re.search(r'"instagram inbox": "https://www.instagram.com/direct/inbox/"', js))
print("ALL PASSED" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)

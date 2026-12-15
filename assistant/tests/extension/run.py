"""End-to-end test of the Rose Hands extension, fully isolated from your real Chrome and your running Rose
(see harness.py). Run:  .venv/bin/python tests/extension/run.py"""
import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from harness import Harness  # noqa: E402

# (label, command, args, text that must appear in the answer — or "ERR:" + text for an expected error)
SCENARIO = [
    ("open WhatsApp by app name", "open", {"url": "WhatsApp"}, "WhatsApp"),
    ("reuse: whatsapp.com", "open", {"url": "whatsapp.com"}, "already open"),
    ("reuse: full URL", "open", {"url": "https://web.whatsapp.com"}, "already open"),
    ("bad address refused", "open", {"url": "nonsense:"}, "ERR:isn't a web address"),
    ("context names the app", "context", {}, "<WhatsApp>"),
    ("open a chat by name", "wa_chat", {"name": "Sam Dce"}, 'chat "Sam Dce Cse-1"'),
    ("message box, not search box", "type", {"field": "message", "text": "draft"}, 'textbox "Type a message"'),
    ("search box when asked", "type", {"field": "search", "text": "Mom"}, 'textbox "Search or start a new chat"'),
    ("switch chat", "wa_chat", {"name": "Mom"}, 'chat "Mom"'),
    ("send in the open chat", "wa_send", {"text": "on my way"}, "sent to Mom"),
    ("read the open chat: his line is marked as his", "wa_recent", {"n": 5}, '{"me":true,"text":"on my way"}'),
    ("…and theirs is not", "wa_recent", {"n": 5}, '{"me":false,"text":"Team: please join'),
    ("meeting link found in the open chat", "chat_links", {}, "meet.google.com/xyz-abcd-efg"),
    ("a group call is running in this chat", "wa_chat", {"name": "Rahul"}, 'chat "Rahul Sharma"'),
    ("it is detected as joinable", "call_state", {}, "phase: joinable"),
    ("join the running call", "wa_join_call", {}, "joining"),
    ("wait for it to connect", "wait", {"ms": 1700}, "waited"),
    ("now in the call", "call_state", {}, "phase: in_call"),
    ("isolate for take-over", "call_isolate", {}, "call tab"),
    ("release the other tabs", "call_release", {}, "unmuted"),
    ("hang up the joined call", "call_end", {}, "done"),
    ("back to Mom's chat", "wa_chat", {"name": "Mom"}, 'chat "Mom"'),
    ("no call yet", "call_state", {}, "phase: none"),
    ("place a WhatsApp call", "call_start", {}, "call started"),
    ("it is ringing", "call_state", {}, "phase: ringing"),
    ("let it connect", "wait", {"ms": 3200}, "waited"),
    ("call connected", "call_state", {}, "phase: in_call"),
    ("mute the mic", "call_mic", {"on": False}, "mic off"),
    ("mic state is read back", "call_state", {}, "mic: off"),
    ("unmute", "call_mic", {"on": True}, "mic on"),
    ("hang up", "call_end", {}, "done"),
    ("call over", "call_state", {}, "phase: none"),
    ("join a Google Meet by code", "meet_join", {"url": "abc-defg-hij"}, "joining"),
    ("Meet: counted as in a call", "call_state", {}, "phase: in_call"),
    ("Meet: same meeting again reuses it (no second copy)", "meet_join", {"url": "https://meet.google.com/abc-defg-hij"}, "already in that meeting"),
    ("a WhatsApp call is placed while that Meet is still open", "call_start", {}, "call started"),
    ("scoped to WhatsApp it is ringing (not the Meet's in_call)", "call_state", {"platform": "whatsapp"}, "phase: ringing"),
    ("unscoped it would wrongly pick the Meet (the old bug)", "call_state", {}, "phase: in_call"),
    ("scoped to this meeting's code", "call_state", {"platform": "meet", "code": "abc-defg-hij"}, "platform: meet"),
    ("a different meeting code is not this call", "call_state", {"platform": "meet", "code": "zzz-zzzz-zzz"}, "phase: none"),
    ("hanging up WhatsApp leaves the Meet alone", "call_end", {"platform": "whatsapp"}, "done"),
    ("the Meet is still in progress", "call_state", {"platform": "meet"}, "phase: in_call"),
    ("Meet: mute", "call_mic", {"on": False}, "mic off"),
    ("Meet: leave", "call_end", {}, "done"),
    ("Meet: after leaving", "call_state", {}, "phase: ended"),
    ("bad Meet link refused", "meet_join", {"url": "https://example.com/x"}, "ERR:isn't a Google Meet"),
    ("form page in a new tab", "open", {"url": "https://testsite.local/", "new": True}, "Test page"),
    ("ambiguous typing refused", "type", {"text": "oops"}, "ERR:Say which one"),
    ("password never typed", "type", {"field": "password", "text": "x"}, "ERR:never type those"),
    ("password value hidden", "read", {}, "secret field"),
    ("batch in one call", "batch", {"steps": [json.dumps({"do": "type", "field": "your name", "text": "Sam"}),
                                              json.dumps({"do": "click", "text": "Do thing"})]}, "2. click: clicked"),
    ("type + Enter submits", "type", {"field": "search", "text": "rose", "submit": True}, "result.html?q=rose"),
    ("back after a scripted navigation", "back", {}, "went back"),
    ("forward", "forward", {}, "went forward"),
    ("complex page", "open", {"url": "https://complex.local/", "new": True}, "Complex"),
    ("sees the selection", "selected", {}, "Select this sentence"),
    ("scroll without an amount (used to crash)", "scroll", {"direction": "down"}, "scrolled down"),
    ("inside shadow DOM", "click", {"text": "Shadow Btn"}, 'button "Shadow Btn"'),
    ("inside an iframe", "click", {"text": "Frame Button"}, "Frame clicked"),
    ("nth match", "click", {"text": "Reply", "nth": 2}, "Replied B"),
    ("dropdown", "type", {"field": "country", "text": "Brazil"}, '"Brazil"'),
    ("checkbox on", "check", {"text": "Subscribe to news", "on": True}, "now checked"),
    ("checkbox off", "check", {"text": "Accept ads", "on": False}, "now unchecked"),
    ("whole form", "fill", {"fields": ["Country=Germany", "Notes editor=hello"]}, "Country: set; Notes editor: set"),
    ("CSS hover menu", "hover", {"text": "Menu"}, "hovering"),
    ("item revealed by hover", "click", {"text": "Settings"}, 'menuitem "Settings"'),
    ("page that needs a real click", "click", {"text": "Trusted Only"}, "real mouse click"),
    ("drag and drop", "drag", {"text": "Drag me", "to": "Drop here"}, "onto"),
    ("waits for a late button", "click", {"text": "Late Button"}, "Late Button"),
    ("video pause", "media", {"action": "pause"}, "paused"),
    ("Enter in a text area is a newline", "key", {"key": "Enter"}, "pressed Enter"),
    ("link opening a new tab", "click", {"text": "Open in new tab"}, "opened a new tab"),
    ("pin", "pin", {}, "pinned"),
    ("zoom", "zoom", {"value": "in"}, "zoom is 110%"),
    ("history", "history", {"text": "complex"}, "complex.local"),
    ("close every matching tab", "close", {"tab": "result", "all": True}, "closed"),
    ("reopen it", "reopen", {}, "reopened"),
    ("tidy: close the reopened result tab (the order of tabs must not depend on history)", "close", {"tab": "result", "all": True}, "closed"),
    ("tidy: the form page is open again", "open", {"url": "https://testsite.local/", "new": True}, "testsite.local"),
    # arranging tabs and windows
    ("a tab to the first place", "move", {"tab": "Complex", "to": "first"}, "to place 1 of"),
    ("a tab next to another", "move", {"tab": "Complex", "to": "testsite"}, "next to"),
    ("a tab into its own window", "move", {"tab": "Complex", "to": "new_window"}, "into a new window"),
    ("all windows back into one", "merge_windows", {}, "into this window"),
    ("tabs sorted by site", "sort", {}, "by site"),
    ("group then ungroup", "group", {"tab": "Complex", "name": "Work"}, 'as "Work"'),
    ("ungroup every group", "ungroup", {"all": True}, "out of their group"),
    ("window state checked", "window_state", {"value": "sideways"}, "ERR:fullscreen, maximize"),
    ("which tab makes sound", "audible", {}, "playing sound"),
    ("free memory", "discard", {}, "background tab(s) to free memory"),
    ("the tab on screen stays loaded", "discard", {"tab": "current"}, "ERR:can't be unloaded"),
    # files
    ("download the page itself", "download", {"tab": "testsite"}, "saved to Downloads"),
    ("download a link by its words", "download", {"tab": "Complex", "text": "Open in new tab"}, "saved to Downloads"),
    ("no such link", "download", {"tab": "Complex", "text": "zzz no such link"}, "ERR:no link or picture"),
    ("page saved as PDF", "pdf", {"tab": "Complex"}, ".pdf"),
    ("translate into Hindi", "translate", {"tab": "Complex", "value": "hindi"}, "translate.google.com/translate?sl=auto&tl=hi"),
    # WhatsApp after a redesign (no ids, only labels and positions)
    ("WhatsApp, new markup", "open", {"url": "https://web.whatsapp.com/wa2.html", "new": True}, "WhatsApp"),
    ("new markup: open a chat by name", "wa_chat", {"name": "Dana"}, 'chat "Dana"'),
    ("new markup: emoji and brackets in the asked name", "wa_chat", {"name": "Mom ✊"}, 'chat "Mom"'),
    ("new markup: a long name by its first words", "wa_chat", {"name": "FinX Institute Limited"}, 'chat "FinX Institute Limited'),
    ("new markup: a person who isn't there is not another chat", "wa_chat", {"name": "Zorro Nobody"}, "ERR:no WhatsApp chat matching"),
    ("new markup: send", "wa_send", {"text": "on my way"}, "sent to"),
    ("new markup: read back, his line marked his", "wa_recent", {"n": 5}, '{"me":true,"text":"on my way"}'),
    # Instagram Web
    ("Instagram: open the inbox by name", "open", {"url": "instagram inbox", "new": True}, "Instagram"),
    ("Instagram: who is in the inbox, nothing opened", "ig_inbox", {}, '"name":"sam.codes"'),
    ("Instagram: the newest chat when no name is given", "ig_chat", {}, 'chat "sam.codes"'),
    ("Instagram: a chat by name", "ig_chat", {"name": "alex"}, 'chat "Alex Morgan"'),
    ("Instagram: read it, which side is whose", "ig_recent", {"n": 10}, '{"me":true,"text":"on it"}'),
    ("Instagram: …and theirs is not his", "ig_recent", {"n": 10}, '{"me":false,"text":"hello from Alex Morgan"}'),
    ("Instagram: send", "ig_send", {"text": "yo, sab badhiya?"}, "sent to Alex Morgan"),
    ("Instagram: the sent line is now his", "ig_recent", {"n": 2}, '{"me":true,"text":"yo, sab badhiya?"}'),
    ("Instagram: nobody by that name", "ig_chat", {"name": "nobody here"}, "ERR:no Instagram chat matching"),
    # Instagram as it is today: chats are buttons with a time ("· 11m"), notes are buttons without one
    ("Instagram, buttons for chats", "open", {"url": "https://www.instagram.com/direct/inbox/?v=buttons", "new": True}, "Instagram"),
    ("buttons: the inbox lists chats, not notes", "ig_inbox", {}, '"last":"2 new messages · 11m","name":"sam.codes"'),
    ("buttons: and no note among them", "ig_inbox", {}, "ERR-NOT:Madison"),
    ("buttons: a chat by name", "ig_chat", {"name": "Riya"}, 'chat "Riya"'),
    ("buttons: send", "ig_send", {"text": "hi"}, "sent to Riya"),
    ("buttons: a chat whose last message is dated, not 'ago'", "ig_inbox", {}, '"name":"Old Friend"'),
    ("an inbox with no chat open: nothing is sent, and no stray box is typed into", "open", {"url": "https://www.instagram.com/direct/inbox/?v=buttons", "new": True}, "Instagram"),
    ("…refused", "ig_send", {"text": "should not go"}, "ERR:no Instagram chat is open"),
    ("open a dated chat", "ig_chat", {"name": "Old Friend"}, 'chat "Old Friend"'),
    ("the chat's name is read from its header", "ig_recent", {"n": 3}, '"chat":"Old Friend"'),
    ("asking for it again: already in it", "ig_chat", {"name": "old friend"}, 'chat "Old Friend"'),
    ("sending to another name than the open chat is refused", "ig_send", {"text": "wrong chat", "name": "Riya"}, "ERR:not \"Riya\": nothing sent"),
    ("sending to the right name works", "ig_send", {"text": "right chat", "name": "Old Friend"}, "sent to Old Friend"),
    # finding things by their closest words
    ("fuzzy page", "open", {"url": "https://testsite.local/fuzzy.html", "new": True}, "Fuzzy page"),
    ("a typo still finds the button", "click", {"text": "send mesage"}, 'closest match to "send mesage"'),
    ("accents and symbols do not matter", "click", {"text": "cafe menu"}, "Café"),
    ("words in another order", "click", {"text": "service terms"}, "Terms of Service"),
    ("nothing like it: an honest miss", "click", {"text": "zzzz qqqq"}, "ERR:nothing found"),
    ("a message box with no name is the composer", "type", {"field": "message", "text": "hello Sam"}, "Say something to Sam"),
    ("a search box with no name is the search input", "type", {"field": "search", "text": "tea"}, "input:search"),
    ("the box he named by its words, out of order", "type", {"field": "filter list", "text": "x"}, "Filter the list"),
]



async def main() -> int:
    failed = 0
    async with Harness() as bridge:
        t_all = time.time()
        for label, cmd, args, want in SCENARIO:
            t0 = time.time()
            out = await bridge.call(cmd, timeout=40, **args)
            ms = (time.time() - t0) * 1000
            if want.startswith("ERR-NOT:"):
                ok = not out.startswith("error") and want[8:] not in out
            else:
                ok = out.startswith("error") and want[4:] in out if want.startswith("ERR:") else (not out.startswith("error") and want in out)
            failed += not ok
            print(f"{'PASS' if ok else 'FAIL'} {ms:6.0f} ms  {label}" + ("" if ok else f"\n      expected {want!r}\n      got {out[:200]!r}"))
        # an element number must still work after the page re-rendered that element (SPAs do this all the time)
        await bridge.call("open", url="https://complex.local/", new=True)
        snap = await bridge.call("read")
        import re
        m = re.search(r'\[(\d+)\] button "Target"', snap)
        await bridge.call("click", text="Rebuild list")
        out = await bridge.call("click", ref=m.group(1)) if m else "error: no ref in read"
        ok = not out.startswith("error") and "Target" in out
        failed += not ok
        print(f"{'PASS' if ok else 'FAIL'}          click by number after the page re-rendered it" + ("" if ok else f"  got {out[:150]!r}"))
        import hashlib
        want = hashlib.sha256()
        for f in ("manifest.json", "background.js", "lib.js", "popup.js", "popup.html", "wake.js"):
            want.update(f.encode() + b"\0" + bridge.ext_dir.joinpath(f).read_bytes())
        ok = bridge.ext_build == want.hexdigest()[:16] and bool(bridge.ext_build)
        failed += not ok
        print(f"{'PASS' if ok else 'FAIL'}          the extension's fingerprint of itself matches Python's" + ("" if ok else f"  got {bridge.ext_build!r} want {want.hexdigest()[:16]!r}"))
        total = len(SCENARIO) + 2
        print(f"\n{total - failed}/{total} passed in {time.time() - t_all:.1f}s")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))

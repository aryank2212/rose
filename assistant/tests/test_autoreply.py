"""Replying to messages for him: only when it's on, only WhatsApp, never groups, never twice, never the wrong chat,
and he is told what was sent. Nothing real is sent: the model and Chrome are stand-ins."""
import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import os  # noqa: E402
import tempfile  # noqa: E402
_T = tempfile.mkdtemp()
os.environ["ROSE_MYSTYLE"] = _T + "/mystyle.json"
os.environ["ROSE_INTERACTION"] = _T + "/interaction.json"
import autoreply as AR  # noqa: E402
import browser_bridge  # noqa: E402
import notifications as N  # noqa: E402

fails = 0


def check(name, ok):
    global fails
    print(("PASS " if ok else "FAIL ") + name)
    fails += not ok


def note(sender, body, platform="WhatsApp"):
    return N.Note(app="Google Chrome", title=sender, body=body, platform=platform)


calls, told = [], []
recent = {"json": "error: no such action"}             # an older extension
opened = {"name": None}
ig = {"chat": "sam.codes", "recent": json.dumps({"chat": "sam.codes", "messages": [{"me": False, "text": "bro look at this"}]})}


async def fake_bridge(act, timeout=25, **kw):
    calls.append((act, kw))
    if act == "wa_chat":
        name = opened["name"] or kw["name"]
        return f'opened WhatsApp chat "{name}"'
    if act == "wa_recent":
        return recent["json"]
    if act == "wa_send":
        return f'sent: "{kw["text"]}"'
    if act == "ig_chat":
        return f'opened Instagram chat "{ig["chat"]}"'
    if act == "ig_recent":
        return ig["recent"]
    if act == "ig_send":
        return f'sent: "{kw["text"]}"'
    return "ok"


browser_bridge.bridge.call = fake_bridge


async def main():
    prefs = {"announce": True, "forward": True, "autoreply": True}

    async def notify(text):
        told.append(text)
    a = SimpleNamespace(
        loop=asyncio.get_running_loop(), client=object(), dashboard=SimpleNamespace(prefs=prefs),
        dictation=SimpleNamespace(on=False), focus=SimpleNamespace(active=False),
        calls=SimpleNamespace(audible=lambda: False), wake=SimpleNamespace(wake=lambda why: None), notify=notify)
    ar = AR.AutoReply(a)
    a.autoreply = ar
    drafts = {"text": "Hi, this is ROSE, Sam's assistant. He'll get back to you soon."}

    async def draft(n, chat=""):
        return drafts["text"]
    ar.draft = draft
    w = N.Notifications(a)
    N.BATCH_S = 0.05
    AR.SETTLE_S = 0.05                                      # messages are looked at together after this
    AR.STARTUP_GRACE_S = 0                                  # (the start-up backlog has its own test: test_reply_modes.py)
    ar.started -= 1

    # ---- what gets an automatic reply ---------------------------------------------------------------
    check("a WhatsApp message from a person does", ar.wanted(note("Priya", "are you free tonight?")))
    check("not Instagram (he decides there)", not ar.wanted(note("alex", "hey", "Instagram")))
    check("not a group (\"Sender: message\")", not ar.wanted(note("College gang", "Rohan: who's coming?")))
    prefs["autoreply"] = False
    check("nothing while the setting is off", not ar.wanted(note("Priya", "are you free tonight?")))
    prefs["autoreply"] = True

    # ---- a reply is sent once, to the right chat, and he is told ------------------------------------
    w.seen_note(note("Priya", "are you free tonight?"))
    await asyncio.sleep(0.3)
    sends = [c for c in calls if c[0] == "wa_send"]
    check("the reply goes to WhatsApp", len(sends) == 1 and "ROSE" in sends[0][1]["text"])
    check("after opening the sender's own chat", calls[0] == ("wa_chat", {"name": "Priya"}))
    check("not read out: the notch shows it instead", not told)

    w.seen_note(note("Priya", "ok and tomorrow?"))
    await asyncio.sleep(0.3)
    check("the same person again soon: no second automatic reply", len([c for c in calls if c[0] == "wa_send"]) == 1)
    check("he gets a heads-up about that one instead", "ok and tomorrow?" in told[-1] and "heads-up" in told[-1])

    # ---- skipped and failed replies fall back to asking him -----------------------------------------
    drafts["text"] = None                                   # the model said SKIP (a code, money, a company...)
    w.seen_note(note("HDFC Bank", "Your OTP is 482913"))
    await asyncio.sleep(0.3)
    check("a skipped message is not answered", len([c for c in calls if c[0] == "wa_send"]) == 1)
    check("he gets the usual heads-up", "482913" in told[-1] and "heads-up" in told[-1])

    drafts["text"] = "Hi, this is ROSE."
    opened["name"] = "Mum (2)"                              # WhatsApp opened a different chat
    w.seen_note(note("Mum", "call me"))
    await asyncio.sleep(0.3)
    check("never sent when another chat opened", len([c for c in calls if c[0] == "wa_send"]) == 1)
    opened["name"] = None

    # ---- the hourly cap -----------------------------------------------------------------------------
    ar.sent.extend([AR.time.monotonic()] * AR.MAX_PER_HOUR)
    check("no more than MAX_PER_HOUR in an hour", not ar.wanted(note("Dev", "yo")))

    # ---- the model's answer is cleaned and checked --------------------------------------------------
    ar2 = AR.AutoReply(a)
    import llm

    async def fake_hedged(client, models, contents, cfg, **kw):
        fake_hedged.contents = contents
        fake_hedged.cfg = cfg
        return "m", fake_hedged.answer
    llm.hedged = fake_hedged
    fake_hedged.answer = "SKIP"
    check("SKIP means no reply", await ar2.draft(note("Bank", "pay now")) is None)
    fake_hedged.answer = '"Hi, this is ROSE, Sam\'s assistant."'
    check("quotes around the reply are removed", await ar2.draft(note("Ann", "hi")) == "Hi, this is ROSE, Sam's assistant.")
    check("the message reaches the model between markers", "<<<\nhi\n>>>" in fake_hedged.contents)
    fake_hedged.answer = "x" * 500
    check("an overlong answer is not sent", await ar2.draft(note("Ann", "hi")) is None)


    # ---- written as him ----------------------------------------------------------------------------
    import interaction
    import mystyle
    check("by default replies say they're ROSE", AR.reply_as() == "rose")
    interaction.set_value("reply_as", "me")
    check("he can have them written as him", AR.reply_as() == "me")
    check("written as him, a reply waits a minute by default", AR.hold_s() == 60)
    interaction.set_value("reply_hold", "off")
    mystyle.add("Anish", ["haan bhai", "kal milte hai", "bc kya scene hai", "ok", "Phantom blade 0 pda hai?"])
    fake_hedged.answer = "haan bhai, thoda busy hu"
    got = await ar2.draft(note("Anish", "kya kar rha"), "")
    sysi = fake_hedged_cfg(ar2)
    check("as him: the reply is the model's text", got == "haan bhai, thoda busy hu")
    check("as him: his own lines to that person are the examples", "HIS OWN MESSAGES TO Anish" in sysi and "kal milte hai" in sysi)
    check("as him: it never says it's an assistant", "Do not say you are an assistant" in sysi and "this is ROSE" not in sysi)
    check("as him: flirting, plans and distress are still SKIP", all(w in sysi for w in ("romantic", "distress", "meeting")))

    recent["json"] = json.dumps({"chat": "Rahul", "messages": [{"me": False, "text": "bhai notes bhej"},
                                                              {"me": True, "text": "abhi bhejta hu ruk"},
                                                              {"me": True, "text": "check https://x.y"},
                                                              {"me": False, "text": "bhej na"}]})
    ar3 = AR.AutoReply(a)
    seen = {}

    async def draft3(n, chat=""):
        seen["chat"] = chat
        return "ruk 2 min"
    ar3.draft = draft3
    before = len([c for c in calls if c[0] == "wa_send"])
    out = await ar3.handle(note("Rahul", "bhej na"))
    check("as him: sent after reading the chat", out == "ruk 2 min" and len([c for c in calls if c[0] == "wa_send"]) == before + 1)
    check("the chat so far reaches the model", "Rahul: bhai notes bhej" in seen["chat"])
    lines, own = mystyle.examples("Rahul")
    check("his lines in that chat are learned (it keeps updating)", "abhi bhejta hu ruk" in lines)
    check("…but not a line with a link", not any("https" in x for x in lines))
    recent["json"] = json.dumps({"chat": "Rahul", "messages": [{"me": False, "text": "bhej na"},
                                                              {"me": True, "text": "haan 5 min"}]})
    before = len([c for c in calls if c[0] == "wa_send"])
    check("WhatsApp: his own message is last, he has answered: nothing sent",
          await ar3.handle(note("Rahul", "bhej na")) == "" and len([c for c in calls if c[0] == "wa_send"]) == before)
    recent["json"] = json.dumps({"chat": "Someone Else", "messages": [{"me": True, "text": "galat chat"}]})
    await ar3.handle(note("Neha", "hi"))
    check("a chat whose title isn't the sender's teaches nothing", "galat chat" not in mystyle.examples("Someone Else")[0])

    # ---- the hold: he can stop a reply written as him, or send it now ---------------------------------------------
    recent["json"] = "error: old extension"
    interaction.set_value("reply_hold", "1")
    ar4 = AR.AutoReply(a)

    async def draft4(n, chat=""):
        return "haan aata hu"
    ar4.draft = draft4
    sends = lambda: len([c for c in calls if c[0] == "wa_send"])  # noqa: E731
    before = sends()
    task = asyncio.create_task(ar4.handle(note("Kabir", "aa rha?")))
    await asyncio.sleep(0.2)
    check("held: nothing sent yet", sends() == before and "Kabir" in ar4.waiting())
    check("held: he hears what's waiting", "haan aata hu" in ar4.waiting())
    check("cancel stops it", "Cancelled" in await ar4.decide("cancel", "kabir"))
    check("…and nothing goes", await task is None and sends() == before)
    task = asyncio.create_task(ar4.handle(note("Meera", "free?")))
    await asyncio.sleep(0.2)
    check("send now sends it at once", "Sending" in await ar4.decide("send") and await task == "haan aata hu"
          and sends() == before + 1)
    task = asyncio.create_task(ar4.handle(note("Tara", "hi")))
    await asyncio.sleep(0.4)
    await task
    check("untouched, it goes when the time is up", sends() == before + 2 and not ar4.pending)
    task = asyncio.create_task(ar4.handle(note("Zoya", "kab?")))
    await asyncio.sleep(0.2)
    await ar4.decide("edit", "Zoya", "kal pakka")
    await task
    check("edited, it waits for his yes instead", sends() == before + 2 and "kal pakka" in ar4.waiting())
    check("…and goes on yes", (await ar4.decide("send", "Zoya")).startswith("Sent") and sends() == before + 3)
    check("ROSE's own reply is never learned as his", "kal pakka" not in mystyle.examples("Zoya", 30)[0]
          and not mystyle.keep("") and "kal pakka" in mystyle._load()["ours"])
    interaction.set_value("reply_hold", "off")

    # ---- a client or teacher: a polished draft for him, never sent by itself ---------------------------------------
    ar5 = AR.AutoReply(a)

    async def draft5(n, chat=""):
        return "FORMAL:Thank you, ma'am. I'll submit the assignment by Friday."
    ar5.draft = draft5
    before = sends()
    check("formal: not sent", await ar5.handle(note("Prof. Rao", "Please submit the assignment.")) is None and sends() == before)
    check("…kept for his yes", "submit the assignment by Friday" in ar5.waiting() and "draft" in ar5.waiting())
    fake_hedged.answer = "FORMAL: Dear sir, noted."
    check("the model's FORMAL answer is kept as such", (await ar2.draft(note("Client", "Quote please"))) == "FORMAL:Dear sir, noted.")

    # ---- a message he asked for, in his voice ---------------------------------------------------------------------
    fake_hedged.answer = "bhai aaj raat push kr dunga"
    out = await ar5.draft_for("Anish", "I'll push it tonight")
    check("a draft is written and read to him", "aaj raat push kr dunga" in out and "yes" in out)
    check("…in his voice for that person", "kal milte hai" in fake_hedged.cfg.system_instruction)
    before = sends()
    check("…and sent only when he says so", sends() == before and (await ar5.decide("send", "Anish")).startswith("Sent")
          and sends() == before + 1)
    interaction.set_value("reply_as", "rose")

    # ---- Instagram through Instagram Web (the notification only says "Instagram") ---------------------------------
    ar6 = AR.AutoReply(a)
    ar6.draft = draft
    n_ig = note("Instagram", "sam.codes sent you a reel", "Instagram")
    browser_bridge.bridge.ws = None
    check("Instagram without the extension: not answered", not ar6.wanted(n_ig))
    browser_bridge.bridge.ws = object()
    check("Instagram with Chrome connected: answered like WhatsApp", ar6.wanted(n_ig))
    n_before = len([c for c in calls if c[0] == "ig_send"])
    out = await ar6.handle(n_ig)
    check("sent through Instagram Web", out and len([c for c in calls if c[0] == "ig_send"]) == n_before + 1)
    check("the notification's name hint picked the thread", ("ig_chat", {"name": "sam.codes"}) in calls)
    check("the person is known afterwards, and the rate limit is theirs", n_ig.sender == "sam.codes" and "Instagram" not in ar6.last and "sam.codes" in ar6.last)
    ig["recent"] = json.dumps({"chat": "sam.codes", "messages": [{"me": False, "text": "hi"}, {"me": True, "text": "yo"}]})
    ar7 = AR.AutoReply(a)
    ar7.draft = draft
    b2 = len([c for c in calls if c[0] == "ig_send"])
    check("his own message is last: nothing sent", await ar7.handle(note("sam.codes", "hi", "Instagram")) == "" and len([c for c in calls if c[0] == "ig_send"]) == b2)
    ig["chat"] = "someone else"
    ig["recent"] = json.dumps({"chat": "someone else", "messages": [{"me": False, "text": "hi"}]})
    check("the wrong thread opened: nothing sent", await AR.AutoReply(a).handle(note("sam.codes", "hi", "Instagram")) is None)
    browser_bridge.bridge.ws = None


def fake_hedged_cfg(_ar):
    import llm
    return llm.hedged.cfg.system_instruction


asyncio.run(main())
print("ALL PASSED" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)

"""Asking before replying (autoreply.py, reply_mode): after ROSE or Chrome starts, Chrome shows every unread WhatsApp
notification again at once. ROSE must not open a tab and answer each one: it asks him who to reply to, reads each
chat first, and never answers someone he has already answered. Nothing real is sent: the model, Chrome and Telegram
are stand-ins."""
import asyncio
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
_T = tempfile.mkdtemp()
os.environ["ROSE_MYSTYLE"] = _T + "/mystyle.json"
os.environ["ROSE_INTERACTION"] = _T + "/interaction.json"
import autoreply as AR  # noqa: E402
import browser_bridge  # noqa: E402
import interaction  # noqa: E402
import notifications as N  # noqa: E402
import phone  # noqa: E402

fails = 0


def check(name, ok):
    global fails
    print(("PASS " if ok else "FAIL ") + name)
    fails += not ok


def note(sender, body, platform="WhatsApp"):
    return N.Note(app="Google Chrome", title=sender, body=body, platform=platform)


calls, told, texted = [], [], []
chats = {}                                   # name -> messages in that chat ([{me, text}])
state = {"open": ""}


async def fake_bridge(act, timeout=25, **kw):
    calls.append((act, kw))
    if act == "wa_chat":
        state["open"] = kw["name"]
        return f'opened WhatsApp chat "{kw["name"]}"'
    if act == "wa_recent":
        return json.dumps({"chat": state["open"], "messages": chats.get(state["open"], [{"me": False, "text": "hi"}])})
    if act == "wa_send":
        return f'sent: "{kw["text"]}"'
    return "ok"


browser_bridge.bridge.call = fake_bridge
phone.send = lambda text, token="": texted.append(text)


def sends():
    return [(state_name, kw["text"]) for (act, kw), state_name in zip(calls, _opened_trail()) if act == "wa_send"]


def _opened_trail():
    cur, out = "", []
    for act, kw in calls:
        if act == "wa_chat":
            cur = kw["name"]
        out.append(cur)
    return out


def tabs():
    return [kw["name"] for act, kw in calls if act == "wa_chat"]


async def main():
    prefs = {"announce": True, "forward": True, "autoreply": True}

    async def notify(text):
        told.append(text)
    away = SimpleNamespace(away=False, last_seen=time.monotonic(), forwarded=[])
    a = SimpleNamespace(
        loop=asyncio.get_running_loop(), client=object(), dashboard=SimpleNamespace(prefs=prefs), mode="off",
        dictation=SimpleNamespace(on=False), focus=SimpleNamespace(active=False), away=away,
        calls=SimpleNamespace(audible=lambda: False), wake=SimpleNamespace(wake=lambda why: None), notify=notify)
    import config
    config.ROSE_TELEGRAM_BOT_TOKEN, config.TELEGRAM_CHAT_ID = "test-token", "1"
    N.BATCH_S = 0.05
    AR.SETTLE_S = 0.05
    AR.ASK_AGAIN_S = 0

    async def draft(n, chat=""):
        return f"hi {n.sender}, this is ROSE"

    def fresh(started_ago=0.0):
        ar = AR.AutoReply(a)
        ar.draft = draft
        ar.started -= started_ago
        a.autoreply = ar
        w = N.Notifications(a)
        a.messages = w
        return ar, w

    async def settle():
        await asyncio.sleep(0.25)

    # ---- the bug: ROSE (or the laptop) restarts and Chrome shows a pile of old notifications -----------------------
    check("smart is the default reply mode", AR.reply_mode() == "smart")
    ar, w = fresh()                                    # ROSE has just started
    chats["Priya"] = [{"me": False, "text": "free tonight?"}]
    chats["Rahul"] = [{"me": False, "text": "notes bhej"}, {"me": True, "text": "bhej diye"}]     # he already answered
    for n in (note("Priya", "free tonight?"), note("Rahul", "notes bhej"), note("Rahul", "bhai?"), note("Mum", "call me")):
        w.seen_note(n)
    await settle()
    check("after a start-up nothing is opened or sent by itself", not tabs() and not sends())
    check("he is asked once, who to reply to", len(told) == 1 and "ASK who he wants you to reply to" in told[0])
    check("…naming everyone who wrote", all(x in told[0] for x in ("Priya", "Rahul", "Mum")))
    check("…and saying why", "ROSE just started" in told[0])
    check("two messages from one person are one entry", ar.asks["Rahul"].count == 2 and len(ar.asks) == 3)
    check("what's waiting lists the question", "Asked him who to reply to" in ar.waiting() and "2) Rahul" in ar.waiting())

    # ---- he answers: only the people he picks, and only if he hasn't answered them already -------------------------
    out = await ar.decide("reply", "1 and 2")
    await settle()
    check("he picks by number", out.startswith("Replying to Priya, Rahul"))
    check("…only those chats are opened, one at a time", list(dict.fromkeys(tabs())) == ["Priya", "Rahul"])
    check("…Priya gets a reply", ("Priya", "hi Priya, this is ROSE") in sends())
    check("…Rahul doesn't: his own message is the last one in that chat", not any(s[0] == "Rahul" for s in sends()))
    check("Mum is still waiting", list(ar.asks) == ["Mum"])
    check("skip drops her without sending", "won't reply to Mum" in ar.skip("mum") and not ar.asks and not
          any(s[0] == "Mum" for s in sends()))
    check("nobody waiting: reply says so", (await ar.decide("reply", "all")).startswith("error"))

    # ---- his own words, to people he names ---------------------------------------------------------------------
    calls.clear()
    told.clear()
    ar, w = fresh()
    chats["Sam Kumar"] = [{"me": False, "text": "kab milega"}]
    w.seen_note(note("Sam Kumar", "kab milega"))
    w.seen_note(note("Neha", "hey"))
    await settle()
    check("a name he doesn't have is refused, nothing sent", (await ar.decide("reply", "Arjun")).startswith("error")
          and not sends())
    check("an empty pick asks who", (await ar.decide("reply", "")).startswith("error"))
    await ar.decide("reply", "sam", "6 baje call karta hu")
    await settle()
    check("…he can name someone and say what to send: his exact words go", sends() == [("Sam Kumar", "6 baje call karta hu")])
    check("…and Neha is still asked about", list(ar.asks) == ["Neha"])
    check("all replies to everyone left", (await ar.decide("reply", "all")).startswith("Replying to Neha"))
    await settle()
    check("…Neha too, now", ("Neha", "hi Neha, this is ROSE") in sends())

    # ---- smart mode, once things are settled: a fresh message is answered by itself, as before ---------------------
    calls.clear()
    told.clear()
    ar, w = fresh(started_ago=AR.STARTUP_GRACE_S + 5)
    w.seen_note(note("Kabir", "aa rha?"))
    await settle()
    check("smart: one fresh message is answered by itself", sends() == [("Kabir", "hi Kabir, this is ROSE")] and not told)

    calls.clear()
    for who in ("Ali", "Bea", "Cal"):
        w.seen_note(note(who, "yo"))
    await settle()
    check("smart: three people at once is a backlog: asked, not answered", not sends() and "several came in at once" in told[-1])

    calls.clear()
    told.clear()
    ar, w = fresh(started_ago=AR.STARTUP_GRACE_S + 5)
    browser_bridge.bridge.connected_at = time.monotonic()
    w.seen_note(note("Dev", "yo"))
    await settle()
    check("smart: Chrome just opened: asked first", not sends() and "Chrome just opened" in told[-1])
    browser_bridge.bridge.connected_at = -1e9

    # ---- away for longer than reply_ask_after: the question goes to his phone ----------------------------------------
    calls.clear()
    told.clear()
    ar, w = fresh(started_ago=AR.STARTUP_GRACE_S + 5)
    away.away, away.last_seen = True, time.monotonic() - 3600
    w.seen_note(note("Tara", "call?"))
    await settle()
    check("away an hour: nothing sent, asked on Telegram instead", not sends() and texted and "Tara" in texted[-1]
          and "Hermes" in texted[-1])
    check("…not read out to an empty room", not any("ASK who" in t for t in told))
    n_texted = len(texted)
    await ar.put_question()
    check("…and texted once, not every half minute", len(texted) == n_texted)
    check("he answers on Telegram (through Hermes, the same tool)", (await ar.decide("reply", "tara")).startswith("Replying"))
    await settle()
    check("…the reply goes out and the result is texted back", ("Tara", "hi Tara, this is ROSE") in sends()
          and "sent" in texted[-1])
    away.away, away.last_seen = False, time.monotonic()

    calls.clear()
    told.clear()
    ar, w = fresh(started_ago=AR.STARTUP_GRACE_S + 5)
    away.away, away.last_seen = True, time.monotonic() - 3600
    w.seen_note(note("Om", "hello"))
    await settle()
    away.away, away.last_seen = False, time.monotonic()
    await ar.put_question()
    check("back at the PC: the open question is asked out loud", told and "Om" in told[-1] and "ASK who" in told[-1])

    # ---- ask mode: always asks; auto mode: never asks, but still checks the chat -------------------------------------
    calls.clear()
    told.clear()
    check("he can say 'ask me first'", "always ask" in interaction.set_value("reply_mode", "ask me first"))
    ar, w = fresh(started_ago=AR.STARTUP_GRACE_S + 5)
    w.seen_note(note("Ira", "hi"))
    await settle()
    check("ask: even one fresh message waits for him", not sends() and "Ira" in ar.asks and "check with you first" in told[-1])

    calls.clear()
    told.clear()
    check("he can switch it back to automatic", "reply by myself" in interaction.set_value("reply_mode", "automatic"))
    ar, w = fresh()                                    # a start-up, in auto mode
    chats["Rahul"] = [{"me": False, "text": "notes bhej"}, {"me": True, "text": "bhej diye"}]
    for n in (note("Priya", "free tonight?"), note("Priya", "??"), note("Rahul", "notes bhej")):
        w.seen_note(n)
    await settle()
    check("auto: nothing is asked", not ar.asks and not any("ASK who" in t for t in told))
    check("auto: one reply per person, in turn", sends() == [("Priya", "hi Priya, this is ROSE")])
    check("auto: still nothing to someone he already answered", "Rahul" in tabs() and not any(s[0] == "Rahul" for s in sends()))

    # ---- the settings ------------------------------------------------------------------------------------------------
    check("smart again", interaction.set_value("reply_mode", "smart").startswith("Smart"))
    check("an unknown mode is refused", interaction.set_value("reply_mode", "sometimes").startswith("error"))
    check("the time away can be set in hours", "120 minutes" in interaction.set_value("reply_ask_after", "2 hours")
          and AR.ask_after_s() == 7200)
    check("…but not to nothing", interaction.set_value("reply_ask_after", "0").startswith("error"))
    check("the summary of his settings names the mode", "reply mode smart" in interaction.describe())

    # ---- his muted people are never asked about ------------------------------------------------------------------------
    calls.clear()
    told.clear()
    interaction.set_value("reply_mode", "ask")
    ar, w = fresh(started_ago=AR.STARTUP_GRACE_S + 5)
    w.rank = lambda n: ("muted", False) if n.sender == "Spammy" else ("normal", False)
    w.seen_note(note("Spammy", "buy now"))
    await settle()
    check("a muted person is not asked about", "Spammy" not in ar.asks and not told)
    interaction.set_value("reply_mode", "smart")

    # ---- the window's Today page: the same question, with Reply / Skip buttons ----------------------------------------
    calls.clear()
    told.clear()
    shown = []
    a.ui = SimpleNamespace(send=lambda **m: shown.append(m))
    ar, w = fresh()
    for n in (note("Zoya", "lunch?"), note("Mum & Dad", "call us"), note("Dev", "ping")):
        w.seen_note(n)
    await settle()
    rows = shown[-1]["asks"] if shown and shown[-1].get("type") == "replies" else []
    check("the window is told who is waiting", [r["who"] for r in rows] == ["Zoya", "Mum & Dad", "Dev"]
          and rows[0]["app"] == "WhatsApp" and rows[0]["text"] == "lunch?" and shown[-1]["mode"] == "smart")
    check("a name with '&' in it is one person, not two", (await ar.decide("skip", "Mum & Dad")).startswith("Okay"))
    check("…and the window drops it", [r["who"] for r in shown[-1]["asks"]] == ["Zoya", "Dev"])
    await ar.decide("reply", "all")
    await settle()
    check("Reply to all empties the card", shown[-1]["asks"] == [] and ("Zoya", "hi Zoya, this is ROSE") in sends())
    del a.ui


asyncio.run(main())
print("ALL PASSED" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)

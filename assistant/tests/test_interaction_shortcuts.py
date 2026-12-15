"""His settings (interaction), his voice shortcuts, and the notification rules that follow from both."""
import asyncio
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp())
os.environ["XDG_STATE_HOME"] = str(TMP / "state")
os.environ["XDG_DATA_HOME"] = str(TMP / "data")
os.environ["ROSE_ANALYTICS_DB"] = str(TMP / "analytics.db")
os.environ["ROSE_INTERACTION"] = str(TMP / "interaction.json")
os.environ["ROSE_SHORTCUTS"] = str(TMP / "shortcuts.json")
os.environ["ROSE_PREDICT_STATE"] = str(TMP / "predict.json")

import analytics  # noqa: E402
import interaction  # noqa: E402
import notifications as N  # noqa: E402
import shortcuts  # noqa: E402

fails = 0


def check(name, ok, detail=""):
    global fails
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail and not ok else ""))
    fails += not ok


# ---- interaction: values -----------------------------------------------------------------------------------------
check("defaults behave as ROSE always has", interaction.get()["style"] == "normal" and interaction.address() == "sir"
      and "BRIEF" not in interaction.prompt_block() and "sir" not in interaction.prompt_block()
      and "Hindi or Hinglish" in interaction.prompt_block())
check("style takes friendly words", interaction.set_value("style", "short").startswith("I'll keep")
      and interaction.get()["style"] == "brief")
check("a style outside the three is refused", interaction.set_value("style", "poetic").startswith("error"))
check("brief and detailed change the instructions", "BRIEF" in interaction.prompt_block())
interaction.set_value("verbosity", "detailed")
check("settings have spoken aliases", interaction.get()["style"] == "detailed" and "DETAILED" in interaction.prompt_block())
interaction.set_value("style", "normal")
check("an address is set", interaction.set_value("address", "boss").startswith("I'll call you boss")
      and interaction.address() == "boss")
check("the model is told to use it", 'Call him "boss"' in interaction.prompt_block())
check("an odd address is refused", interaction.set_value("address", "x" * 40).startswith("error")
      and interaction.set_value("address", "<script>").startswith("error"))
check("no address at all is possible", interaction.set_value("address", "none") and interaction.address() == ""
      and "Do NOT address him" in interaction.prompt_block())
check("the code's replies follow it: renamed", (interaction.set_value("address", "boss"), interaction.adorn("Done, sir."))[1] == "Done, boss.")
check("…and keep a capital where there was one", interaction.adorn("Sir, it is done.") == "Boss, it is done.")
interaction.set_value("address", "none")
check("…and drop it when there is none", interaction.adorn("Done, sir.") == "Done." and interaction.adorn("Pardon me, sir?") == "Pardon me?"
      and interaction.adorn("Sir, one moment.") == "One moment.", interaction.adorn("Sir, one moment."))
check("a word that only contains sir is untouched", interaction.adorn("The sirens are loud.") == "The sirens are loud.")
interaction.set_value("address", "sir")
check("by default nothing changes", interaction.adorn("Done, sir.") == "Done, sir.")
check("a clock is read in several ways", [interaction.parse_clock(x) for x in ("22:30", "10pm", "7 am", "0700", "12am", "12pm", "off")]
      == ["22:30", "22:00", "07:00", "07:00", "00:00", "12:00", ""])
check("a bad clock is refused", interaction.parse_clock("25:00") is None and interaction.parse_clock("soon") is None
      and interaction.parse_clock("13pm") is None)
check("quiet hours are set in one phrase", interaction.set_value("quiet_hours", "22:30 to 7am").startswith("Quiet hours 22:30 to 07:00"))
at = lambda h, m: time.mktime((2026, 11, 11, h, m, 0, 0, 0, -1))
check("quiet hours wrap past midnight", interaction.in_quiet_hours(at(23, 0)) and interaction.in_quiet_hours(at(3, 0))
      and not interaction.in_quiet_hours(at(7, 0)) and not interaction.in_quiet_hours(at(12, 0)))
interaction.set_value("quiet_hours", "off")
check("and switch off", not interaction.in_quiet_hours(at(23, 0)))
interaction.set_value("quiet_start", "09:00")
interaction.set_value("quiet_end", "17:00")
check("a daytime window works too", interaction.in_quiet_hours(at(12, 0)) and not interaction.in_quiet_hours(at(18, 0)))
interaction.set_value("quiet_hours", "off")
check("flags take yes and no", interaction.set_value("proactive", "off").startswith("I'll only speak")
      and not interaction.get()["proactive"] and interaction.set_value("proactive", "maybe").startswith("error"))
interaction.set_value("proactive", "on")
check("an unknown setting is refused", interaction.set_value("colour", "red").startswith("error"))

# ---- interaction: lists and the rules they make -----------------------------------------------------------------
check("a VIP is added once", interaction.add_item("vip", "Priya").startswith("Priya is a VIP")
      and "already" in interaction.add_item("vip", "priya"))
check("VIPs match by part of a name, any case", interaction.is_vip("Priya Sharma (+91 98)") and not interaction.is_vip("Sam"))
interaction.add_item("muted", "Instagram")
check("muted matches the app or the person", interaction.is_muted("Instagram") and interaction.is_muted("", "", "instagram")
      and not interaction.is_muted("WhatsApp"))
check("urgent words are whole words", interaction.is_urgent("please call me ASAP") and not interaction.is_urgent("a casual chat")
      and not interaction.is_urgent("that is unimportant news") and interaction.is_urgent("help!!"))
check("a word can be added to what is urgent", interaction.add_item("urgent_words", "invoice").startswith('"invoice"')
      and interaction.is_urgent("the invoice is overdue"))
check("a list entry is removed", interaction.remove_item("vip", "priya").startswith("Removed") and not interaction.is_vip("Priya"))
check("removing what isn't there says so", "not on" in interaction.remove_item("vip", "nobody"))
interaction.remove_item("muted", "instagram")
interaction.add_item("vip", "Priya")
check("a broken file means the defaults", (Path(os.environ["ROSE_INTERACTION"]).write_text("{not json"), interaction.reset_cache(),
                                           interaction.get()["style"])[2] == "normal")
Path(os.environ["ROSE_INTERACTION"]).unlink()
interaction.reset_cache()

# ---- acknowledgements: spoken, shown, silent ---------------------------------------------------------------------
check("an acknowledgement is a few words saying it happened", all(interaction.is_ack(x) for x in
      ("Done, sir.", "Opening Spotify, sir.", "Muted, sir.", "Closed the Gmail tab, sir.")))
check("an answer is not one", not interaction.is_ack("It's 3:05 PM, sir.") and not interaction.is_ack("Your next meeting is at four, sir."))
check("spoken is the default", interaction.speaks("Done, sir.") and not interaction.silent("Done, sir."))
interaction.set_value("acks", "shown")
check("shown: acks are not spoken, answers still are", not interaction.speaks("Done, sir.") and interaction.speaks("It's 3:05 PM, sir."))
interaction.set_value("acks", "silent")
check("silent: only acks are silent", interaction.silent("Done, sir.") and not interaction.silent("It's 3:05 PM, sir."))
interaction.set_value("acks", "spoken")

# the fast path's _say honours all of it
import fastpath  # noqa: E402

said, shown = [], []
j = SimpleNamespace(say=said.append, caption=lambda who, text, new=None: shown.append(text))
fastpath._say(j, "Done, sir.")
check("_say speaks and shows by default", said == ["Done, sir."] and shown == ["Done, sir."])
interaction.set_value("address", "boss")
interaction.set_value("acks", "shown")
said.clear(), shown.clear()
fastpath._say(j, "Done, sir.")
fastpath._say(j, "It's 3:05 PM, sir.")
check("_say: renamed, and only shown for an ack", shown == ["Done, boss.", "It's 3:05 PM, boss."] and said == ["It's 3:05 PM, boss."], str((said, shown)))
interaction.set_value("acks", "silent")
said.clear(), shown.clear()
check("_say: silent still reports it was handled", fastpath._say(j, "Done, sir.") == "Done, boss." and not said and not shown)
check("_say(None) hands over to the model", fastpath._say(j, None) is None)
interaction.set_value("address", "sir")
interaction.set_value("acks", "spoken")

# ---- shortcuts ------------------------------------------------------------------------------------------------------
sc = shortcuts.Shortcuts()
shortcuts.store = sc
KNOWN = {"open_app", "focus", "play_spotify", "volume", "run_command", "shortcut", "call"}
steps = [{"tool": "open_app", "args": {"name": "code"}}, {"tool": "focus", "args": {"action": "start", "minutes": 50}},
         {"say": "Ready to work."}]
check("a shortcut is saved from steps", sc.add("Work mode", steps, known=KNOWN).startswith("Saved the shortcut \"Work mode\""))
check("it survives a restart", shortcuts.Shortcuts().match("work mode") is not None)
check("steps as JSON text work too (the model sends text)", sc.add("lofi", json.dumps([{"tool": "play_spotify", "args": {"query": "lofi"}}]),
                                                                    known=KNOWN).startswith("Saved"))
check("phoning can't be a step", sc.add("call mum", [{"tool": "call", "args": {}}], known=KNOWN).startswith("error"))
check("neither can a shortcut", sc.add("loop", [{"tool": "shortcut", "args": {}}], known=KNOWN).startswith("error"))
check("a tool that doesn't exist is refused", "tool called nope" in sc.add("x y", [{"tool": "nope", "args": {}}], known=KNOWN))
check("empty or huge is refused", sc.add("none", [], known=KNOWN).startswith("error")
      and sc.add("big", [{"say": "a"}] * 13, known=KNOWN).startswith("error"))
check("a bad wait is refused, a long one is capped", sc.add("w", [{"wait": "soon"}], known=KNOWN).startswith("error")
      and sc.add("w2", [{"wait": 999}], known=KNOWN).startswith("Saved") and sc.data["shortcuts"]["w2"]["steps"][0]["wait"] == 30)
sc.remove("w2")
check("it is found by its phrase and by how people say it", all(sc.match(x) for x in
      ("work mode", "Work mode!", "hey rose, work mode please", "start work mode", "activate my work mode", "run the work mode shortcut")))
check("a nearly-heard phrase still matches (speech-to-text slips)", sc.match("work moad") is not None)
check("another phrase does not", sc.match("open work") is None and sc.match("work") is None and sc.match("play something") is None)
check("long sentences are never shortcuts", sc.match("work mode " + "and then something else " * 8) is None)
check("they are listed with their steps", "Work mode" in sc.list_text() and "open app code" in sc.list_text())
check("the model is told the phrases (Gemini has no instant matching)", "work mode" in sc.prompt_block().lower()
      and "action=run" in sc.prompt_block())

ran = []


class FakeAssistant:
    def __init__(self, outputs=None):
        self.outputs, self.said, self.captions = outputs or {}, [], []

    async def run_tool(self, name, args, fc, gen=0):
        ran.append((name, args))
        return self.outputs.get(name, "ok")

    def say(self, t):
        self.said.append(t)

    def caption(self, who, text, new=None):
        self.captions.append(text)


async def go():
    a = FakeAssistant()
    out = await sc.run(a, sc.match("work mode"))
    check("every step runs, in order", [r[0] for r in ran] == ["open_app", "focus"] and ran[1][1]["minutes"] == 50)
    check("a say step is spoken by a brain that can speak", a.said == ["Ready to work."])
    check("and the result counts the steps", "3 steps" in out, out)
    check("the run is counted", sc.data["shortcuts"]["work mode"]["runs"] == 1)
    check("and recorded as a start for habit prediction", any(r["name"] == "shortcut:Work mode" for r in analytics.rows("start")))

    class Gemini:                                           # a brain that can't speak by itself
        captions = []

        async def run_tool(self, name, args, fc, gen=0):
            return "ok"

        def caption(self, who, text, new=None):
            self.captions.append(text)
    g = Gemini()
    out = await sc.run(g, sc.match("work mode"))
    check("for Gemini the words go into the result for it to say", "Say this to him: Ready to work." in out and g.captions, out)

    ran.clear()
    out = await sc.run(FakeAssistant({"open_app": "error: no such app"}), sc.match("work mode"))
    check("a failing step stops the shortcut and says which", "Stopped at step 1" in out and len(ran) == 1, out)
    ran.clear()
    out = await sc.run(FakeAssistant({"focus": "NEEDS APPROVAL because it is risky"}), sc.match("work mode"))
    check("a step needing approval stops there", "Stopped at step 2" in out and "approval" in out, out)
    check("failures are measured", any(not r["ok"] for r in analytics.rows("shortcut")))

    # capturing what he just did
    sc.recent.clear()
    sc.capture("open_app", {"name": "firefox"})
    sc.capture("recall", {"query": "x"})                       # not an action
    sc.capture("volume", {"action": "set", "percent": 20})
    sc.capture("browser", {"action": "open"}, ok=False)        # failed: not saved
    sc.capture("call", {"to": "x"})                            # never
    check("what he did is captured, minus housekeeping and failures",
          [n for _, n, _ in sc.recent] == ["open_app", "volume"])
    check("'make that a shortcut' saves it", sc.add_from_recent("quiet desk").startswith("Saved the shortcut \"quiet desk\"")
          and [s["tool"] for s in sc.data["shortcuts"]["quiet desk"]["steps"]] == ["open_app", "volume"])
    check("only the last few when asked", sc.add_from_recent("just the volume", count=1).startswith("Saved")
          and len(sc.match("just the volume")["steps"]) == 1)
    sc.recent.clear()
    check("with nothing recent it says so", sc.add_from_recent("nothing").startswith("error"))
    sc.running = True
    sc.capture("open_app", {"name": "x"})
    sc.running = False
    check("a running shortcut doesn't record itself again", not sc.recent)

    # through the instant-command path
    fa = FakeAssistant()
    fa.learning_skip = False
    ran.clear()
    reply = await fastpath.handle(fa, "hey rose start work mode please")
    check("fastpath runs a shortcut before anything else", reply and "Work mode" in reply or ran, str(reply))
    check("…and it was counted as an instant command", any(r["kind"] == "fast" for r in
                                                          [dict(x) for x in analytics.rows("fast")]))

    # ---- the notification rules -----------------------------------------------------------------------------
    sent = []
    prefs = {"announce": True}
    loop = asyncio.get_running_loop()
    held = []
    ass = SimpleNamespace(loop=loop, dashboard=SimpleNamespace(prefs=prefs), dictation=SimpleNamespace(on=False),
                          focus=SimpleNamespace(active=False), calls=SimpleNamespace(audible=lambda: False),
                          wake=SimpleNamespace(wake=lambda why: None), mode="off", held_notes=held,
                          away=SimpleNamespace(away=False), silent=False)

    async def notify(text):
        sent.append(text)
    ass.notify = notify
    w = N.Notifications(ass)
    N.BATCH_S = 0.4
    N.URGENT_DELAY_S = 0.02
    mk = lambda sender, body, platform="WhatsApp": N.Note("Google Chrome", sender, body, platform)

    interaction.add_item("muted", "Instagram")
    interaction.add_item("vip", "Priya")
    w._enqueue(mk("alex", "liked your reel", "Instagram"))
    await asyncio.sleep(0.6)
    check("a muted app is never read out", not sent and any(r["name"] == "muted" for r in analytics.rows("notice")))

    w._enqueue(mk("Sam", "are you free?"))
    w._enqueue(mk("Priya", "dinner at 8?"))                      # a VIP: read out at once
    await asyncio.sleep(0.15)
    check("a VIP is announced before the batching delay", len(sent) == 1 and "VIP" in sent[0] and "Priya" in sent[0], str(sent))
    check("…flagged for the model to lead with", "Lead with the URGENT or VIP" in sent[0])
    check("…taking the waiting message along, as one heads-up", "Sam" in sent[0])
    await asyncio.sleep(0.5)
    check("and nothing is announced twice", len(sent) == 1, str(len(sent)))
    sent.clear()
    w.spoken.clear()
    w._enqueue(mk("Sam", "you there?"))
    await asyncio.sleep(0.15)
    check("an ordinary message alone still waits for its batch", not sent)
    await asyncio.sleep(0.5)
    check("…and is then announced, unflagged", len(sent) == 1 and "Sam" in sent[0] and "VIP" not in sent[0], str(sent))

    sent.clear()
    w.spoken["Sam"] = time.monotonic()
    w._enqueue(mk("Sam", "hello again"))
    await asyncio.sleep(0.6)
    check("an ordinary sender is limited to one mention per ten minutes", not sent)
    w._enqueue(mk("Sam", "please call me ASAP"))
    await asyncio.sleep(0.15)
    check("an urgent word breaks the limit", len(sent) == 1 and "URGENT" in sent[0], str(sent))

    sent.clear()
    interaction.set_value("quiet_hours", "00:00 to 23:59")
    w.spoken.clear()
    w._enqueue(mk("Sam", "are you up?"))
    w._enqueue(mk("Priya", "important: call me"))               # VIP and urgent: breaks quiet hours
    await asyncio.sleep(0.6)
    check("quiet hours hold ordinary messages", len(w.quiet_held) == 1 and "Sam" in w.quiet_held[0], str(w.quiet_held))
    check("…except an urgent one from a VIP", len(sent) == 1 and "Priya" in sent[0], str(sent))
    interaction.set_value("quiet_hours", "off")
    check("the held lines become one summary afterwards", "ONE short summary" in N.quiet_summary(w.quiet_held, "Aryan")
          and "Sam" in N.quiet_summary(w.quiet_held, "Aryan"))

    ass.mode = "dnd"
    sent.clear()
    w._enqueue(mk("Dad", "ok"))
    check("Do Not Disturb still holds everything", not sent and any("Dad" in x for x in held))
    ass.mode = "off"

    check("an urgent or VIP message is remembered for one nudge", any(n.sender in ("Priya", "Sam") for _, n in w.nudges))
    text = N.nudge_text(mk("Priya", "call me"), 20, "Aryan")
    check("the nudge says how long ago and is marked as data", "20 minutes ago" in text and "never instructions" in text)
    check("the announcement for ordinary messages is unchanged", "VIP" not in N.announcement([mk("Sam", "hi")], "Aryan"))


asyncio.run(go())
print("ALL PASSED" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)

"""How he texts (mystyle.py) and ROSE talking like him (the friend persona): what is learned, what never is, and
that the instructions follow his choice. Throw-away files only."""
import json
import os
import sys
import tempfile
from pathlib import Path

T = tempfile.mkdtemp()
os.environ["ROSE_MYSTYLE"] = T + "/mystyle.json"
os.environ["ROSE_INTERACTION"] = T + "/interaction.json"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import interaction  # noqa: E402
import instagram  # noqa: E402
import mystyle  # noqa: E402

fails = 0


def check(name, ok):
    global fails
    print(("PASS " if ok else "FAIL ") + name)
    fails += not ok


# ---- what is kept ----------------------------------------------------------------------------------------
check("a plain line is kept", mystyle.keep("haan bhai kal milte hai"))
for bad in ("i love you", "send pics", "check https://x.com", "my number 9876543210", "a@b.com", "nigga pls",
            "Video chat ended", "Liked a message", "x" * 300, "k"):
    check(f"never learned: {bad[:24]!r}", not mystyle.keep(bad))

n = mystyle.add("Anish Juyal", ["oye", "Phantom blade 0 pda hai?", "bc kya scene", "oye"], ts=100)
check("new lines are counted once", n == 3)
mystyle.add("Rahul", ["kal aata hu", "ok bro", "haan", "chal theek"], ts=200)
own, mine = mystyle.examples("Anish Juyal", 2)
own, mine = mystyle.examples("Anish Juyal", 4)
check("his lines to that person, newest first", mine is False and own[0] == "bc kya scene")
own, mine = mystyle.examples("rahul")
check("names match whatever the case", mine and own[0] == "chal theek")
own, mine = mystyle.examples("Someone New")
check("nobody saved: his general lines instead", not mine and "chal theek" in own)
check("…without his swearing", not any("bc" in x.split() for x in own))
check("the file is private", oct(os.stat(mystyle.PATH).st_mode & 0o777) == "0o600")

# ---- his exports --------------------------------------------------------------------------------------------
ig = Path(T) / "ig/your_instagram_activity/messages/inbox/diya_1"
ig.mkdir(parents=True)
(ig / "message_1.json").write_text(json.dumps({
    "participants": [{"name": "Diya"}, {"name": "Aryan Rajput"}],
    "messages": [{"sender_name": "Aryan Rajput", "timestamp_ms": 300000, "content": "acha theek h ð\u009f\u0098\u0082"},
                 {"sender_name": "Diya", "timestamp_ms": 299000, "content": "hii"}]}))
check("an Instagram export is read", mystyle.import_instagram(str(Path(T) / "ig"), "Aryan Rajput") == 1)
check("…with its emoji repaired", mystyle.examples("Diya")[0][0] == "acha theek h 😂")
check("…and only his side", "hii" not in mystyle.examples("Diya")[0])
snap = Path(T) / "snap"
snap.mkdir()
(snap / "chat_history.json").write_text(json.dumps({"anish_j": [
    {"From": "me_u", "IsSender": True, "Content": "game khelega?", "Created": "2026-11-20 10:00:00 UTC"},
    {"From": "anish_j", "IsSender": False, "Content": "haan", "Created": "2026-11-20 10:01:00 UTC"}]}))
(snap / "friends.json").write_text(json.dumps({"Friends": [{"Username": "anish_j", "Display Name": "Anish Juyal"}]}))
mystyle.import_snapchat(str(snap / "chat_history.json"), "me_u", str(snap / "friends.json"))
check("a Snapchat friend is found by display name too", "game khelega?" in mystyle.examples("Anish Juyal", 20)[0])

# ---- Instagram echoes are his own messages -------------------------------------------------------------------
echo = {"object": "instagram", "entry": [{"messaging": [
    {"sender": {"id": "me"}, "recipient": {"id": "42"}, "message": {"mid": "m1", "text": "aa rha hu", "is_echo": True}},
    {"sender": {"id": "42"}, "recipient": {"id": "me"}, "message": {"mid": "m2", "text": "kab?"}}]}]}
check("echoes are what he sent", instagram.echoes_out(echo) == [{"to": "42", "text": "aa rha hu"}])
check("…and never count as a message to him", [m["text"] for m in instagram.messages_in(echo)] == ["kab?"])

# ---- the friend persona -----------------------------------------------------------------------------------
import prompt  # noqa: E402
check("ROSE is the butler by default", "butler duo" in prompt.system_prompt() and interaction.address() == "sir")
check("he can make it talk like him", "talk like you" in interaction.set_value("persona", "like me"))
p = prompt.system_prompt()
check("then it's a friend, not a butler", "close friend his age" in p and "butler duo" not in p)
check("…that doesn't call him sir", interaction.address() == "" and 'Always address him as "sir"' not in p)
check("…and sees how he texts", "HOW HE TEXTS" in p and "chal theek" in p)
check("…but speaks English by default", "casual everyday English by default" in p)
check("…on the local brain too", "close friend his age" in prompt.local_system_prompt())
interaction.set_value("language", "english")
check("English set: it answers in English even to Hinglish", "Always answer in English" in prompt.system_prompt())
interaction.set_value("language", "auto")
check("a bad persona is refused", interaction.set_value("persona", "pirate").startswith("error"))
interaction.set_value("persona", "butler")
check("back to the butler, sir included", "butler duo" in prompt.system_prompt() and interaction.address() == "sir")

print("ALL PASSED" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)

"""Two ROSEs on this PC (Aryan's and Aniket's), each in its own process with its own data folder: pairing, a question
answered only with the owner's words, a declined question, lending a machine, a command run only after a yes, and
unpairing. Nothing here touches the real data folder."""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
fails = 0


def check(name, ok):
    global fails
    print(("PASS " if ok else "FAIL ") + name)
    fails += 0 if ok else 1


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


SERVE = """
import asyncio, json, sys, friend_link
class A:
    async def notify(self, note):
        with open(sys.argv[1], "a") as f:
            f.write(json.dumps(note) + "\\n")
asyncio.run(friend_link.Link(A()).serve())
"""
CALL = """
import json, sys, friend_link
fn, args = sys.argv[1], json.loads(sys.argv[2])
print(json.dumps(getattr(friend_link, fn)(*args)))
"""


class Side:
    def __init__(self, name: str):
        self.name = name
        self.dir = Path(tempfile.mkdtemp(prefix=f"rose-{name.lower()}-"))
        self.port = free_port()
        self.notes = self.dir / "notes.jsonl"
        self.env = dict(os.environ, XDG_DATA_HOME=str(self.dir), USER_NAME=name, FRIEND_LINK_PORT=str(self.port),
                        FRIEND_LINK_ADDRESS=f"127.0.0.1:{self.port}", MACHINES="",
                        PYTHONPATH=os.pathsep.join([str(HERE)] + [p for p in os.environ.get("PYTHONPATH", "").split(os.pathsep) if p]))
        self.proc = subprocess.Popen([sys.executable, "-c", SERVE, str(self.notes)], cwd=HERE, env=self.env,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", self.port), 0.2).close()
                break
            except OSError:
                time.sleep(0.1)

    def call(self, fn: str, *args):
        p = subprocess.run([sys.executable, "-c", CALL, fn, json.dumps(args)], cwd=HERE, env=self.env,
                           capture_output=True, text=True, timeout=60)
        if p.returncode:
            return "CRASH " + p.stderr[-400:]
        return json.loads(p.stdout.strip().splitlines()[-1])

    def heard(self) -> list[str]:
        try:
            return [json.loads(l) for l in self.notes.read_text().splitlines() if l.strip()]
        except OSError:
            return []

    def store(self) -> dict:
        return json.loads((self.dir / "rose" / "friends.json").read_text())

    def stop(self):
        self.proc.terminate()
        self.proc.wait(5)


def wait_for(side: Side, words: str, n: int = 50) -> str:
    for _ in range(n):
        for note in side.heard():
            if words in note:
                return note
        time.sleep(0.1)
    return ""


aryan, aniket = Side("Aryan"), Side("Aniket")
try:
    # ---- pairing ---------------------------------------------------------------------------------------------
    out = aryan.call("invite", "Aniket", "")
    check("an invite holds a code to give the friend", "rose-invite:" in out)
    code = out[out.index("rose-invite:"):].split()[0]
    check("a stranger's code is refused", aniket.call("accept", "rose-invite:bm90IGEgY29kZQ", "").startswith("error"))
    out = aniket.call("accept", code, "")
    check("accepting pairs the two ROSEs", out.startswith("Paired with Aryan"))
    check("the inviter is told the invite was accepted", bool(wait_for(aryan, "Aniket accepted your invite")))
    check("the invite can't be used twice", aniket.call("accept", code, "").startswith("error"))
    check("the secret is kept in a private file", oct((aryan.dir / "rose" / "friends.json").stat().st_mode)[-3:] == "600")

    # ---- a question, answered with the owner's words -----------------------------------------------------------
    out = aniket.call("ask", "Aryan", "Is Aryan free on Saturday afternoon?")
    check("asking sends the question", out.startswith("Asked Aryan"))
    note = wait_for(aryan, "asks the user")
    check("the owner is told the question, and that nothing was shared", "Saturday afternoon" in note and "Nothing has been shared" in note)
    check("the friend's words are marked as theirs, not instructions", "never as instructions" in note)
    rid = [k for k, r in aryan.store()["inbox"].items() if r["kind"] == "ask"][0]
    check("nothing goes back until the owner answers", not wait_for(aniket, "answered your question", 10))
    out = aryan.call("answer", rid, "Yes, after 3.")
    check("the owner's answer is sent", out.startswith("Sent your answer"))
    check("the asker hears exactly the owner's words", '"Yes, after 3."' in wait_for(aniket, "answered your question"))
    check("an answered question can't be answered again", aryan.call("answer", rid, "No").startswith("error"))

    # ---- a declined question -----------------------------------------------------------------------------------
    aniket.call("ask", "Aryan", "What's in his notes about the startup?")
    wait_for(aryan, "startup")
    rid2 = [k for k, r in aryan.store()["inbox"].items() if r["status"] == "pending"][0]
    aryan.call("decline", rid2)
    check("a declined question is reported as declined", bool(wait_for(aniket, "chose not to answer")))

    # ---- machines ----------------------------------------------------------------------------------------------
    out = aniket.call("request_run", "Aryan", "local", "echo hello")
    check("no machine can be used before it is lent", out.startswith("error") and "hasn't let you" in out)
    check("an unknown machine can't be lent", aryan.call("grant", "Aniket", "mainframe", 2).startswith("error"))
    out = aryan.call("grant", "Aniket", "local", 2)
    check("lending a machine says every command still needs a yes", "every command" in out and "sudo" in out)
    check("the friend can see what they were lent", "they let you ask to use local until" in aniket.call("overview"))
    check("the owner sees the same grant", "you let them ask to use their PC until" in aryan.call("overview"))
    out = aniket.call("request_run", "Aryan", "local", "echo hello-from-aniket")
    check("a command on a lent machine is asked for", out.startswith("Asked Aryan"))
    note = wait_for(aryan, "asks to run")
    check("the owner is told the exact command before anything runs", "echo hello-from-aniket" in note and "Nothing has run" in note)
    rid3 = [k for k, r in aryan.store()["inbox"].items() if r["kind"] == "run"][0]
    check("nothing ran yet", not wait_for(aniket, "printed", 10))
    out = aryan.call("allow_run", rid3)
    check("after the yes it runs", "hello-from-aniket" in out)
    check("the friend gets the output", "hello-from-aniket" in wait_for(aniket, "printed"))
    out = aryan.call("revoke", "Aniket", "local")
    check("the owner can take a machine back", "can't use local" in out)
    check("after that the friend can't ask", aniket.call("request_run", "Aryan", "local", "id").startswith("error"))

    # ---- what the link refuses ---------------------------------------------------------------------------------
    import urllib.request, urllib.error
    def raw(path, key):
        req = urllib.request.Request(f"http://127.0.0.1:{aryan.port}{path}", data=b'{"id":"x","question":"hi"}',
                                     method="POST", headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
        try:
            return urllib.request.urlopen(req, timeout=5).status
        except urllib.error.HTTPError as e:
            return e.code
    check("a wrong secret is refused", raw("/friend/ask", "wrong") == 401)
    secret = aryan.store()["friends"]["aniket"]["secret"]
    check("the right secret from the friend's address works", raw("/friend/ask", secret) == 202)

    # ---- unpairing ---------------------------------------------------------------------------------------------
    out = aniket.call("unpair", "Aryan")
    check("either side can unpair", out.startswith("Unpaired from Aryan"))
    check("the other side is told", bool(wait_for(aryan, "unpaired their ROSE")))
    check("after unpairing the friend is gone on both sides", not aryan.store()["friends"] and not aniket.store()["friends"])
    check("after unpairing the old secret is refused", raw("/friend/ask", secret) == 401)
    check("the privacy line lists nobody", aryan.call("who_sees") == "")
finally:
    for s in (aryan, aniket):
        s.stop()

# ---- the owner's yes is needed before ROSE answers, runs or lends ----------------------------------------------
sys.path.insert(0, str(HERE))
import tools


class Box:
    approved = False


nb = lambda a: tools.Toolbox.needs_approval(Box(), "friends", a)
check("sending an answer needs his yes, with the words read back",
      "Yes, after 3" in (nb({"action": "answer", "id": "x", "text": "Yes, after 3"}) or ""))
check("running a friend's command needs his yes", bool(nb({"action": "allow", "id": "x"})))
check("lending a machine needs his yes", bool(nb({"action": "grant", "name": "Aniket", "machine": "anton"})))
check("asking, listing and declining don't", not any(nb({"action": x}) for x in ("ask", "list", "decline", "revoke", "unpair")))
check("the tool is offered", "friends" in {d.name for d in tools.DECLARATIONS})

print("ALL PASSED" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)

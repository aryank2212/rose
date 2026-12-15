"""RedClove and work (work.py): leads and maybe-leads, the money tally, the GitHub digest (gh faked), meeting action
items into his to-dos (the model faked), portfolio drafts and what moved. Throw-away files only, nothing real called."""
import json
import os
import sys
import tempfile
from pathlib import Path

T = tempfile.mkdtemp()
for k, v in {"ROSE_WORK": "work.json", "ROSE_PORTFOLIO": "drafts/portfolio.md", "ROSE_MEMORY_DB": "memory.db"}.items():
    os.environ[k] = f"{T}/{v}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import memory  # noqa: E402
import work as W  # noqa: E402

fails = 0


def check(name, ok):
    global fails
    print(("PASS " if ok else "FAIL ") + name)
    fails += not ok


# ---- leads -------------------------------------------------------------------------------------------------------------
check("a lead", "Lead Sharma Sweets: new, needs a website" in W.lead("Sharma Sweets", "a website", "+91 98xxxx"))
check("a bad status is refused", W.lead("Sharma Sweets", status="maybe").startswith("error"))
check("it moves", "talking" in W.lead("sharma sweets", status="talking"))
check("listed", "Sharma Sweets (talking, a website)" in W.leads())
check("a message asking for a website is a maybe-lead", W.maybe_lead("Rohit Gym", "bhai ek website banwani hai, kitna lega?"))
check("…once", not W.maybe_lead("Rohit Gym", "website ka kya hua"))
check("a normal message is not", not W.maybe_lead("Anish", "game khelega?"))
check("maybe-leads are shown apart", "Maybe leads (from messages): Rohit Gym" in W.leads())
check("adding one makes it a lead", "Lead Rohit Gym" in W.lead("Rohit Gym", "gym website") and "Maybe leads" not in W.leads())
check("a pitch brief, no invented prices", "no prices unless he gives one" in W.pitch_brief("rohit gym"))
check("no pitch for a stranger", W.pitch_brief("Nobody").startswith("error"))

# ---- money ---------------------------------------------------------------------------------------------------------------
check("amounts like 2k", W._amount("2k") == 2000 and W._amount("₹1,500") == 1500 and W._amount("x") is None)
out = W.money("2k", "Arjun", "hosting")
check("spent, by whom", "₹2,000 spent by Arjun for hosting" in out)
out = W.money("3000", "", "first client: Sharma Sweets", "in")
check("earned, toward the goal", "Earned ₹3,000" in out and "₹2,000 to the ₹5,000 goal" in out)
check("who put in what", "Arjun ₹2,000" in W.tally())
check("nothing silly", W.money("-5").startswith("error") and W.money("5", kind="gift").startswith("error"))

# ---- GitHub (gh faked) -----------------------------------------------------------------------------------------------------
answers = {
    ("repo", "list"): json.dumps([{"name": "redclove", "nameWithOwner": "ak/redclove", "stargazerCount": 3, "isArchived": False},
                                  {"name": "old", "nameWithOwner": "ak/old", "stargazerCount": 9, "isArchived": True}]),
    ("search", "prs"): json.dumps([{"title": "Add pricing page", "repository": {"name": "redclove"}}]),
    ("search", "issues"): json.dumps([{"title": "Login broken", "repository": {"name": "redclove"}}]),
    ("run", "list"): json.dumps([{"conclusion": "failure", "workflowName": "CI", "headBranch": "main"}]),
}
W._gh = lambda *a, timeout=25: answers.get(tuple(a[:2]), "")
first = W.github_digest()
check("GitHub: PRs waiting, issues, failing CI", "Add pricing page" in first and "1 open issues" in first and "CI failing: redclove" in first)
check("archived repos are left out", "old" not in first)
answers[("repo", "list")] = answers[("repo", "list")].replace('"stargazerCount": 3', '"stargazerCount": 5')
check("new stars since last time", "redclove +2" in W.github_digest())
W._gh = lambda *a, timeout=25: ""
check("gh missing or signed out: said so", "couldn't read" in W.github_digest())

# ---- meetings --------------------------------------------------------------------------------------------------------------
W._json = lambda client, models, prompt: {"decisions": ["launch on Friday"], "mine": ["Send Arjun the pricing doc"],
                                          "others": ["Arjun: fix the form"]}
out = W.meeting_actions(None, [], "Arjun: so we launch on Friday? Aryan: yes, I'll send you the pricing doc.")
check("decisions and his action items", "launch on Friday" in out and "Send Arjun the pricing doc" in out)
check("…which are on his to-do list now", any("pricing doc" in r["text"] for r in memory.todo_rows("open")))
check("no transcript, no guessing", W.meeting_actions(None, [], "").startswith("error"))

# ---- portfolio ---------------------------------------------------------------------------------------------------------------
check("a draft is saved for him to edit, never posted", "nothing was posted" in W.portfolio_save("## RedClove\nAI automation for small shops.")
      and "AI automation" in W.DRAFTS.read_text())
check("an unknown project", W.portfolio_facts("no-such-project-xyz").startswith("error"))

# ---- what moved -------------------------------------------------------------------------------------------------------------
m = W.moved()
check("what moved this week", "new leads: Sharma Sweets, Rohit Gym" in m and "talking" in m and "₹3,000 in" in m)

print("ALL PASSED" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)

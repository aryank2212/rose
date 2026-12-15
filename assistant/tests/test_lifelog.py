"""Small things he keeps (lifelog.py) and his screen time (screentime.py), plus commute mode. Throw-away files only."""
import datetime
import os
import sys
import tempfile
import time
from pathlib import Path

T = tempfile.mkdtemp()
for k, v in {"ROSE_LIFELOG": "lifelog.json", "ROSE_SCREENTIME": "screentime.json", "ROSE_INTERACTION": "i.json",
             "ROSE_MEMORY_DB": "memory.db"}.items():
    os.environ[k] = f"{T}/{v}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import interaction  # noqa: E402
import lifelog as L  # noqa: E402
import screentime as S  # noqa: E402

fails = 0


def check(name, ok):
    global fails
    print(("PASS " if ok else "FAIL ") + name)
    fails += not ok


# ---- gym and food -------------------------------------------------------------------------------------------------
check("protein: paneer and two roti", L.protein_of("had paneer and two roti") == 18 + 6)
check("protein: soya chunks counted once", L.protein_of("soya chunks") == 25)
check("protein: a whey shake and 3 eggs", L.protein_of("a whey and 3 eggs") == 24 + 18)
check("protein: nothing known", L.protein_of("chips") == 0)
check("a workout is logged and counted", "1 workout this week" in L.workout("chest and triceps"))
check("food is logged with an estimate", "about 24 g" in L.food("paneer and two roti"))
check("the week reads back", "1 workout this week" in L.body_week() and "protein" in L.body_week())
check("empty logs are refused", L.workout("").startswith("error") and L.food(" ").startswith("error"))

# ---- lost items -----------------------------------------------------------------------------------------------------
check("he tells where something is", "blue bag" in L.put("my charger", "in the blue bag"))
check("…and finds it later", "in the blue bag" in L.where("charger") and "in the blue bag" in L.where("the charger"))
check("unknown things are unknown", "haven't told me" in L.where("passport"))

# ---- bills ------------------------------------------------------------------------------------------------------------
today = datetime.date(2026, 11, 25)
check("a monthly bill", "every month on the 27" in L.bill("Claude Pro", 27, "monthly", 0, "$20"))
check("a yearly bill needs its month", L.bill("Domain", 3, "yearly").startswith("error"))
L.bill("redclove.space", 1, "yearly", 1, "₹900")
check("due soon: a heads-up", L.bills_due(today) == ["Claude Pro ($20) in 2 days"])
check("next month's date rolls over", "due Sun 27 Dec" in L.bills(datetime.date(2026, 11, 28)))
check("the 31st in a short month is its last day", L._next_due({"day": 31, "every": "monthly", "month": 0},
                                                                 datetime.date(2026, 2, 3)) == datetime.date(2026, 2, 28))
check("a bill can be dropped", "Removed" in L.drop_bill("claude pro") and "Claude Pro" not in L.bills(today))

# ---- trips --------------------------------------------------------------------------------------------------------------
L.trip("Dharamshala", "2026-12-20", "2026-12-24", "Volvo bus 9 pm from Majnu ka Tila, seat 14")
out = L.show_trip("dharamshala")
check("a trip keeps its bookings", "seat 14" in out and "5 days" in out)
check("…and a packing list, warm for the hills", "warm jacket" in out and "5 t-shirts" in out)

# ---- clipboard ----------------------------------------------------------------------------------------------------------
now = time.time()
check("a link is kept", L.clip_seen("https://github.com/aryan/redclove", now - 3600))
check("a code or key never is", not L.clip_seen("482913") and not L.clip_seen("sk-ant-api03-abcdefghijklmnop")
      and not L.clip_seen("ghp_1234567890abcdefghij") and not L.clip_seen("my password is x"))
L.clip_seen("notes for DBMS unit 3", now - 60)
check("the link copied an hour ago", "redclove" in L.clips("link", 60).split("|")[0])
check("by words", "DBMS" in L.clips("dbms"))
check("nothing like it", "Nothing" in L.clips("passport"))

# ---- screen time --------------------------------------------------------------------------------------------------------
check("a site in the browser", S.label("google-chrome", "Reels • Instagram - Google Chrome") == "Instagram")
check("an app", S.label("kitty", "~/Projects") == "Terminal" and S.label("com.anthropic.Claude", "Claude") == "Claude")
check("a plain browser page", S.label("google-chrome", "Some blog - Google Chrome") == "Browser")
S.add("Instagram", 2 * 3600)
S.add("VS Code", 90 * 60)
check("today in a line", S.today().startswith("3 h 30 m today: Instagram 2 h 0 m, VS Code 1 h 30 m")
      and "fun 2 h 0 m" in S.today())
check("a soft limit", "60 minutes" in S.set_limit("instagram", 60))
check("…passed: mentioned", S.over_limits() == ["Instagram (2 h 0 m, limit 60 m)"])
S.mark_told(S.over_limits())
check("…once", S.over_limits() == [])
check("the week", "a day" in S.week())

# ---- commute mode ---------------------------------------------------------------------------------------------------------
check("commute mode on", "Commute mode" in interaction.set_value("commute", "on") and "COMMUTE MODE" in interaction.prompt_block())
interaction.set_value("commute", "off")
check("…and off", "COMMUTE" not in interaction.prompt_block())

print("ALL PASSED" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)

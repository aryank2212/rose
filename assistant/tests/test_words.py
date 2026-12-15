"""His own words (words.py) and what she heard while muted (observed.py). Temporary files only.
Run: .venv/bin/python tests/test_words.py"""
import os
import sys
import tempfile
import time
from pathlib import Path

_T = tempfile.mkdtemp()
os.environ["XDG_STATE_HOME"] = _T + "/state"
os.environ["XDG_DATA_HOME"] = _T + "/data"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import observed  # noqa: E402
import prompt  # noqa: E402
import words  # noqa: E402

fails = 0


def check(name, ok):
    global fails
    print(("PASS " if ok else "FAIL ") + name)
    fails += not ok


check("a fix is made at once", words.add_fix("Roze", "Rose").startswith("From now on")
      and words.apply("hey roze, open YouTube") == "hey Rose, open YouTube")
check("only whole words", words.apply("Rozee") == "Rozee")
check("too short to fix safely", words.add_fix("ok", "Clove").startswith("error"))
check("a fix for nothing is refused", words.add_fix("same", "SAME").startswith("error"))
check("a name is learned once", words.add_name("Jellyfin").startswith("Learned") and words.add_name("jellyfin").startswith("I already")
      and "Jellyfin" in prompt.personal_vocabulary())
check("the list shows both", "Jellyfin" in words.listing() and "Roze" in words.listing())
check("removing a fix", words.remove("Roze").startswith("Removed 1") and words.apply("roze") == "roze")

check("nothing heard while muted", observed.text().startswith("Nothing"))
observed.add("I had dreams three times", "Sounds like your subconscious")
observed.add("   ")
check("what was said is kept, blanks are not", len(observed.recent()) == 1 and observed.recent()[0]["heard"] == "I had dreams three times")
check("the recap names it", "I had dreams three times" in observed.text())
check("only since", observed.recent(since=time.time() + 5) == [])
check("readable only by him", oct(observed.PATH.stat().st_mode & 0o777) == "0o600")
observed.clear()
check("cleared", observed.recent() == [])
print("ALL PASSED" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)

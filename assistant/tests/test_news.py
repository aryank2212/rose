"""News in a second (news.py) and no running commentary (interaction narrate): the feed is read, sections and
topics, the cache, offline mode, and the instructions. Nothing real is fetched."""
import os
import sys
import tempfile
import time
from pathlib import Path

T = tempfile.mkdtemp()
os.environ["ROSE_INTERACTION"] = T + "/i.json"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import interaction  # noqa: E402
import news  # noqa: E402
import toolpick  # noqa: E402

fails = 0


def check(name, ok):
    global fails
    print(("PASS " if ok else "FAIL ") + name)
    fails += not ok


now = time.strftime("%a, %d %b %Y %H:%M:%S GMT", time.gmtime(time.time() - 1800))
FEED = f"""<?xml version="1.0"?><rss><channel><title>Google News</title>
<item><title>India faces fresh US tariff threat - India Today</title><source url="x">India Today</source><pubDate>{now}</pubDate></item>
<item><title>India faces fresh US tariff threat - NDTV</title><source url="y">NDTV</source><pubDate>{now}</pubDate></item>
<item><title>Monsoon session ends &amp; bills pass - The Hindu</title><source url="z">The Hindu</source><pubDate>{now}</pubDate></item>
</channel></rss>""".encode()
items = news.parse(FEED)
check("headlines are read, the source split off", items[0]["title"] == "India faces fresh US tariff threat" and items[0]["source"] == "India Today")
check("the same story from two papers once", len(items) == 2)
check("HTML entities decoded", items[1]["title"] == "Monsoon session ends & bills pass")
check("how old", news._ago(items[0]["age"]) == "just now")

asked = []


class R:
    def __init__(self, url):
        asked.append(url)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def read(self):
        return FEED
news.urllib.request.urlopen = lambda req, timeout=8: R(req.full_url)
out = news.headlines("world and national")
check("world and national news: two feeds, one reply", "World:" in out and "India:" in out and len(asked) == 2
      and "WORLD" in asked[0] and "NATION" in asked[1])
check("…told to answer at once, no 'searching'", "no 'searching'" in out)
news.headlines("world, india")
check("asked again soon: from the cache", len(asked) == 2)
news.headlines(query="Nvidia")
check("a topic is a feed search", "search?q=Nvidia" in asked[-1])
import privacy  # noqa: E402
privacy.offline = lambda: True
news._cache.clear()
check("offline mode: no news, said why", news.headlines("tech").startswith("error") and "offline" in news.headlines("tech"))
privacy.offline = lambda: False

check("the news tool is always offered", "news" in toolpick.CORE)

# ---- no running commentary ------------------------------------------------------------------------------------
check("narration is on by default", interaction.get()["narrate"] is True and "COMMENTARY" not in interaction.prompt_block())
check("he can turn it off", "No running commentary" in interaction.set_value("narration", "off"))
check("…then the model is told not to announce steps", "NO RUNNING COMMENTARY" in interaction.prompt_block())

print("ALL PASSED" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)

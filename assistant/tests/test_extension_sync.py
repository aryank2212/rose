"""Rose Hands is kept in one permanent folder, equal to the checkout's. Run: .venv/bin/python tests/test_extension_sync.py"""
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import extension_sync as es  # noqa: E402

fails = 0


def check(name, ok):
    global fails
    print(("PASS " if ok else "FAIL ") + name)
    fails += not ok


tmp = Path(tempfile.mkdtemp())
src, dst = tmp / "src", tmp / "data" / "chrome_extension"
src.mkdir()
for n in es.FILES:
    (src / n).write_text(f"// {n} v1\n")
es.SOURCE, es.STABLE = src, dst
check("first run copies everything", es.sync() and all((dst / n).read_text() == f"// {n} v1\n" for n in es.FILES))
check("nothing changed: nothing copied", es.sync() is False)
(src / "lib.js").write_text("// lib.js v2\n")
check("a changed file is copied", es.sync() and (dst / "lib.js").read_text() == "// lib.js v2\n")
(dst / "old_thing.js").write_text("x")
check("a file the extension no longer has is removed", es.sync() and not (dst / "old_thing.js").exists())

home = tmp / "home"
prefs = home / ".config" / "google-chrome" / "Default"
prefs.mkdir(parents=True)
es.Path.home = staticmethod(lambda: home)
(prefs / "Preferences").write_text(json.dumps({"extensions": {"settings": {es.EXTENSION_ID: {"path": str(src)}}}}))
check("Chrome's folder is read from its settings", es.chrome_folder() == str(src))
check("another folder than the permanent one is noticed", es.using_stable() is False)
(prefs / "Preferences").write_text(json.dumps({"extensions": {"settings": {es.EXTENSION_ID: {"path": str(dst)}}}}))
check("the permanent folder is recognised", es.using_stable() is True)
(prefs / "Preferences").write_text("{}")
check("unknown: no nagging", es.using_stable() is True)
print("ALL PASSED" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)

"""The Setup / Online booking page never waits long for Open Dental's chairs (Dec 10: Aroma's Setup took 32 s while
Open Dental was down). The last good list is kept on the disk and shown at once when Open Dental is slow or down; a
failed read isn't repeated on every visit. A fake Open Dental, nothing real touched.

    python test_chairs_wait.py
"""
import json
import os
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = tempfile.mkdtemp()
os.environ.update(DATA_ROOT=ROOT, DATA_DIR=ROOT, DASHBOARD_DIR=os.path.join(ROOT, "dashboard"))

from dashboard import booking  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


GOOD = {"chairs": [{"num": "3", "name": "Hygiene 1", "hidden": False, "prov": "2"}],
        "providers": [{"num": "2", "name": "Dr. Sam"}]}
reads = []
mode = {"m": "good"}
release = threading.Event()


def fake(cid):
    reads.append(cid)
    if mode["m"] == "good":
        return json.loads(json.dumps(GOOD))
    if mode["m"] == "down":
        return {"error": "ConnectTimeout: api.opendental.com"}
    release.wait(10)                      # "slow": Open Dental takes long to answer
    return json.loads(json.dumps(GOOD))


booking.CHAIRS = fake
booking.WAIT = 0.3


def fresh_start():
    booking._chair_cache.clear()
    reads.clear()


def timed(cid, fresh=False):
    t = time.time()
    out = booking.chairs_cached(cid, fresh=fresh)
    return out, time.time() - t


print("--- a good read")
fresh_start()
out, dt = timed("od1")
check("a good read is returned as before", out.get("chairs") == GOOD["chairs"] and "note" not in out and "error" not in out)
saved = os.path.join(ROOT, "dashboard", "chairs", "od1.json")
check("... and saved on the disk (chairs and providers only)", os.path.isfile(saved)
      and json.load(open(saved)).get("chairs") == GOOD["chairs"])
out, dt = timed("od1")
check("... and kept for 5 minutes (no second read)", len(reads) == 1 and out.get("chairs") == GOOD["chairs"])

print("--- Open Dental down")
fresh_start()
mode["m"] = "down"
out, dt = timed("od1")
check("down, with a list saved before: the saved list, at once", out.get("chairs") == GOOD["chairs"] and dt < 1)
check("... with a note saying it couldn't read Open Dental just now",
      "Couldn't read the chairs from Open Dental just now" in (out.get("note") or "") and "error" not in out)
out, dt = timed("od1")
check("a failed read isn't repeated on the next visit (kept for a few minutes)", len(reads) == 1 and dt < 0.1)
out, dt = timed("od1", fresh=True)
check("... but 'Try again' asks Open Dental again", len(reads) == 2)
booking._chair_cache["od1"] = (time.time() - booking.ERROR_KEEP - 1, {"error": "old"})
timed("od1")
check("... and so does a visit after the few minutes", len(reads) == 3)

fresh_start()
out, dt = timed("od-never-read")
check("down, and never read before: the error, as before (nothing to show)", "error" in out and out.get("chairs") == [])

print("--- Open Dental slow")
fresh_start()
mode["m"] = "slow"
release.clear()
out, dt = timed("od1")
check("slow: the page waits only a moment (WAIT), not for Open Dental", dt < booking.WAIT + 0.5)
check("... and shows the saved list with a note", out.get("chairs") == GOOD["chairs"]
      and "slow to answer" in (out.get("note") or ""))
out2, dt2 = timed("od1")
check("a second visit while it's still reading doesn't start another read", len(reads) == 1)
release.set()
for _ in range(50):
    if booking._chair_cache.get("od1") and "error" not in booking._chair_cache["od1"][1]:
        break
    time.sleep(0.05)
out, dt = timed("od1")
check("when the slow read finishes, the next visit gets the fresh list at once", out.get("chairs") == GOOD["chairs"]
      and "note" not in out and dt < 0.1 and len(reads) == 1)

fresh_start()
release.clear()
out, dt = timed("od-new")
check("slow, and never read before: a short 'still reading' message, not a long wait",
      dt < booking.WAIT + 0.5 and "slow to answer" in (out.get("error") or ""))
release.set()

print("--- the page")
app_src = open(os.path.join(HERE, "dashboard", "app.py"), encoding="utf-8").read()
body = open(os.path.join(HERE, "dashboard", "templates", "_booking_body.html"), encoding="utf-8").read()
check("the booking page passes the note to the page", 'chairs_note=ch.get("note")' in app_src)
check("... which shows it, with Try again", "{% if chairs_note %}" in body and "refresh=1" in body.split("{% if chairs_note %}")[1][:400])

print()
print("all passed" if not failed else f"{failed} FAILED")
raise SystemExit(1 if failed else 0)

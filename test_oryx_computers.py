"""Several computers of an Oryx clinic (Patrice, Dec 30): one is in charge, the others idle; when something happens to it the next one
takes over; when the first comes back it stays idle.   python test_oryx_computers.py"""
import json
import os
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.chdir(tempfile.mkdtemp())
import config  # noqa: E402

config.PMS, config.AGENT_TOKEN, config.ORYX_PIPELINE = "oryx", "TOKEN", True
from pms.opendental import relay  # noqa: E402
from pms.oryx.computers import Computers  # noqa: E402

failed = 0


def check(name, ok, more=""):
    global failed
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"   {more}"))
    failed += 0 if ok else 1


print("--- who is in charge")
T = [1000.0]
new = lambda: Computers("charge.json", now=lambda: T[0])
c = new()
check("nobody yet", c.turn() == "")
c.seen("a", "FRONT", "0.7.9", "box"); check("the first computer, even while it needs a sign-in", c.turn() == "a")
c.seen("b", "OFFICE", "0.7.9", "in"); check("another one is signed in to Oryx: it takes over", c.turn() == "b")
c.seen("a", "FRONT", "0.7.9", "in"); c.seen("c", "ROOM 3", "0.7.9", "in"); check("the others are signed in too: they stay idle", c.turn() == "b")
T[0] += 10; c.seen("a", "FRONT", "0.7.9", "in"); c.seen("c", "ROOM 3", "0.7.9", "in"); check("not heard for 10 seconds: still in charge", c.turn() == "b")
T[0] += 6; check("not heard for 16 seconds: the next one takes over", c.turn() == "c")
T[0] += 14; check("... which was only calling every 20 seconds until now: it gets its 15 seconds too", c.turn() == "c")
c.seen("c", "ROOM 3", "0.7.9", "in"); c.seen("a", "FRONT", "0.7.9", "in")
c.seen("b", "OFFICE", "0.7.9", "in"); check("the first one is back: it stays idle, no going back and forth", c.turn() == "c")
c.seen("c", "ROOM 3", "0.7.9", "out"); check("signed out of Oryx: the next one at once", c.turn() == "a")
c.seen("c", "ROOM 3", "0.7.9", "in"); check("... and it stays there", c.turn() == "a")
for w in "abc":
    c.seen(w, w, "0.7.9", "nobody")
check("nobody can read: whoever has it keeps it (it says why)", c.turn() == "a")
T[0] += 100; c.seen("b", "OFFICE", "0.7.9", "box"); check("only one is on: that one", c.turn() == "b")
T[0] += 100; check("all are off: nothing changes", c.turn() == "b")
rows = c.rows()
check("the list: who, in charge or not, on or not, Oryx", [(r["name"], r["charge"], r["on"]) for r in rows] == [("FRONT", False, False), ("OFFICE", True, False), ("ROOM 3", False, False)]
      or [(r["name"], r["charge"], r["on"]) for r in rows] == [("a", False, False), ("OFFICE", True, False), ("c", False, False)], rows)

print("--- the server restarts")
for w, n in (("a", "FRONT"), ("b", "OFFICE"), ("c", "ROOM 3")):
    c.seen(w, n, "0.7.9", "in")
check("(b is in charge)", c.turn() == "b")
d = new(); d.seen("a", "FRONT", "0.7.9", "in")
check("another one calls first: the one that was in charge gets a moment to call", d.turn() == "b")
d.seen("b", "OFFICE", "0.7.9", "in"); check("... and goes on", d.turn() == "b")
e = new(); T[0] += 50; e.seen("a", "FRONT", "0.7.9", "in"); check("... it doesn't call: the next one", e.turn() in ("a", "c") and e.turn() == "a")
check("a computer that is off is still listed after a restart", [r["name"] for r in e.rows()] == ["FRONT", "OFFICE", "ROOM 3"], e.rows())
T[0] += 40 * 86400; e.seen("a", "FRONT", "0.7.9", "in"); check("one not heard for a month leaves the list", [r["name"] for r in e.rows()] == ["FRONT"], e.rows())
open("charge.json", "w").write("{broken"); check("a broken file doesn't matter", new().turn() == "")

print("--- one computer under two numbers: the setup calls with its own, then the installed program (Patrice's PC, Dec 30)")
os.path.exists("charge.json") and os.remove("charge.json")
g = new(); g.seen("setup", "FRONT", "0.7.10", "in"); g.turn()
g.seen("installed", "FRONT", "0.7.10", "in"); g.turn()
check("both just called: nothing is thrown away yet", len(g.rows()) == 2)
for _ in range(12):
    T[0] += 5; g.seen("installed", "FRONT", "0.7.10", "in"); g.turn()
check("a minute later it's one computer, in charge", [(r["name"], r["charge"], r["on"]) for r in g.rows()] == [("FRONT", True, True)], g.rows())
check("... also after a server restart", [r["name"] for r in new().rows()] == ["FRONT"], new().rows())
g.seen("x", "OFFICE", "0.7.10", "in"); T[0] += 100; g.seen("installed", "FRONT", "0.7.10", "in"); g.turn()
check("a computer with another name that is off stays listed", [r["name"] for r in g.rows()] == ["FRONT", "OFFICE"], g.rows())
g.seen("y", "OFFICE", "0.7.10", "in"); g.seen("x", "OFFICE", "0.7.10", "in"); T[0] += 5; g.seen("y", "OFFICE", "0.7.10", "in")
check("two that are both on with the same name are two", len(g.rows()) == 3, g.rows())
g.seen("n1", "", "0.7.10", "in"); T[0] += 100; g.seen("n2", "", "0.7.10", "in")
check("without a name nothing is taken for the same", len([r for r in g.rows() if not r["name"]]) == 2)

os.remove("charge.json"); g = new(); g.seen("z", "OFFICE", "0.7.10", "box"); g.seen("setup", "FRONT", "0.7.10", "in"); g.turn()
T[0] += 16; g.seen("z", "OFFICE", "0.7.10", "in"); g.seen("installed", "FRONT", "0.7.10", "in")
check("the setup's number was in charge and went silent: the next in line takes over, as always", g.turn() == "installed", g.turn())

print("--- through the real connection: two computers, one Oryx")
relay._reset_for_tests()
from agent.oryx_window import NotReady, OryxWindow  # noqa: E402
from pms.oryx.window import OryxWindowClient  # noqa: E402
import clinic_time  # noqa: E402


class PC:
    """A clinic computer: the real program's part, polling like the real one."""
    def __init__(self, who):
        self.who, self.asked, self.on, self.state, self.hang = who, [], True, "in", False
        self.window = OryxWindow("abc.myoryx.ca", command=["none"])
        self.window.ask = self.ask
        threading.Thread(target=self.loop, daemon=True).start()

    def ask(self, q, wait=None):
        self.asked.append(q)
        if self.state != "in":
            raise NotReady("Oryx needs a sign-in on the clinic's computer")
        return "[]"

    def loop(self):
        while True:
            if not self.on:
                time.sleep(0.05)
                continue
            relay.seen("0.7.9", self.who, who=self.who, oryx=self.state)
            for j in relay.take_jobs(0.3, who=self.who):
                if self.on and not self.hang:
                    relay.give_results([self.window.answer(j)])


beats = []
relay.on_connect = lambda: beats.append(1)
one = PC("one"); time.sleep(0.2); two = PC("two"); time.sleep(0.5)
day = lambda: OryxWindowClient().get_appointments(str(clinic_time.today()), str(clinic_time.today()))
for _ in range(5):
    day()
check("only the one in charge is asked", len(one.asked) == 5 and two.asked == [], (len(one.asked), len(two.asked)))
n = len(beats); time.sleep(1.2)
check("two computers calling all the time: the dashboard's file isn't written each time", len(beats) == n, len(beats) - n)
st = relay.status()
check("the dashboard hears of both", [(r["name"], r["charge"], r["oryx"]) for r in st["computers"]] == [("one", True, "in"), ("two", False, "in")] and st["computer"] == "one" and st["online"], st)
relay.health({"oryx": "in", "disk_free_gb": 1}, who="two"); relay.health({"oryx": "in", "disk_free_gb": 50}, who="one")
check("the checks shown are those of the one in charge", relay.status()["health"]["disk_free_gb"] == 50)
one.state = "box"; time.sleep(0.6); day()
check("signed out there: the other one answers", len(two.asked) == 1 and relay.status()["computer"] == "two", (len(two.asked), relay.status()["computer"]))
one.state = "in"; time.sleep(0.6); day(); check("signed in again: it stays idle", len(two.asked) == 2 and relay.status()["computer"] == "two")

relay._computers().missing = 1.5
two.hang = True; got = []
th = threading.Thread(target=lambda: got.append(day())); th.start(); time.sleep(0.5); two.on = False       # it took the question, and then lost power
t0 = time.time(); th.join(20)
check("it takes a question and loses power: the next one answers that same question", got == [[]] and time.time() - t0 < 6 and relay.status()["computer"] == "one", (got, time.time() - t0))
relay._computers().missing = 15
two.hang, two.on = False, True; time.sleep(0.6)
n1 = len(one.asked)
def quiet():
    try:
        day()
    except Exception:
        pass


job = threading.Thread(target=quiet); one.hang = True; job.start(); time.sleep(0.5)
relay.program_started(who="two"); time.sleep(0.2)
check("the idle one restarts: the other's work goes on", job.is_alive())
relay.program_started(who="one"); job.join(5); check("the one in charge restarts: the caller hears it at once and asks again", not job.is_alive())
one.on = two.on = False; time.sleep(0.6)
relay._reset_for_tests(); relay.seen("0.7.9", "one", who="one", oryx="in"); relay.seen("0.7.9", "two", who="two", oryx="in")
took = {}


def poll(w):
    t = time.time(); relay.take_jobs(20, who=w); took[w] = time.time() - t


ps = [threading.Thread(target=poll, args=(w,), daemon=True) for w in ("one", "two")]
[x.start() for x in ps]; ps[0].join(9); time.sleep(0.5)
check("the one in charge calls every 5 seconds, an idle one is left waiting", 4 <= took.get("one", 0) <= 7 and "two" not in took, took)

print("--- Open Dental: one computer, as before")
config.PMS = "opendental"; config.OPENDENTAL_ROUTE = "agent"; relay._reset_for_tests()
relay.seen("0.7.9", "SERVER", who="x", oryx="")
got = []
threading.Thread(target=lambda: got.append(relay.Transport("https://api.opendental.com/api/v1").get("https://api.opendental.com/api/v1/appointments", timeout=5).status_code), daemon=True).start()
time.sleep(0.3); jobs = relay.take_jobs(1, who="anything")
relay.give_results([{"id": jobs[0]["id"], "status": 200, "text": "[]"}]); time.sleep(0.2)
check("whoever asks gets the work, no list of computers", got == [200] and "computers" not in relay.status(), relay.status())
print("ALL ORYX COMPUTERS TESTS PASSED" if not failed else f"{failed} FAILED")
sys.stdout.flush(); os._exit(1 if failed else 0)

"""The program's own moves never look like a cancellation (agent/own_moves.py, POST /agent/move).
To move an appointment, Open Dental's Unscheduled List is used for a few seconds. Meanwhile the change watcher keeps
quiet about that appointment and the server's reads show it as it was; then the server hears once, with the new time.
A move that stops halfway is not a cancellation either: it's a problem on the dashboard until the clinic fixes it.
No network, no Open Dental.   Run: python test_own_moves.py
"""
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "agent"))
TMP = tempfile.mkdtemp()
import requests  # noqa: E402
import profound_agent as pa  # noqa: E402
import own_moves  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


class Resp:
    def __init__(self, code, body=None):
        self.status_code, self._b, self.text = code, body, json.dumps(body)
        self.headers = {"Content-Type": "application/json"}

    def json(self):
        return self._b

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code), response=self)


DAY = str(datetime.now().date() + timedelta(days=5))


class World:
    def __init__(self):
        self.appts, self.events, self.moves = {}, [], []
        self.od_down = self.server_down = False
        self.move_answer = 200
        self.ticks = 0
        for n, op in ((1, 11), (2, 12)):
            self.set(n, PatNum=90, AptStatus="Scheduled", AptDateTime=DAY + " 09:00:00", Op=op, confirmed="Confirmed",
                     Note="private")

    def set(self, n, **kw):
        self.ticks += 1
        row = self.appts.setdefault(n, {"AptNum": n})
        row.update(kw, DateTStamp=pa.stamp(datetime.now() + timedelta(seconds=self.ticks)))

    def request(self, method, url, params=None, json=None, headers=None, timeout=None):
        if url.startswith("http://127.0.0.1:30223/api/v1"):
            if self.od_down:
                raise requests.ConnectionError("refused")
            path, params = url[len("http://127.0.0.1:30223/api/v1"):], params or {}
            if path == "/appointments":
                rows = [dict(r) for r in self.appts.values()]
                if params.get("DateTStamp"):
                    rows = [r for r in rows if r["DateTStamp"] > params["DateTStamp"]]
                return Resp(200, rows if not int(params.get("Offset", 0)) else [])
            if path.startswith("/appointments/"):
                n = int(path.rsplit("/", 1)[1])
                return Resp(200, dict(self.appts[n])) if n in self.appts else Resp(404, {})
            if path == "/patients/90":
                return Resp(200, {"PatNum": 90, "FName": "test", "LName": "lewis"})
            return Resp(400, {})
        if self.server_down:
            raise requests.ConnectionError("server down")
        if url.endswith("/agent/move"):
            if self.move_answer == 200:
                self.moves.append(json)
            return Resp(self.move_answer, {})
        if "/opendental" in url:
            self.events.append((url.rsplit("/c/demo", 1)[1], [x["AptNum"] for x in json]))
            return Resp(200, {})
        return Resp(404, {})

    def get(self, url, **kw):
        return self.request("GET", url, **kw)

    def post(self, url, **kw):
        return self.request("POST", url, **kw)

    def told(self, n, deleted=False):
        return sum(1 for p, nums in self.events if n in nums and p.endswith("deleted") == deleted)


class FromWorld:
    """The database reader (od_db.Reader), answered by the stand-in Open Dental above."""
    def __init__(self, world):
        self.w = world

    def answer(self, method, path, params=None, body=None):
        r = self.w.request(method, "http://127.0.0.1:30223/api/v1" + path, params=params or {}, json=body, headers={"Authorization": "ODFHIR DEV/CUST"})
        return r.status_code, r.json()

    def now(self):
        return pa.stamp(datetime.now())

    def _all(self, **params):
        rows, page = [], [1]
        while page:
            page = self.answer("GET", "/appointments", dict(params, Offset=len(rows)))[1]
            rows += page
        return rows

    def changed_since(self, since):
        return [(r["AptNum"], r["DateTStamp"]) for r in self._all(DateTStamp=since)], self.now()

    def window(self, a, b):
        return {r["AptNum"] for r in self._all(dateStart=a, dateEnd=b)}

    def exists(self, n):
        return self.answer("GET", f"/appointments/{n}")[0] == 200

    def operatories(self, p):
        return self.answer("GET", "/operatories")[1]

    def grants(self):
        return ["GRANT SELECT ON `opendental`.* TO `profound_ro`@`localhost`"]


CFG = dict(pa.DEFAULTS, server="https://srv.test", clinic="demo", agent_token="TOK", developer_key="DEV",
           customer_key="CUST", _path="test")
count = [0]


def new(w=None, path=None):
    count[0] += 1
    w = w or World()
    a = pa.Agent(dict(CFG), http=w)
    a.reader = FromWorld(w)
    a.moves = own_moves.OwnMoves(path or os.path.join(TMP, f"m{count[0]}.json"))
    a.changed_since()                         # what was there at the start isn't news
    return w, a


def read(a, path, params=None):
    return json.loads(a.run_job({"id": "1", "method": "GET", "path": path, "params": params or {}, "timeout": 5})["text"])


TO = DAY + " 11:00:00"


def finish(w):
    w.set(1, AptStatus="Scheduled", AptDateTime=TO, Op=12, confirmed="Unconfirmed")


print("--- 1. a move that works")
w, a = new()
seen = {}


def mover():
    w.set(1, AptStatus="UnschedList", Op=0)
    a.watch_once()
    seen["events_middle"] = w.told(1)
    seen["one"], seen["list"] = read(a, "/appointments/1"), read(a, "/appointments")
    w.set(2, Note="changed by the front desk")
    a.watch_once()
    seen["other"] = w.told(2)
    finish(w)
    a.watch_once()
    seen["events_before_end"] = w.told(1)
    seen["late"] = read(a, "/appointments/1")
    w.set(1, confirmed="Confirmed")
    return "moved"


check("the move's own answer comes back", a.run_move(1, TO, mover) == "moved")
check("on the Unscheduled List: the server hears nothing", seen["events_middle"] == 0)
check("a read meanwhile shows it scheduled, at its old time and chair",
      (seen["one"]["AptStatus"], seen["one"]["AptDateTime"], seen["one"]["Op"]) == ("Scheduled", DAY + " 09:00:00", 11))
check("a list read too, and the other appointment is untouched",
      [(r["AptStatus"], r["Op"]) for r in seen["list"]] == [("Scheduled", 11), ("Scheduled", 12)])
check("another appointment changed meanwhile is told at once", seen["other"] == 1)
check("already on its new time but not finished (status being put back): still quiet, still as it was",
      seen["events_before_end"] == 0 and seen["late"]["confirmed"] == "Confirmed" and seen["late"]["Op"] == 11)
a.watch_once()
check("finished: the server is told once", w.told(1) == 1)
check("and reads its real new time", read(a, "/appointments/1")["AptDateTime"] == TO)
a.watch_once()
check("nothing more, and no problem reported", w.told(1) == 1 and w.moves == [])

print("--- 2. a move that stops halfway")
path = os.path.join(TMP, "half.json")
w, a = new(path=path)


def half():
    w.set(1, AptStatus="UnschedList", Op=0)
    raise RuntimeError("Open Dental closed")


try:
    a.run_move(1, TO, half)
    check("the failure reaches the caller", False)
except RuntimeError:
    check("the failure reaches the caller", True)
w.server_down = True
a.watch_once()
w.server_down = False
a.watch_once()
a.watch_once()
check("no cancellation is told", w.told(1) == 0)
check("the problem is told once, also when the server was out of reach first",
      len(w.moves) == 1 and w.moves[0]["state"] == "stuck")
m = (w.moves or [{}])[0]
check("with the appointment, both times and the patient", m.get("apt") == 1 and m.get("from") == DAY + " 09:00:00"
      and m.get("to") == TO and m.get("patient") == {"pat_num": 90, "name": "test lewis"})
check("the file on disk holds no patient name and no note", "lewis" not in open(path).read()
      and "private" not in open(path).read())
w2, b = new(w, path)
b.watch_once()
check("the program restarted: still quiet, not told twice", w.told(1) == 0 and len(w.moves) == 1)
finish(w)
b.watch_once()
b.watch_once()
check("the clinic puts it on the schedule: told as a change, the problem goes away",
      w.told(1) == 1 and [x["state"] for x in w.moves] == ["stuck", "done"])

print("--- 3. the clinic really cancels or deletes it after a half move")
w, a = new()
try:
    a.run_move(1, TO, half)
except RuntimeError:
    pass
a.watch_once()
w.set(1, AptStatus="Broken")
check("what the clinic does to it is real in a read at once", read(a, "/appointments/1")["AptStatus"] == "Broken")
a.watch_once()
check("broken by the clinic: a real cancellation, told", w.told(1) == 1 and read(a, "/appointments/1")["AptStatus"] == "Broken")
w, a = new()
try:
    a.run_move(1, TO, half)
except RuntimeError:
    pass
a.watch_once()
del w.appts[1]
a.watch_once()
check("deleted by the clinic: told as deleted, the problem goes away",
      w.told(1, deleted=True) == 1 and w.moves[-1]["state"] == "done")

print("--- 4. nothing had changed yet, a lost program, no database")
w, a = new()


def nothing():
    raise RuntimeError("Select Patient didn't open")


try:
    a.run_move(1, TO, nothing)
except RuntimeError:
    pass
a.watch_once()
check("stopped before anything changed: no problem reported, nothing held", w.moves == [] and not a.moves.held(1))
path = os.path.join(TMP, "lost.json")
w, a = new(path=path)
a.moves.begin(1, w.appts[1], TO)              # the computer lost power in the middle
w.set(1, AptStatus="UnschedList", Op=0)
w2, b = new(w, path)
b.watch_once()
check("power lost in the middle: found at the next start, a problem, not a cancellation",
      w.told(1) == 0 and [x["state"] for x in w.moves] == ["stuck"])
w, a = new()


def then_down():
    w.set(1, AptStatus="UnschedList", Op=0)
    w.od_down = True


a.run_move(1, TO, then_down)
a.watch_once()
check("Open Dental can't be read after the move: held, nothing guessed", a.moves.held(1) and w.told(1) == 0 and not w.moves)
w.od_down = False
finish(w)
a.watch_once()
a.watch_once()
check("readable again: told", w.told(1) == 1 and not a.moves.held(1))
w, a = new()
w.od_down = True
ran = []
try:
    a.run_move(1, TO, lambda: ran.append(1))
except Exception:
    pass
check("the appointment can't be read before the move: the move isn't started", not ran and not a.moves.held(1))
w, a = new()


def twice():
    try:
        a.run_move(1, TO, lambda: ran.append(2))
    except Exception:
        pass


a.run_move(1, TO, twice)
check("two moves of one appointment never run together", 2 not in ran)
w, a = new()
w.set(1, AptStatus="UnschedList", Op=0)
a.watch_once()
check("the front desk sends one to the Unscheduled List: a cancellation as today", w.told(1) == 1
      and read(a, "/appointments/1")["AptStatus"] == "UnschedList")
w, a = new()
try:
    a.run_move(1, TO, half)
except RuntimeError:
    pass
w.move_answer = 404
a.watch_once()
check("an older server without this address: no endless retries", a.moves.untold() == [])

print("--- 5. the server: the Problems screen")
os.chdir(TMP)
import config  # noqa: E402
config.AGENT_TOKEN = "T"
import webhook_server as ws  # noqa: E402
import problems  # noqa: E402
c = ws.app.test_client()
H = {"X-Agent-Token": "T"}
body = {"state": "stuck", "apt": 1, "from": "2027-01-13 09:00:00", "to": "2027-01-13 11:00:00",
        "patient": {"pat_num": 90, "name": "test lewis"}}
check("needs the program's key", c.post("/agent/move", json=body).status_code == 401)
check("a stuck move is accepted", c.post("/agent/move", json=body, headers=H).status_code == 200)
e = problems._load().get("move_stuck:1") or {}
check("one problem, in plain words, with both times", e.get("kind") == "move_stuck"
      and "Jan 13, 9:00 AM" in e.get("text", "") and "Jan 13, 11:00 AM" in e.get("text", ""))
check("the patient's name is kept apart from the text", e.get("patient", {}).get("name") == "test lewis"
      and "lewis" not in e.get("text", ""))
check("nonsense is refused", c.post("/agent/move", json={"state": "x", "apt": 1}, headers=H).status_code == 400
      and c.post("/agent/move", json={"state": "stuck", "apt": "abc"}, headers=H).status_code == 400)
c.post("/agent/move", json={"state": "done", "apt": 1}, headers=H)
check("fixed: the problem goes away", "move_stuck:1" not in problems._load())
from dashboard import clinics  # noqa: E402
check("the dashboard knows it: a name, what to do, red", "move_stuck" in clinics.PROBLEM_KINDS
      and "Unscheduled List" in __import__("problem_help").explain(e)["todo"] and "11:00 AM" in __import__("problem_help").explain(e)["what"]
      and clinics.PROBLEM_SEVERITY.get("move_stuck") == "red" and "move_stuck" in problems.KINDS)

print("\nALL OWN-MOVE TESTS PASSED" if not failed else f"\n{failed} FAILED")
sys.exit(1 if failed else 0)

"""The Profound Agent program (agent/profound_agent.py), the part installed on the clinic's computer.
A stand-in Open Dental API Service and a stand-in Profound server (no network).   Run: python test_agent_program.py
"""
import json
import os
import sys
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "agent"))
import requests  # noqa: E402
import profound_agent as pa  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


class Resp:
    def __init__(self, code, body=None, text=None, headers=None):
        self.status_code = code
        self._b = body
        self.text = text if text is not None else json.dumps(body)
        self.headers = headers or {"Content-Type": "application/json"}

    def json(self):
        return self._b

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code), response=self)


class World:
    """Open Dental at http://127.0.0.1:30223/api/v1 and the server at https://srv.test/c/demo."""

    def __init__(self):
        self.appts = {}          # AptNum -> row
        self.calls = []
        self.events = []         # what the server received: (path, headers, body)
        self.results = []
        self.jobs = []
        self.od_down = False
        self.server_down = False
        self.page_limit = 100

    def touch(self, n, minutes_ago=0, day=0):
        ts = pa.stamp(datetime.now() - timedelta(minutes=minutes_ago))
        self.appts[n] = {"AptNum": n, "DateTStamp": ts, "AptDateTime": str(datetime.now().date() +
                                                                          timedelta(days=day)) + " 09:00:00"}

    def request(self, method, url, params=None, json=None, headers=None, timeout=None):
        self.calls.append((method, url, params, json, headers))
        if url.startswith("http://127.0.0.1:30223/api/v1"):
            if self.od_down:
                raise requests.ConnectionError("refused")
            if headers.get("Authorization") != "ODFHIR DEV/CUST":
                return Resp(401, {"message": "bad key"})
            path = url[len("http://127.0.0.1:30223/api/v1"):]
            if path == "/operatories":
                return Resp(200, [{"OperatoryNum": 1}, {"OperatoryNum": 2}])
            if path == "/appointments" and method == "GET":
                rows = sorted(self.appts.values(), key=lambda r: r["AptNum"])
                if params.get("DateTStamp"):
                    rows = [r for r in rows if r["DateTStamp"] > params["DateTStamp"]]
                if params.get("dateStart"):
                    rows = [r for r in rows if params["dateStart"] <= r["AptDateTime"][:10] <= params["dateEnd"]]
                off = int(params.get("Offset", 0))
                return Resp(200, rows[off:off + self.page_limit])
            if path.startswith("/appointments/") and method == "GET":
                n = int(path.rsplit("/", 1)[1])
                return Resp(200, self.appts[n]) if n in self.appts else Resp(404, {"message": "not found"})
            if path == "/appointments" and method == "POST":
                n = 1000 + len(self.appts)
                self.appts[n] = dict(json, AptNum=n, DateTStamp=pa.stamp(datetime.now()))
                return Resp(201, self.appts[n])
            return Resp(400, {"message": "unknown"})
        if url.startswith("https://srv.test/c/demo"):
            if self.server_down:
                raise requests.ConnectionError("server down")
            path = url[len("https://srv.test/c/demo"):]
            if headers.get("X-Agent-Token") not in (None, "TOK") and path.startswith("/agent"):
                return Resp(401, {"error": "unauthorized"})
            if path == "/agent/jobs":
                jobs, self.jobs = self.jobs, []
                return Resp(200, {"jobs": jobs})
            if path == "/agent/results":
                self.results += json["results"]
                return Resp(200, {"ok": True, "matched": 1})
            if path == "/agent/hello":
                return Resp(200, {"ok": True, "clinic": "demo", "route": "agent"})
            if path.startswith("/opendental"):
                self.events.append((path, headers, json))
                return Resp(200, {"ok": True})
        return Resp(404, {})

    def get(self, url, **kw):
        return self.request("GET", url, **kw)

    def post(self, url, **kw):
        return self.request("POST", url, **kw)


CFG = dict(pa.DEFAULTS, server="https://srv.test", clinic="demo", agent_token="TOK", developer_key="DEV",
           customer_key="CUST", _path="test")


def new():
    w = World()
    return w, pa.Agent(dict(CFG), http=w)


print("--- 1. running the server's requests on Open Dental's API Service here")
w, a = new()
res = a.run_job({"id": "1", "method": "POST", "path": "/appointments", "params": {},
                 "json": {"PatNum": 4, "Op": 2}, "timeout": 30})
check("a booking reaches the local API Service with the clinic's keys",
      res["status"] == 201 and json.loads(res["text"])["PatNum"] == 4 and
      w.calls[-1][1] == "http://127.0.0.1:30223/api/v1/appointments" and
      w.calls[-1][4]["Authorization"] == "ODFHIR DEV/CUST")
res = a.run_job({"id": "2", "method": "GET", "path": "/appointments/55", "params": {}, "json": None, "timeout": 30})
check("Open Dental's 404 is handed back as a 404 (not an error)", res["status"] == 404 and "error" not in res)
w.od_down = True
res = a.run_job({"id": "3", "method": "GET", "path": "/operatories", "params": {}, "json": None, "timeout": 30})
check("API Service not running -> a plain error for the server (no crash)", "API Service" in res.get("error", ""))
w.od_down = False

print("--- 2. taking jobs from the server and answering")
w, a = new()
w.jobs = [{"id": "7", "method": "GET", "path": "/operatories", "params": {}, "json": None, "timeout": 30}]
n = a.jobs_once(wait=0)
a.pool.shutdown(wait=True)
check("one job taken and its answer posted back", n == 1 and len(w.results) == 1 and w.results[0]["id"] == "7"
      and w.results[0]["status"] == 200)
check("the agent sends its token, version and computer name",
      any(c[4] and c[4].get("X-Agent-Token") == "TOK" and c[4].get("X-Agent-Version") == pa.VERSION
          for c in w.calls))
w2, a2 = new()
a2.agent_headers["X-Agent-Token"] = "WRONG"
try:
    a2.jobs_once(wait=0)
    check("a refused token is reported", False)
except PermissionError as e:
    check("a refused token is reported", "agent token" in str(e))

print("--- 3. telling the server what changed")
w, a = new()
w.touch(1, minutes_ago=60)        # old: not new since the agent started
w.touch(2, minutes_ago=1)
w.touch(3, minutes_ago=0)
fresh = a.changed_since()
check("first look: only appointments changed in the last few minutes", sorted(fresh) == [2, 3])
check("asked Open Dental with DateTStamp", any((c[2] or {}).get("DateTStamp") for c in w.calls))
check("nothing new -> nothing sent again", a.changed_since() == [])
w.touch(2, minutes_ago=0)
w.appts[2]["DateTStamp"] = pa.stamp(datetime.now() + timedelta(seconds=5))
check("the same appointment changed again -> sent again", a.changed_since() == [2])
a.pending_changed.update([2, 3])
a.flush()
path, headers, body = w.events[-1]
check("sent to the server's Open Dental address like Open Dental's events",
      path == "/opendental" and body == [{"AptNum": 2}, {"AptNum": 3}] and
      headers["Authorization"] == "ODFHIR DEV/CUST" and headers["Event-Type"] == "AppointmentUpdated")
check("delivered -> nothing left to send", not a.pending_changed)

print("--- 4. many changes at once: every page of Open Dental's answer is read")
w, a = new()
w.page_limit = 100
for i in range(1, 251):
    w.touch(i, minutes_ago=0)
fresh = a.changed_since()
check("250 changes over 3 pages", len(fresh) == 250)
a.pending_changed.update(fresh)
a.flush()
check("sent in groups of at most 50", len(w.events) == 5 and all(len(e[2]) <= 50 for e in w.events))

print("--- 5. deleted appointments")
w, a = new()
for i, day in ((10, 0), (11, 1), (12, 2)):
    w.touch(i, minutes_ago=30, day=day)
gone, moved = a.deleted_since()
check("first scan only learns what's there", gone == [] and moved == [] and a.known == {10, 11, 12})
del w.appts[11]                               # deleted in Open Dental
w.appts[12]["AptDateTime"] = str(datetime.now().date() + timedelta(days=400)) + " 09:00:00"   # moved far away
gone, moved = a.deleted_since()
check("a deleted appointment is found (Open Dental says 404)", gone == [11])
check("one moved out of the window is a change, not a deletion", moved == [12])
a.pending_deleted.update(gone)
a.flush()
check("deletion sent to /opendental/deleted", w.events[-1][0] == "/opendental/deleted" and
      w.events[-1][2] == [{"AptNum": 11}] and w.events[-1][1]["Event-Type"] == "AppointmentDeleted")

print("--- 6. the server can't be reached: nothing is lost")
w, a = new()
w.server_down = True
a.pending_changed.update([5, 6])
a.flush()
check("kept for the next round", a.pending_changed == {5, 6})
w.server_down = False
a.flush()
check("sent once the server answers again", not a.pending_changed and w.events[-1][2] == [{"AptNum": 5}, {"AptNum": 6}])

print("--- 7. the check command")
import io  # noqa: E402
from contextlib import redirect_stdout  # noqa: E402
w, a = new()
buf = io.StringIO()
with redirect_stdout(buf):
    ok = pa.check(a)
out = buf.getvalue()
check("everything working -> OK lines and True", ok and "OK    Open Dental's API Service (port 30223) answers here (2 operatories)"
      in out and "the server knows this agent" in out)
w.od_down = True
buf = io.StringIO()
with redirect_stdout(buf):
    ok = pa.check(a)
check("API Service down -> says where to look", not ok and "Service Manager" in buf.getvalue())
check("the check never prints the keys", "DEV" not in buf.getvalue() + out and "CUST" not in buf.getvalue() + out
      and "TOK" not in buf.getvalue() + out)

print("--- 7b. the check: a slow first answer, and what to look at when nothing answers")
w, a = new()
slow = {"n": 0}
real_request = w.request


def first_slow(method, url, **kw):
    if url.endswith("/operatories") and slow["n"] == 0:
        slow["n"] += 1
        raise requests.ReadTimeout("slow")
    return real_request(method, url, **kw)
w.request = first_slow
buf = io.StringIO()
with redirect_stdout(buf):
    ok = pa.check(a)
out = buf.getvalue()
check("a slow first answer is tried once more, not a FAIL",
      ok and "slow to answer" in out and "OK    Open Dental's API Service (port 30223) answers here" in out)
w, a = new()
w.od_down = True
tmp_dir = os.path.join(HERE, "test_agent_tmp_service")
os.makedirs(tmp_dir, exist_ok=True)
saved = (pa.IS_WINDOWS, pa.API_SERVICE_DIR)
pa.IS_WINDOWS, pa.API_SERVICE_DIR = True, tmp_dir
buf = io.StringIO()
with redirect_stdout(buf):
    pa.check(a)
out = buf.getvalue()
check("API Service folder without OpenDentalWebConfig.xml -> says it's the cause and how to fix it",
      "FOUND THE CAUSE" in out and "Copy-Item" in out and "Restart-Service OpenDentalAPIService" in out)
open(os.path.join(tmp_dir, "OpenDentalWebConfig.xml"), "w").close()
buf = io.StringIO()
with redirect_stdout(buf):
    pa.check(a)
check("with the file there -> points to the service's log instead", "FOUND THE CAUSE" not in buf.getvalue()
      and "Logger" in buf.getvalue())
pa.IS_WINDOWS, pa.API_SERVICE_DIR = saved
import shutil  # noqa: E402
shutil.rmtree(tmp_dir, ignore_errors=True)
cfg = dict(CFG, opendental="http://localhost:30222/api/v1")
w = World()
w.request = lambda method, url, **kw: (_ for _ in ()).throw(requests.ConnectionError("refused"))
a = pa.Agent(cfg, http=w)
buf = io.StringIO()
with redirect_stdout(buf):
    pa.check(a)
out = buf.getvalue()
check("on the Local API (30222) -> says it needs Open Dental open, suggests 30223 and 127.0.0.1",
      "only while Open Dental is open" in out and "30223" in out and "127.0.0.1 instead of localhost" in out)

print("--- 8. settings")
tmp = os.path.join(HERE, "test_agent_tmp.json")
with open(tmp, "w") as f:
    json.dump({"server": "https://x", "clinic": "demo", "agent_token": "T", "developer_key": "D"}, f)
try:
    pa.load_config(tmp)
    check("a missing key is named", False)
except SystemExit as e:
    check("a missing key is named", "customer_key" in str(e))
with open(tmp, "w") as f:
    json.dump({"server": "https://x/", "clinic": "demo", "agent_token": "T", "developer_key": "D",
               "customer_key": "C", "watch_seconds": 10}, f)
cfg = pa.load_config(tmp)
os.remove(tmp)
check("defaults filled in, own values kept", cfg["opendental"] == "http://127.0.0.1:30223/api/v1" and
      cfg["watch_seconds"] == 10 and pa.Agent(cfg, http=World()).server == "https://x/c/demo")

print(f"\n{'AGENT PROGRAM TESTS PASSED' if not failed else f'{failed} FAILED'}")
sys.exit(1 if failed else 0)

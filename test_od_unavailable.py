"""Open Dental's short outages ("An unexpected error occurred...", "eConnector is not running") are retried later
and never shown as "Sync failed" on the dashboard. Real errors keep the normal retries.  Run: python test_od_unavailable.py

Found Nov 29 2026: appointment 224116 (Welland, Nov 24) gave up after 3 tries in 1 minute while Open Dental answered
400 "An unexpected error occurred while processing your request." for about 2 minutes; its next change synced fine.
"""
import json
import os
import queue
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import requests  # noqa: E402
import webhook_server as ws  # noqa: E402
import tempfile  # noqa: E402
os.chdir(tempfile.mkdtemp())      # its files (waiting_writes.json) go in a scratch folder

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


def http_error(status, body):
    r = requests.Response()
    r.status_code, r._content, r.url = status, body.encode(), "https://api.opendental.com/api/v1/appointments/224116"
    return requests.HTTPError(f"{status} Client Error: Bad Request for url: {r.url}", response=r)


timers, recorded, logged = [], [], []


class FakeTimer:
    def __init__(self, delay, fn, args=()):
        self.delay, self.args = delay, args

    def start(self):
        timers.append((self.delay, self.args))


ws.threading.Timer = FakeTimer
ws.problems.record = lambda *a, **k: recorded.append(a)
ws.log = logged.append
ws._connect = lambda: (object(), object())
current = {"err": None}


def guard(apt, od, ghl):
    raise current["err"]


ws.calendar_sync.od_overlap_guard = guard
q = queue.Queue()
threading.Thread(target=ws.worker, args=(q,), daemon=True).start()


def run(err, attempt):
    timers.clear(); recorded.clear(); logged.clear()
    current["err"] = err
    q.put(("od_apt", "224116", attempt))
    q.join()


OUTAGE = '"An unexpected error occurred while processing your request."'
ECONNECTOR = '"The office\'s eConnector is not running. Please contact the office to start their eConnector."'

print("--- 1. an Open Dental outage: tried again after 2, 5 and 15 minutes")
for attempt, delay in ((1, 120), (2, 300), (3, 900)):
    run(http_error(400, OUTAGE), attempt)
    check(f"attempt {attempt}: again in {delay // 60} min", timers == [(delay, ("od_apt", "224116", attempt + 1))])
    check(f"attempt {attempt}: nothing on the dashboard", recorded == [])
check("the log says Open Dental isn't answering", any("isn't answering" in l for l in logged))
run(http_error(400, OUTAGE), 4)
check("after the last try: no more tries", timers == [])
check("after the last try: still nothing on the dashboard", recorded == [])
check("after the last try: the log says it's left for the catch-up", any("catch-up" in l for l in logged))

print("--- 2. the eConnector being off counts as an outage too (any status)")
run(http_error(500, ECONNECTOR), 1)
check("again in 2 min, nothing on the dashboard", timers == [(120, ("od_apt", "224116", 2))] and recorded == [])

print("--- 3. a real error keeps today's behaviour")
run(http_error(400, '"AptNum is invalid."'), 1)
check("retried in 30 s", timers == [(30, ("od_apt", "224116", 2))] and recorded == [])
run(http_error(400, '"AptNum is invalid."'), 3)
check("after 3 tries: given up and shown on the dashboard", timers == [] and len(recorded) == 1
      and recorded[0][0] == "failed" and any("GAVE UP" in l for l in logged))
run(RuntimeError("boom"), 3)
check("an error that isn't from Open Dental: shown as before", len(recorded) == 1)
run(requests.HTTPError("400 Client Error", response=None), 3)
check("an Open Dental error without an answer: shown as before", len(recorded) == 1)

print("--- 4. Open Dental too slow to answer (Dec 1: Welland 221263, 224925 and Aroma 40211, 40766, 11:37-11:53,")
print("        \"api.opendental.com ... Read timed out. (read timeout=30)\") is an outage too")


def timeout(host, kind=requests.exceptions.ReadTimeout):
    return kind(f"HTTPSConnectionPool(host='{host}', port=443): Read timed out. (read timeout=30)")


run(timeout("api.opendental.com"), 1)
check("Open Dental timed out: again in 2 min, nothing on the dashboard",
      timers == [(120, ("od_apt", "224116", 2))] and recorded == [])
run(timeout("api.opendental.com"), 4)
check("Open Dental timed out on the last try: left for the catch-up, nothing on the dashboard",
      timers == [] and recorded == [] and any("catch-up" in l for l in logged))
run(timeout("api.opendental.com", requests.exceptions.ConnectionError), 1)
check("Open Dental couldn't be reached at all: an outage too", timers == [(120, ("od_apt", "224116", 2))] and recorded == [])
run(timeout("services.leadconnectorhq.com"), 1)
check("GHL timing out: the normal retry in 30 s (not Open Dental's outage)", timers == [(30, ("od_apt", "224116", 2))])
run(timeout("services.leadconnectorhq.com"), 3)
check("GHL timing out after 3 tries: shown on the dashboard as before", len(recorded) == 1)

print("--- 5. Dec 15: the clinic's API Service refusing (its key check with Open Dental's servers failed)")
REFUSED = '"API Service. Unable to process request."'
run(http_error(400, REFUSED), 1)
check("'Unable to process request' is an outage: again in 2 min, not 'Sync failed'",
      timers == [(120, ("od_apt", "224116", 2))] and recorded == [])

print("--- 6. Dec 15: a change made in GHL WAITS for Open Dental (a move, a cancellation, a confirmation)")
resolved, saved = [], {}
ws.problems.resolve = resolved.append
ws.problems._load = lambda: dict(saved)
ghl_job = {"err": None}


def ghl_event(key, ghl, od):
    if ghl_job["err"]:
        raise ghl_job["err"]


ws.calendar_sync.ghl_appointment_event = ghl_event


def run_ghl(err, attempt):
    timers.clear(); recorded.clear(); logged.clear(); resolved.clear()
    ghl_job["err"] = err
    q.put(("ghl_appt", "EV1", attempt))
    q.join()


run_ghl(http_error(400, REFUSED), 1)
check("first try: on the Problems screen as waiting, in plain words", len(recorded) == 1 and recorded[0][0] == "waiting"
      and "added automatically" in recorded[0][1])
check("...tried again in 2 min", timers == [(120, ("ghl_appt", "EV1", 2))])
saved["waiting:EV1"] = {"kind": "waiting"}          # a new online booking already has its own entry (name, phone)
run_ghl(http_error(400, REFUSED), 1)
check("an online booking's own entry (with the patient's name) is kept, not replaced", recorded == [])
run_ghl(http_error(400, REFUSED), 4)
check("after the 2, 5 and 15-minute tries: it keeps waiting, again every 15 minutes",
      timers == [(900, ("ghl_appt", "EV1", 5))] and any("waits" in l for l in logged))
run_ghl(http_error(400, REFUSED), 3 + ws.OD_WAIT_TRIES)
check("...for up to a day", timers == [(900, ("ghl_appt", "EV1", 4 + ws.OD_WAIT_TRIES))])
run_ghl(http_error(400, REFUSED), 4 + ws.OD_WAIT_TRIES)
check("...then left for the catch-up, still never 'Sync failed'", timers == [] and recorded == [])
run_ghl(None, 7)
check("Open Dental takes it: the waiting entry goes away (and a 'Sync failed' one, if it had got that far)",
      sorted(resolved) == ["failed:ghl_appt:EV1", "waiting:EV1"])
run_ghl(None, 1)
check("a change that never waited: no waiting entry to clear", resolved == ["failed:ghl_appt:EV1"])

print("--- 7. Dec 20: the clinic's computer is off: no timed retries; written the moment it's back")
off = {"v": True}
ws._waiting_writes.clear()
ws._computer_off = lambda: off["v"]
from pms.opendental import relay as _rl  # noqa: E402
OFF = _rl._fail("GET", "https://api.opendental.com/api/v1/appointments", "the agent didn't pick up the request")
saved.clear()
run_ghl(OFF, 1)
check("a booking / move made while the computer is off: waiting on Problems, and NO timer",
      timers == [] and recorded and recorded[0][0] == "waiting" and ("ghl_appt", "EV1") in ws._waiting_writes)
check("...kept on disk (a server restart doesn't lose it)", ["ghl_appt", "EV1"] in json.load(open(ws.WAITING_WRITES)))
put = []
real_enqueue = ws.enqueue
ws.enqueue = lambda kind, key, attempt=1: put.append((kind, key, attempt))
ws._back_at[0] = 0
n = ws.computer_back("started")
check("the computer says it's back: the waiting change is written at once, and the catch-up runs",
      n == 1 and ("ghl_appt", "EV1", ws.BACK_TRY) in put and ("catchup", "back", 1) in put)
put.clear()
check("...said twice (its message and its first request): done once", ws.computer_back("again") == 0 and put == [])
ws.enqueue = real_enqueue
off["v"] = False
run_ghl(None, ws.BACK_TRY)
check("written: the waiting entry goes away, and it's no longer kept", "waiting:EV1" in resolved
      and ("ghl_appt", "EV1") not in ws._waiting_writes and json.load(open(ws.WAITING_WRITES)) == [])
off["v"] = True
run_ghl(OFF, ws.BACK_TRY)
check("...if it still can't be written, it keeps waiting (no timer, no error)", timers == [] and recorded == []
      and ("ghl_appt", "EV1") in ws._waiting_writes)
ws._waiting_writes.clear()
ws._waiting_load()
check("after a server restart the waiting changes are known again", ("ghl_appt", "EV1") in ws._waiting_writes)
off["v"] = False
from pms.opendental import relay  # noqa: E402
calls = []
relay.on_back = lambda: calls.append(1)
relay._state["last_seen"] = __import__("time").time() - 600
relay.seen("0.5.4", "PC")
relay.seen("0.5.4", "PC")
check("the computer heard from again after being off (woke up, internet back): the same, once", calls == [1])
checked = []
ws.handlers.od_outage_check = lambda od: checked.append(1) or "down"
off["v"] = True
q.put(("payments", "timer", 1)); q.join()
check("the 15-minute check while the computer is off: skipped (no 'Open Dental isn't answering' email)", checked == [])
ws.pms_health.failed()
ws._back_at[0] = 0
ws.enqueue = lambda kind, key, attempt=1: None
ws.computer_back("started")
ws.enqueue = real_enqueue
check("...and the computer back clears any 'isn't answering' left over", ws.pms_health.down_since() is None)
off["v"] = False
c = ws.app.test_client()
ws.config.AGENT_TOKEN = "T"
check("the program's 'back' message needs its key", c.post("/agent/back", json={}).status_code == 401)
ws._back_at[0] = 0
ws.enqueue = lambda kind, key, attempt=1: put.append((kind, key, attempt))
r = c.post("/agent/back", json={"why": "started"}, headers={"X-Agent-Token": "T"})
ws.enqueue = real_enqueue
check("...with it: the waiting changes are written", r.status_code == 200 and r.get_json()["writing"] == 1)

if failed:
    print(f"{failed} failed")
    sys.exit(1)
print("all passed")

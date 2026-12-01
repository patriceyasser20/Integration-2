"""Open Dental's short outages ("An unexpected error occurred...", "eConnector is not running") are retried later
and never shown as "Sync failed" on the dashboard. Real errors keep the normal retries.  Run: python test_od_unavailable.py

Found Nov 29 2026: appointment 224116 (Welland, Nov 24) gave up after 3 tries in 1 minute while Open Dental answered
400 "An unexpected error occurred while processing your request." for about 2 minutes; its next change synced fine.
"""
import os
import queue
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import requests  # noqa: E402
import webhook_server as ws  # noqa: E402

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

if failed:
    print(f"{failed} failed")
    sys.exit(1)
print("all passed")

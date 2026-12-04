"""The booking form when Open Dental is slow or down (Dec 4, part 30):  python test_scheduler_od_slow.py
Found Dec 4: Aroma's form asked for times while Open Dental took over 30 s to answer (ReadTimeout): the request
crashed (500), the patient got no times and no clear message, and the server counted a crash.
Now: the times read in the last 10 minutes are still offered (every booking still checks Open Dental first); with
none, the patient is told plainly to try again in a minute or call the clinic (503). A booking never goes ahead on
times it couldn't check: it's refused, nothing is created."""
from datetime import date, timedelta

import requests

import scheduler

src = open(__import__("os").path.join(__import__("os").path.dirname(__import__("os").path.abspath(__file__)),
                                      "test_scheduler.py"), encoding="utf-8").read()
exec(src.split('print("--- 1. config')[0])   # fake Open Dental / GHL, the scheduler app (c), book(), BODY, DAY

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


real_get = od.get_appointments
state = {"down": None}


def get_appointments(**kw):
    if state["down"]:
        raise state["down"]
    return real_get(**kw)


od.get_appointments = get_appointments
TIMEOUT = requests.exceptions.ReadTimeout("HTTPSConnectionPool(host='api.opendental.com', port=443): Read timed out.")

print("--- nothing read before, Open Dental times out")
scheduler._busy_cache.clear()
state["down"] = TIMEOUT
r = c.get("/scheduler/availability?type=np-adult")
j = r.get_json(silent=True) or {}
check("no crash: 503 with a plain message for the patient (try again, or call the clinic)", r.status_code == 503
      and "call" in (j.get("error") or "").lower() and "try again" in (j.get("error") or "").lower()
      and "opendental" not in (j.get("error") or "").lower())

print("--- read a minute ago, then Open Dental times out")
state["down"] = None
scheduler._busy_cache.clear()
good = c.get("/scheduler/availability?type=np-adult").get_json()
for k in list(scheduler._busy_cache):
    t0, v = scheduler._busy_cache[k]
    scheduler._busy_cache[k] = (t0 - 60, v)               # a minute old: past the 20 s cache, so it reads again
state["down"] = TIMEOUT
r = c.get("/scheduler/availability?type=np-adult")
check("the times read a minute ago are still offered", r.status_code == 200 and r.get_json()["days"] == good["days"])
for k in list(scheduler._busy_cache):
    t0, v = scheduler._busy_cache[k]
    scheduler._busy_cache[k] = (t0 - 11 * 60, v)          # 11 minutes old: too old to offer
r = c.get("/scheduler/availability?type=np-adult")
check("... but not after 10 minutes: the plain message instead", r.status_code == 503)

print("--- booking while Open Dental times out")
n = len(ghl.created)
r = book(time="10:00")
j = r.get_json(silent=True) or {}
check("refused with a plain message (503), nothing booked", r.status_code == 503 and len(ghl.created) == n
      and "call" in (j.get("error") or "").lower())
state["down"] = ConnectionError("Open Dental unreachable")
r = c.post("/scheduler/book_many", json={"appointments": [dict(BODY, time="10:00")]})
check("several patients at once: the same (503), nothing booked", r.status_code == 503 and len(ghl.created) == n)

print("--- Open Dental back")
state["down"] = None
r = book(time="10:00")
check("booking works again", r.status_code == 200 and len(ghl.created) == n + 1)
scheduler._busy(date.fromisoformat(DAY), date.fromisoformat(DAY))   # that day read a moment ago...
assert (date.fromisoformat(DAY), date.fromisoformat(DAY)) in scheduler._busy_cache
state["down"] = TIMEOUT                                    # ...then Open Dental times out: a booking still won't use it
r = book(time="11:00")
check("a booking never uses times read earlier, even a moment ago: refused, nothing booked",
      r.status_code == 503 and len(ghl.created) == n + 1)

if failed:
    print(f"{failed} failed")
    raise SystemExit(1)
print("\nALL SLOW OPEN DENTAL TESTS PASSED")

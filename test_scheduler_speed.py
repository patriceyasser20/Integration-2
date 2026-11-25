"""Offline check: the booking form's first load is fast (no network).  Run: python test_scheduler_speed.py

1. The Saturdays whose hours come from Open Dental are read in ONE request (a date range, page by page), not one
   request per Saturday; an Open Dental too old for date ranges still works (one request per Saturday, as before).
2. Saturday hours that are more than 10 minutes old are still shown at once; fresh ones are read in the background.
3. warm_up() reads them ahead, so the first patient after a restart doesn't wait either.
4. The chairs (Open Dental) and the calendars (GHL) are read at the same time, not one after another.
5. Two forms opening at the same moment share one read instead of each doing its own.
"""
import threading
import time
from datetime import date, timedelta

import requests

import config
import scheduler

config.CALENDAR_MAP = [{"ghl_calendar_id": "NP", "op": 3}, {"ghl_calendar_id": "POST", "op": 2},
                       {"ghl_calendar_id": "ALL", "op": "*", "online": False}]
config.GHL_TIMEZONE = ""
config.GHL_TIMEZONE_OFFSET = "+00:00"
config.SCHEDULER_OD_SCHEDULE_DAYS = [5]
config.SCHEDULER_WINDOW_DAYS = 60


class R:
    def __init__(self, code, data):
        self.status_code, self._d = code, data

    def json(self):
        return self._d

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(response=self)


class OD:
    base_url, headers = "https://od.test", {}

    def __init__(self, delay=0.0):
        self.delay, self.calls, self.inflight, self.most = delay, 0, 0, 0
        self.lock = threading.Lock()

    def get_appointments(self, date_start=None, date_end=None, offset=0, op=None):
        with self.lock:
            self.calls += 1
            self.inflight += 1
            self.most = max(self.most, self.inflight)
        time.sleep(self.delay)
        with self.lock:
            self.inflight -= 1
        if offset:
            return []
        return [{"AptNum": 100 + int(op or 0), "AptDateTime": f"{date_start} 13:00:00", "Op": op, "Pattern": "X" * 12,
                 "AptStatus": "Scheduled"}]


class GHL:
    def __init__(self, od):
        self.od = od   # same counters: the test looks at how many reads run at the same time, whatever they read

    def get_calendar_events(self, cal, s, e):
        with self.od.lock:
            self.od.inflight += 1
            self.od.most = max(self.od.most, self.od.inflight)
        time.sleep(self.od.delay)
        with self.od.lock:
            self.od.inflight -= 1
        return []


today = scheduler._now().date()
sats = [today + timedelta(days=i) for i in range(61) if (today + timedelta(days=i)).weekday() == 5]
open_sat = sats[1]


def row(d, start="09:00:00", stop="14:00:00", prov="22"):
    return {"SchedDate": d.isoformat(), "StartTime": start, "StopTime": stop, "SchedType": "Provider", "ProvNum": prov}


asked = []


def range_get(url, headers=None, params=None, timeout=None):
    """An Open Dental that knows date ranges: every provider schedule of every day in the range, 100 a page."""
    asked.append(dict(params))
    assert "dateStart" in params and "dateEnd" in params, params
    start = date.fromisoformat(params["dateStart"])
    rows = [row(start + timedelta(days=i // 3), prov=str(i % 3)) for i in range(150)
            if (start + timedelta(days=i // 3)).weekday() < 5]        # 3 providers every weekday: more than a page
    rows = [r for r in rows if r["SchedDate"] <= params["dateEnd"] and r["SchedDate"] != open_sat.isoformat()]
    rows.append(row(open_sat))
    off = int(params.get("Offset", 0))
    return R(200, rows[off:off + 100])


def reset():
    scheduler._od_sched.update(at=0.0, days={}, failed_at=0.0)
    asked.clear()


print("--- 1. all the Saturdays in one go (page by page), not one request per Saturday")
od = OD()
scheduler._clients_cache.update(od=od, ghl=GHL(od))
scheduler.requests.get = range_get
reset()
assert scheduler._od_windows(open_sat) == [(9 * 60, 14 * 60)], scheduler._od_windows(open_sat)
assert scheduler._od_windows(sats[0]) == [], "a Saturday with nobody scheduled stays closed"
assert len(asked) <= 2, f"{len(asked)} requests for {len(sats)} Saturdays"
assert all(p["SchedType"] == "Provider" and "date" not in p for p in asked), asked
assert asked[0]["dateStart"] == sats[0].isoformat() and asked[0]["dateEnd"] == sats[-1].isoformat(), asked[0]

print("    ... an Open Dental too old for date ranges: one request per Saturday, as before")


def old_get(url, headers=None, params=None, timeout=None):
    asked.append(dict(params))
    if "dateStart" in params:
        return R(400, {"error": "unknown parameter"})
    return R(200, [row(open_sat)]) if params["date"] == open_sat.isoformat() else R(404, {})


scheduler.requests.get = old_get
reset()
assert scheduler._od_windows(open_sat) == [(9 * 60, 14 * 60)]
assert scheduler._od_windows(sats[0]) == []

print("--- 2. Saturday hours older than 10 minutes are shown at once; the new ones are read in the background")


def slow_get(url, headers=None, params=None, timeout=None):
    time.sleep(0.6)
    asked.append(dict(params))
    return R(200, [row(open_sat, stop="12:00:00")])


scheduler.requests.get = slow_get
reset()
scheduler._od_sched.update(at=time.time() - 700, days={open_sat.isoformat(): [(9 * 60, 14 * 60)]})
t = time.time()
assert scheduler._od_windows(open_sat) == [(9 * 60, 14 * 60)], "the old hours, right away"
assert time.time() - t < 0.3, f"the patient waited {time.time() - t:.1f} s"
for _ in range(40):
    if scheduler._od_sched["at"] > time.time() - 5:
        break
    time.sleep(0.05)
assert scheduler._od_windows(open_sat) == [(9 * 60, 12 * 60)], "the new hours once they arrive"
n = len(asked)
scheduler._od_windows(open_sat)
time.sleep(0.1)
assert len(asked) == n, "fresh again: not read again"

print("--- 3. warm_up() reads them ahead of the first patient")
scheduler.requests.get = range_get
reset()
scheduler.warm_up()
assert scheduler._od_sched["at"] > 0 and asked, "read at start"
n = len(asked)
assert scheduler._od_windows(open_sat) == [(9 * 60, 14 * 60)] and len(asked) == n, "the first patient doesn't wait"
config.SCHEDULER_OD_SCHEDULE_DAYS = []
reset()
scheduler.warm_up()
assert not asked, "a clinic without Open Dental Saturdays reads nothing"
config.SCHEDULER_OD_SCHEDULE_DAYS = [5]

print("--- 4. the chairs and the calendars are read at the same time")
od = OD(delay=0.3)
scheduler._clients_cache.update(od=od, ghl=GHL(od))
scheduler._busy_cache.clear()
first, last = today, today + timedelta(days=60)
t = time.time()
busy = scheduler._busy(first, last, fresh=True)
took = time.time() - t
assert od.most >= 2, f"only {od.most} read at a time"
assert took < 1.2, f"{took:.1f} s (one after another it is about 3 s)"
assert [s.hour for s, e in busy["NP"]] == [13] and [s.hour for s, e in busy["POST"]] == [13], busy
assert busy["ALL"] == [], "the catch-all calendar doesn't count the chairs that have their own entry"

print("--- 5. two forms opening at the same moment share one read")
od = OD(delay=0.3)
scheduler._clients_cache.update(od=od, ghl=GHL(od))
scheduler._busy_cache.clear()
got = []
threads = [threading.Thread(target=lambda: got.append(scheduler._busy(first, last))) for _ in range(3)]
for th in threads:
    th.start()
for th in threads:
    th.join()
one_read = 2       # 2 chairs, one page each
assert od.calls == one_read, f"{od.calls} Open Dental requests for 3 forms (one read is {one_read})"
assert got[0] is got[1] is got[2]
print("    ... a forced fresh read (the watcher) still reads again")
scheduler._busy(first, last, fresh=True)
assert od.calls == 2 * one_read

print("\nSCHEDULER SPEED TESTS PASSED")

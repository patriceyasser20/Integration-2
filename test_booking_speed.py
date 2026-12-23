"""Dec 23 (Patrice: "the form took 32 sec to be added in Open Dental, try to reduce it"): what an online booking waited for on
the server. No network.  Run: python test_booking_speed.py"""
import json
import os
import sys
import tempfile
import threading
import time
from datetime import timedelta

TMP = tempfile.mkdtemp()
import config  # noqa: E402
import handlers  # noqa: E402
import calendar_sync as cs  # noqa: E402
import scheduler  # noqa: E402
from flask import Flask  # noqa: E402
from fair_lock import FairRLock  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


handlers.log = cs.log = scheduler.log = lambda m: None
handlers.CONTACTS_FILE, handlers.MAP_FILE = os.path.join(TMP, "c.json"), os.path.join(TMP, "a.json")
cs.BLOCKS_FILE = os.path.join(TMP, "b.json")

print("--- 1. the lock: first come, first served")
check("the sync uses it", isinstance(handlers.LOCK, FairRLock))
go = threading.Event()


def big_check():
    for _ in range(30):
        with handlers.LOCK:
            go.set()
            time.sleep(0.05)


t = threading.Thread(target=big_check)
t.start()
go.wait()
a = time.time()
with handlers.LOCK:
    waited = time.time() - a
check(f"a booking during a check of 30 appointments goes in after the current one ({waited:.2f} s of 1.5)", waited < 0.3)
t.join()
k, count = FairRLock(), [0, 0]


def many():
    for _ in range(300):
        with k:
            with k:                                # taken twice by the same thread
                n = count[0]
                count[1] += 1
                if count[1] % 50 == 0:
                    time.sleep(0.001)
                count[0] = n + 1


ts = [threading.Thread(target=many) for _ in range(8)]
[x.start() for x in ts]
[x.join(20) for x in ts]
check("8 threads, 2400 turns: one at a time, none lost, none stuck", count[0] == 2400 and not any(x.is_alive() for x in ts))
line = []
with k:
    qs = [threading.Thread(target=lambda i=i: (k.acquire(), line.append(i), k.release())) for i in range(5)]
    for x in qs:
        x.start()
        time.sleep(0.05)
[x.join(5) for x in qs]
check("in the order they came", line == [0, 1, 2, 3, 4])
try:
    with k:
        raise ValueError
except ValueError:
    pass
got = []
x = threading.Thread(target=lambda: (k.acquire(), got.append(1), k.release()), daemon=True)
x.start()
x.join(2)
check("an error inside lets go of it", got == [1])
try:
    k.release()
    check("only its owner lets go", False)
except RuntimeError:
    check("only its owner lets go", True)

print("--- 2. the linked bookings are compared one at a time")
json.dump({"od": {}, "ghl": {f"E{i}": {"apt_num": i, "start": "2099-01-01 09:00:00", "end": "x"} for i in range(20)}}, open(cs.BLOCKS_FILE, "w"))
json.dump({}, open(handlers.MAP_FILE, "w"))
config.CALENDAR_MAP = [{"ghl_calendar_id": "C", "op": 1, "prov": 1}]
cs._events_for = lambda *a: []
seen, go2, real_event = [], threading.Event(), cs.ghl_appointment_event


def slow(eid, ghl, od):
    seen.append(eid)
    go2.set()
    time.sleep(0.05)


cs.ghl_appointment_event, cs._follow_od_change = slow, lambda *a: None
t = threading.Thread(target=cs.catch_up_ghl, args=(None, None))
t.start()
go2.wait()
with handlers.LOCK:
    at = len(seen)
t.join()
check(f"a booking gets its turn between them (after {at} of 20)", at <= 3)
check("all of them are still compared, once", sorted(seen) == sorted(f"E{i}" for i in range(20)))
cs.ghl_appointment_event = real_event

print("--- 3. the form tells the sync first; notes and fields come after, with the lock free")
order = []


class GHL:
    def __getattr__(self, name):
        raise AttributeError(name)

    def add_contact_note(self, cid, note):
        free = []
        x = threading.Thread(target=lambda: (handlers.LOCK.acquire(), free.append(1), handlers.LOCK.release()), daemon=True)
        x.start()
        x.join(1)
        order.append(("note", cid, bool(free)))
        if cid == "C-Bad":
            raise RuntimeError("GHL said no")

    def set_contact_fields(self, cid, values):
        order.append(("fields", cid))


day = scheduler._now().date() + timedelta(days=3)
app = Flask("t")
scheduler.init(app, lambda kind, key: order.append(("sync", key)))
scheduler._too_many = lambda *a: False
scheduler._not_set_up = lambda: False
scheduler._use_form = lambda *a: None
scheduler._type = lambda i: {"id": "exam", "name": "Exam", "minutes": 30}
scheduler._busy = lambda *a, **kw: {"CAL": []}
scheduler._candidates = lambda d, m, e, b: [scheduler.datetime.combine(d, scheduler.datetime.min.time()) + timedelta(hours=h) for h in range(24)]
scheduler._free_calendar = lambda *a: {"ghl_calendar_id": "CAL", "op": 1}
scheduler._clients = lambda: (None, GHL())
scheduler._contact = lambda ghl, f, info=None, **kw: info.update(foreign={"phone"} if f["first"] != "Two" else set()) or "C-" + f["first"]
scheduler._create_appointment = lambda ghl, cal, cid, *a: order.append(("booked", cid)) or "EV-" + cid
scheduler._norm_phone = lambda v: v
scheduler._oryx = lambda: False
scheduler._workflow_clinic = lambda: False
scheduler._family_in_background = lambda rows: None
scheduler._bcc_note = lambda *a, **kw: None
person = {"type": "exam", "date": day.isoformat(), "last_name": "Test", "email": "a@example.com", "phone": "4165550123",
          "gender": "Male", "birth_date": "1990-01-01"}
c = app.test_client()
r = c.post("/scheduler/book_many", json={"appointments": [dict(person, first_name="Bad", time="09:00"),
                                                         dict(person, first_name="Two", time="10:00", email="b@example.com", phone="4165550124")]})
if r.status_code != 200: print(r.status_code, r.get_data(as_text=True)[:300])
check("two people booked", r.status_code == 200 and [x["ok"] for x in r.get_json()["appointments"]] == [True, True])
names = [(o[0], o[1]) for o in order]
check("each is handed to the sync right after it's booked in GHL", names[:4] == [("booked", "C-Bad"), ("sync", "EV-C-Bad"), ("booked", "C-Two"), ("sync", "EV-C-Two")])
check("the notes and fields are all still written, also when one note fails", names[4:] == [("note", "C-Bad"), ("fields", "C-Bad"), ("note", "C-Two"), ("fields", "C-Two")])
check("...while the sync can already work", all(o[2] for o in order if o[0] == "note"))
order.clear()
r = c.post("/scheduler/book", json=dict(person, first_name="One", time="11:00"))
check("the single booking too", r.status_code == 200 and [o[0] for o in order] == ["booked", "sync", "note", "fields"])

saved = handlers.load_contacts()
check("a phone another contact has is kept for Open Dental (both ways of booking); one of their own isn't", all(
    saved[c_].get("typed") == t_ for c_, t_ in (("C-Bad", {"phone": "4165550123"}), ("C-One", {"phone": "4165550123"}), ("C-Two", {}))))

print("ALL BOOKING SPEED CHECKS PASSED" if not failed else f"{failed} failed")
sys.exit(1 if failed else 0)

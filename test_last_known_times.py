"""The clinic's computer is off (Dec 20: shut down = the clinic is closed): the booking form keeps offering the times
from the last schedule it sent, GHL's own calendar still counts, bookings go through and wait for Open Dental, and
nothing is read from Open Dental meanwhile. Run: python test_last_known_times.py"""
import os, tempfile
from datetime import date, datetime, timedelta
import requests
from flask import Flask
import config, handlers, calendar_sync as cs, scheduler

config.CALENDAR_MAP = [{"ghl_calendar_id": "CAL1", "op": 1, "prov": 1}, {"ghl_calendar_id": "CAL2", "op": 2, "prov": 2}]
config.GHL_TIMEZONE = ""
config.GHL_TIMEZONE_OFFSET = "+00:00"
config.SCHEDULER_CLINIC = {"name": "Demo Dental", "phone": "(416) 555-0100", "email": "hi@demo.ca"}
config.SCHEDULER_THANK_YOU_URL = "/thank-you"


class OD:
    def __init__(self): self.appts = {}
    def get_appointments(self, date_start=None, date_end=None, offset=0):
        return [a for a in self.appts.values() if date_start <= a["AptDateTime"][:10] <= date_end]


class GHL:
    def __init__(self): self.events, self.created, self.notes, self.contacts, self.refuse_dob = [], [], [], [], False
    def get_calendar_events(self, cal, s, e): return [x for x in self.events if x["calendarId"] == cal]
    dup_phone = None
    owners = {}   # email/phone -> (id, first, last) of contacts that already exist in GHL
    def find_contact_by_phone_or_email(self, phone=None, email=None):
        hit = self.owners.get(email) or self.owners.get(phone)
        return {"contact": {"id": hit[0], "firstName": hit[1], "lastName": hit[2]}} if hit else None
    def upsert_contact(self, first, last, phone, email, tags=None, extra=None):
        if phone and phone == self.dup_phone:   # GHL: "This location does not allow duplicated contacts."
            r = requests.Response(); r.status_code = 400
            r._content = b'{"message":"This location does not allow duplicated contacts.","meta":{"contactName":"Steven Shawn","contactId":"OLD1","matchingField":"phone"}}'
            raise requests.HTTPError(response=r)
        if extra and self.refuse_dob:
            r = requests.Response(); r.status_code = 422; raise requests.HTTPError(response=r)
        self.contacts.append((first, last, phone, email, tags, extra)); return {"contact": {"id": "C%d" % len(self.contacts)}}
    def create_calendar_appointment(self, cal, contact, s, e, title, user_id=None, notify=True):
        self.created.append((cal, contact, s, e, title)); eid = "EV%d" % len(self.created)
        self.events.append({"id": eid, "calendarId": cal, "startTime": s, "endTime": e, "appointmentStatus": "confirmed"}); return eid
    def add_contact_note(self, c, text): self.notes.append((c, text))


od, ghl, queued = OD(), GHL(), []
scheduler._clients_cache.update(od=od, ghl=ghl)
scheduler._workflow_clinic = lambda: False   # a clinic without the GHL workflow email (test_family_workflow.py: with it)
app = Flask(__name__); scheduler.init(app, lambda k, v: queued.append((k, v))); c = app.test_client()

d = date.today() + timedelta(days=10)
while d.weekday() != 2: d += timedelta(days=1)          # a Wednesday, at least 10 days out
sat = d + timedelta(days=3)
DAY, SAT = d.isoformat(), sat.isoformat()
BODY = {"type": "np-child", "date": DAY, "time": "09:00", "first_name": "Zed", "last_name": "Tester", "birth_date": "1990-04-02",
        "phone": "1 (416) 555-0199", "email": "Zed@Test.com", "gender": "Male", "notes": "Nervous about drills"}
def book(**kw): return c.post("/scheduler/book", json=dict(BODY, **kw))
def times(t="np-adult"): scheduler._busy_cache.clear(); return c.get(f"/scheduler/availability?type={t}").get_json()["days"]


import json, time  # noqa: E401
os.chdir(tempfile.mkdtemp())
from pms.opendental import relay  # noqa: E402
config.OPENDENTAL_ROUTE, config.AGENT_TOKEN = "agent", "T"
failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


def fresh_server():
    """A server restart: nothing in memory, only what's on disk."""
    scheduler._busy_cache.clear()
    scheduler._last.update(loaded=False, days={}, hours={})


reads = [0]
real_get = OD.get_appointments


def counted(self, *a, **k):
    reads[0] += 1
    return real_get(self, *a, **k)


OD.get_appointments = counted

print("--- 1. the computer is on: times read from Open Dental, and kept")
relay.seen("0.4.3", "FRONT-PC")
od.appts[1] = {"AptNum": 1, "AptDateTime": f"{DAY} 09:00:00", "Op": 1, "Pattern": "X" * 6, "AptStatus": "Scheduled",
               "PatNum": 77, "ProcDescript": "secret"}
od.appts[2] = {"AptNum": 2, "AptDateTime": f"{DAY} 09:00:00", "Op": 2, "Pattern": "X" * 6, "AptStatus": "Scheduled"}
on = times()
check("Open Dental's 9:00 visits are taken", "09:00" not in on[DAY] and "10:00" in on[DAY])
kept = json.load(open(scheduler.LAST_FILE))
check("...the schedule is kept on disk", DAY in kept["days"] and len(kept["days"][DAY]) == 2)
check("...without patient details (only what says a time is taken)",
      "PatNum" not in json.dumps(kept) and "secret" not in json.dumps(kept))

print("--- 2. the computer is switched off (the clinic closes); a server restart overnight")
relay._state["last_seen"] = time.time() - 3600
od.appts.clear()                      # whatever Open Dental would say now is NOT asked
fresh_server()
reads[0] = 0
off = times()
check("the form still shows times: the same as the last schedule", off[DAY] == on[DAY])
check("...nothing is read from Open Dental while it's off (no 25-second wait for the computer)", reads[0] == 0)
check("no error for the patient", c.get("/scheduler/availability?type=np-adult").status_code == 200)

print("--- 3. a patient books tonight")
r = book(time="10:00")
check("the booking goes through (it waits for Open Dental in GHL)", r.status_code == 200 and r.get_json().get("ok"))
check("...the sync is told, so it's written into Open Dental when the computer is back", queued != [])
r2 = book(time="10:00", first_name="Amy", email="amy@test.com", phone="1 (416) 555-0188")
check("a second patient takes the other chair at 10:00", r2.status_code == 200)
after = times("np-child")
check("...now 10:00 is no longer offered: both chairs are taken by tonight's bookings (GHL's calendar still counts)",
      "10:00" not in after[DAY])
check("...a time taken in Open Dental before closing is still not offered", "09:00" not in times()[DAY])

print("--- 4. a day the computer never sent: nothing offered that day (never a taken time)")
far = (date.today() + timedelta(days=int(getattr(config, "SCHEDULER_WINDOW_DAYS", 60) or 60)))
k = json.load(open(scheduler.LAST_FILE))
k["days"].pop(DAY)
json.dump(k, open(scheduler.LAST_FILE, "w"))
fresh_server()
check("a day missing from the last schedule: no times", times()[DAY] == [])

print("--- 5. the computer is back: Open Dental is read again")
relay.seen("0.4.3", "FRONT-PC")
reads[0] = 0
back = times()
check("read from Open Dental again", reads[0] > 0 and back[DAY] != [])

print("--- 6. nobody opened the form before the computer was switched off (Patrice, Dec 20: 'no online times')")
os.remove(scheduler.LAST_FILE)
fresh_server()
od.appts[3] = {"AptNum": 3, "AptDateTime": f"{DAY} 11:00:00", "Op": 1, "Pattern": "X" * 6, "AptStatus": "Scheduled"}
od.appts[4] = {"AptNum": 4, "AptDateTime": f"{DAY} 11:00:00", "Op": 2, "Pattern": "X" * 6, "AptStatus": "Scheduled"}
relay.seen("0.4.3", "FRONT-PC")
check("the computer is on: the whole booking window is kept, with no form opened", scheduler.remember_ahead()
      and DAY in json.load(open(scheduler.LAST_FILE))["days"]
      and (date.today() + timedelta(days=30)).isoformat() in json.load(open(scheduler.LAST_FILE))["days"])
relay._state["last_seen"] = time.time() - 3600
fresh_server()
check("...nothing is read while it's off", scheduler.remember_ahead() is False)
offd = times()
check("...switched off: the form shows times, and 11:00 (taken before closing) isn't one",
      offd[DAY] != [] and "11:00" not in offd[DAY] and "11:30" in offd[DAY])
check("the server keeps it every 10 minutes by itself", "_remember_loop" in open(os.path.join(
    os.path.dirname(os.path.abspath(scheduler.__file__)), "scheduler.py")).read())

print(f"\n{'LAST KNOWN TIMES TESTS PASSED' if not failed else f'{failed} FAILED'}")
import sys  # noqa: E402
sys.exit(1 if failed else 0)

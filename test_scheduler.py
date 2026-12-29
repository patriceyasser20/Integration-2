"""Offline check of the online booking scheduler (no network).  Run: python test_scheduler.py"""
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

print("--- 1. config: the six appointment types and the clinic details")
j = c.get("/scheduler/config").get_json()
assert [t["minutes"] for t in j["types"]] == [20, 30, 40, 90, 60, 60] and j["clinic"]["name"] == "Demo Dental"
assert c.get("/scheduler/config").headers["Access-Control-Allow-Origin"] == "*"
assert c.open("/scheduler/book", method="OPTIONS").status_code == 204

print("--- 2. opening hours: a 90-minute visit can start 8:30 .. 15:30; weekends closed")
days = times()
assert days[DAY][0] == "08:30" and days[DAY][-1] == "15:30" and "16:00" not in days[DAY]
assert days[SAT] == [] and times("cosmetic")[DAY][-1] == "16:30"

print("--- 3. a time taken in Open Dental (both chairs) is not offered")
for n, op in ((1, 1), (2, 2)):
    od.appts[n] = {"AptNum": n, "AptDateTime": f"{DAY} 09:00:00", "Op": op, "Pattern": "X" * 6, "AptStatus": "Scheduled"}
days = times()
assert "08:30" not in days[DAY] and "09:00" not in days[DAY] and "10:00" in days[DAY]       # 90 min from 8:30 / 9:00 hit the 9:00-9:30 visits
assert "08:30" not in times("np-child")[DAY] and "08:30" in times("cosmetic")[DAY]       # a 20-minute visit still fits before 9:00
od.appts[2]["AptStatus"] = "Broken"                                                           # one chair frees up again
assert "09:30" in times("np-child")[DAY] and "09:00" in times("np-child")[DAY]
od.appts.clear()

print("--- 4. booking: goes to the GHL calendar, contact saved, note added, the sync is told")
r = book(); j = r.get_json(); assert r.status_code == 200 and j["ok"] and j["when"].endswith("at 9:00 AM"), j
cal, contact, s, e, title = ghl.created[0]
assert cal == "CAL1" and title == "New Patient Exam and Cleaning (Child)" and s.startswith(f"{DAY}T09:00") and e.startswith(f"{DAY}T10:00")
assert ghl.contacts[0][:4] == ("Zed", "Tester", "+14165550199", "zed@test.com") and ghl.contacts[0][5] == {"dateOfBirth": "1990-04-02"}
assert "Nervous about drills" in ghl.notes[0][1] and queued == [("ghl_appt", "EV1")]

print("--- 5. the same time again goes to the other chair; a third try is refused")
assert book(first_name="Amy").get_json()["ok"] and ghl.created[1][0] == "CAL2"
r = book(first_name="Bob"); assert r.status_code == 409 and r.get_json()["taken"] and len(ghl.created) == 2
assert "09:00" not in times("np-child")[DAY] and "09:30" not in times("np-child")[DAY]

print("--- 6. bad input is refused, never booked")
n = len(ghl.created)
for bad in ({"email": "nope"}, {"phone": "123"}, {"birth_date": "2999-01-01"}, {"birth_date": "1850-05-05"}, {"birth_date": __import__("datetime").date.today().isoformat()}, {"first_name": ""}, {"type": "x"}, {"gender": ""}, {"gender": "Other"},
            {"phone": "(416) 555-01"}, {"phone": "4165550abc"}, {"phone": "416555019999"},
            {"time": "08:45"}, {"time": "17:00"}, {"date": SAT}, {"date": (date.today() - timedelta(days=1)).isoformat()}):
    scheduler._hits.clear(); assert book(**bad).status_code in (400, 409), bad
assert len(ghl.created) == n

print("--- 6b. phone numbers are normalised")
for raw, want in (("1 (416) 555-0199", "+14165550199"), ("+1 416-555-0199", "+14165550199"), ("1.416.555.0199", "+14165550199"), ("14165550199", "+14165550199"), ("01012345678", "+01012345678"), ("4165550199", None), ("141655501999", None)):
    assert scheduler._norm_phone(raw) == want, raw
print("--- 7. a robot filling the hidden field gets no booking")
scheduler._hits.clear(); assert book(website="http://spam", time="11:00").get_json() == {"ok": True} and len(ghl.created) == n

print("--- 8. a GHL account that refuses the birth date still gets the contact")
scheduler._hits.clear(); ghl.refuse_dob = True; assert book(time="13:00").get_json()["ok"] and ghl.contacts[-1][5] is None; ghl.refuse_dob = False

print("--- 9. a cancelled GHL booking frees the time; too many tries slow down")
ghl.events[0]["appointmentStatus"] = "cancelled"; assert "09:00" in times("np-child")[DAY]
scheduler._hits.clear()
codes = [book(time="15:00", email="x%d@t.com" % i).status_code for i in range(10)]
assert 429 in codes and codes[0] in (200, 409)

print("--- 10. the page and the script are served")
assert b"od-scheduler" in c.get("/scheduler").data and b"attachShadow" in c.get("/scheduler/widget.js").data
print("--- 11. several patients in one visit")
D2 = (d + timedelta(days=7)).isoformat(); scheduler._hits.clear()
def many(*people, **kw): return c.post("/scheduler/book_many", json={"appointments": [dict(BODY, date=D2, **p) for p in people]})
hold = f"{D2} 10:00|60"
scheduler._busy_cache.clear()
j = c.get(f"/scheduler/availability?type=np-child&hold={hold}").get_json()["days"]
assert "10:00" in j[D2], "two chairs: the held time is still bookable for the second patient"
n = len(ghl.created); nc = len(ghl.contacts)
r = many({"time": "10:00", "first_name": "Mia"}, {"time": "10:00", "first_name": "Leo", "birth_date": "2015-02-03"})
j = r.get_json(); assert r.status_code == 200 and j["ok"] and [a["name"] for a in j["appointments"]] == ["Mia Tester", "Leo Tester"] and all(a["ok"] for a in j["appointments"]), j
assert [x[0] for x in ghl.created[n:]] == ["CAL1", "CAL2"], "different chairs"
mia, leo = ghl.contacts[nc], ghl.contacts[nc + 1]
assert mia[2] == "+14165550199" and leo[2] == "" and leo[3] == "" and "Shared contact details" in leo[4], "the second one doesn't overwrite the first contact"
assert len(queued) >= 2
scheduler._hits.clear(); n = len(ghl.created)
r = many({"time": "11:00", "first_name": "A"}, {"time": "11:00", "first_name": "B", "email": "b@t.com", "phone": "14165550111"}, {"time": "11:00", "first_name": "C"})
assert r.status_code == 409 and r.get_json()["index"] == 2 and len(ghl.created) == n, "nothing booked unless everyone fits"
scheduler._hits.clear(); assert many().status_code == 400 and many(*[{"time": "11:00"}] * 7).status_code == 400
scheduler._hits.clear(); assert many({"time": "13:00", "gender": ""}).get_json()["index"] == 0
scheduler._hits.clear()
od.appts.clear()
for n_, op in ((51, 1), (52, 2)):
    od.appts[n_] = {"AptNum": n_, "AptDateTime": f"{D2} 14:00:00", "Op": op, "Pattern": "X" * 6, "AptStatus": "Scheduled"}
scheduler._busy_cache.clear()
assert "14:00" not in c.get("/scheduler/availability?type=cosmetic").get_json()["days"][D2]
od.appts.clear(); od.appts[61] = {"AptNum": 61, "AptDateTime": f"{D2} 15:00:00", "Op": 1, "Pattern": "X" * 6, "AptStatus": "Scheduled"}
scheduler._busy_cache.clear()
assert "15:00" in c.get("/scheduler/availability?type=cosmetic").get_json()["days"][D2]
assert "15:00" not in c.get(f"/scheduler/availability?type=cosmetic&hold={D2}%2015:00|30").get_json()["days"][D2], "one chair left: the held time is gone for the next patient"

print("--- 12. a phone that already belongs to another contact does not break the booking")
scheduler._hits.clear(); ghl.dup_phone = "+14165550177"; nc = len(ghl.contacts); n = len(ghl.created)
j = many({"time": "09:00", "first_name": "Steven", "last_name": "Lewis", "phone": "14165550177", "email": "sl@t.com"}).get_json()
assert j["ok"] and j["appointments"][0]["ok"] and len(ghl.created) == n + 1
assert ghl.contacts[-1][2] == "" and ghl.contacts[-1][3] == "sl@t.com" and "Shared contact details" in ghl.contacts[-1][4], "keeps the email, drops only the clashing phone"
assert "Steven Shawn" in ghl.notes[-1][1]
scheduler._hits.clear(); n = len(ghl.created)           # the same person again: their existing contact is used
ghl.contacts.clear()
j = many({"time": "09:00", "first_name": "Steven", "last_name": "Shawn", "phone": "14165550177", "email": "ss@t.com"}).get_json()
assert j["ok"] and ghl.created[-1][1] == "OLD1" and not ghl.contacts
ghl.dup_phone = None

print("--- 13. a family member with the same email never takes over the other person's contact")
scheduler._hits.clear(); ghl.owners = {"fam@t.com": ("OLDA", "Allan", "Lewis")}; nc = len(ghl.contacts)
j = many({"time": "14:00", "first_name": "Janat", "last_name": "Lewis", "email": "fam@t.com", "phone": "14165550222"}).get_json()
assert j["ok"], j
last = ghl.contacts[-1]; assert last[0] == "Janat" and last[3] == "" and last[2] == "+14165550222" and "Shared contact details" in last[4], last
assert "Allan Lewis" in ghl.notes[-1][1]
scheduler._hits.clear(); ghl.contacts.clear()            # the same person: their contact is simply updated
j = many({"time": "14:00", "first_name": "Allan", "last_name": "Lewis", "email": "fam@t.com"}).get_json()
assert j["ok"] and ghl.contacts[-1][3] == "fam@t.com" and "Shared contact details" not in ghl.contacts[-1][4]
ghl.owners = {}

print("--- 14. instant updates: the schedule version moves when something changes, and the cache is dropped")
v0 = c.get("/scheduler/version").get_json()["v"]
a0 = c.get("/scheduler/availability?type=cosmetic").get_json()
assert a0["version"] == v0
D3 = (d + timedelta(days=14)).isoformat()
od.appts.clear(); scheduler.invalidate()
before = c.get("/scheduler/availability?type=cosmetic").get_json()
assert "10:00" in before["days"][D3]
for n_, op in ((71, 1), (72, 2)):
    od.appts[n_] = {"AptNum": n_, "AptDateTime": f"{D3} 10:00:00", "Op": op, "Pattern": "X" * 6, "AptStatus": "Scheduled"}
stale = c.get("/scheduler/availability?type=cosmetic").get_json()
assert "10:00" in stale["days"][D3], "still cached: it needs the change signal"
scheduler.invalidate()                                      # what the Open Dental / GHL webhook does
assert c.get("/scheduler/version").get_json()["v"] == before["version"] + 1
assert "10:00" not in c.get("/scheduler/availability?type=cosmetic").get_json()["days"][D3], "refreshed at once"
od.appts.clear()

print("--- 15. the server notices a change in Open Dental by itself, without any webhook")
import time as _t
scheduler._last_seen[0] = _t.time(); scheduler._watch_fp[0] = None
def _tick():   # one pass of the watcher loop
    today = scheduler._now().date()
    last = today + timedelta(days=60)
    fp = scheduler._fingerprint(scheduler._busy(today, last, fresh=True))
    if scheduler._watch_fp[0] is not None and fp != scheduler._watch_fp[0]:
        scheduler._version[0] += 1
    scheduler._watch_fp[0] = fp
_tick(); v1 = scheduler._version[0]
_tick(); assert scheduler._version[0] == v1, "no change, no bump"
od.appts[81] = {"AptNum": 81, "AptDateTime": f"{D3} 10:00:00", "Op": 1, "Pattern": "X" * 6, "AptStatus": "Scheduled"}
_tick(); assert scheduler._version[0] == v1 + 1, "moved in Open Dental -> version bumped"
od.appts.clear()

print("--- 16. the clinic is told about every online booking, and a broken alert never breaks the booking")
import clinic_notify
sent_mail, posted = [], []
class SMTP:
    def __init__(self, host, port, timeout=0): sent_mail.append(("connect", host, port))
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def starttls(self): pass
    def login(self, u, p): sent_mail.append(("login", u))
    def send_message(self, m): sent_mail.append(("mail", m["Subject"], m["To"], m.get_content()))
clinic_notify.smtplib.SMTP = SMTP
clinic_notify.requests.post = lambda url, json=None, timeout=0: (posted.append((url, json)), type("R", (), {"raise_for_status": lambda s: None})())[1]
config.SCHEDULER_ALERT_EMAILS = ["desk@clinic.com"]; config.SMTP_HOST = "smtp.t"; config.SMTP_USER = "bot@clinic.com"; config.SMTP_PASSWORD = "x"
config.SCHEDULER_ALERT_WEBHOOK_URL = "https://hook.t/abc"
clinic_notify.send_in_background = lambda b, email=True: clinic_notify.send(b, email)     # run inline so the test can look
scheduler._hits.clear(); r = book(date=(d + timedelta(days=21)).isoformat(), time="15:00", first_name="Nora", last_name="Alert", email="nora@t.com", phone="1 (416) 555-0166").get_json()
assert r.get("ok"), r
mail = [m for m in sent_mail if m[0] == "mail"]
assert len(mail) == 1 and "Nora Alert" in mail[0][1] and mail[0][2] == "desk@clinic.com", mail
assert "Birth date" not in mail[0][3] and "nora@t.com" in mail[0][3] and "also being added to Open Dental" in mail[0][3]
assert posted and posted[0][0] == "https://hook.t/abc" and posted[0][1]["bookings"][0]["name"] == "Nora Alert" and "dob" not in posted[0][1]["bookings"][0]
config.PMS = "oryx"; sent_mail.clear()
scheduler._hits.clear(); book(date=(d + timedelta(days=21)).isoformat(), time="15:30", first_name="Olu", last_name="Alert", email="olu@t.com", phone="1 (416) 555-0167")
assert "NOT in Oryx yet" in [m for m in sent_mail if m[0] == "mail"][0][3]; config.PMS = "opendental"
clinic_notify.requests.post = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("hook down"))
n_before = len(ghl.created); scheduler._hits.clear()
assert book(date=(d + timedelta(days=21)).isoformat(), time="16:00", first_name="Pam", last_name="Alert", email="pam@t.com", phone="1 (416) 555-0168").get_json()["ok"] and len(ghl.created) == n_before + 1
config.SCHEDULER_ALERT_EMAILS = []; config.SCHEDULER_ALERT_WEBHOOK_URL = ""

print("--- 17. a calendar marked online: False is never given to the booking form")
_saved_map = config.CALENDAR_MAP
config.CALENDAR_MAP = [{"ghl_calendar_id": "HYG", "op": 5, "online": False}, {"ghl_calendar_id": "OP1", "op": 1}]
_s, _e = datetime(2030, 1, 7, 9, 0), datetime(2030, 1, 7, 10, 0)
assert scheduler._free_calendar({}, _s, _e)["ghl_calendar_id"] == "OP1", "the hygiene chair is skipped"
assert scheduler._free_calendar({"OP1": [(_s, _e)]}, _s, _e) is None, "nothing else free -> no slot, not the hygiene chair"
config.CALENDAR_MAP = [{"ghl_calendar_id": "A", "op": 1}, {"ghl_calendar_id": "B", "op": 2}]
assert scheduler._free_calendar({}, _s, _e)["ghl_calendar_id"] == "A", "no flag = as before"
config.CALENDAR_MAP = _saved_map

print("--- 18. SCHEDULER_GAP_MINUTES keeps free minutes before and after every appointment in the chair")
_saved_map = config.CALENDAR_MAP
config.CALENDAR_MAP = [{"ghl_calendar_id": "ONLY", "op": 12, "prov": 22}]
config.SCHEDULER_TYPES = [{"id": "emergency", "name": "Emergency Visit", "minutes": 30, "icon": "alert"}]
D4 = (d + timedelta(days=28)).isoformat()
od.appts.clear(); ghl.events.clear()
od.appts[91] = {"AptNum": 91, "AptDateTime": f"{D4} 10:00:00", "Op": 12, "Pattern": "X" * 6, "AptStatus": "Scheduled"}
def _t(): scheduler._busy_cache.clear(); return c.get("/scheduler/availability?type=emergency").get_json()["days"][D4]
assert "09:30" in _t() and "10:00" not in _t() and "10:30" in _t(), "no gap: right before and right after are fine"
config.SCHEDULER_GAP_MINUTES = 20
got = _t()
assert "09:00" in got and "09:30" not in got and "10:30" not in got and "11:00" in got, got
_gs, _ge = datetime.strptime(f"{D4} 10:30", "%Y-%m-%d %H:%M"), datetime.strptime(f"{D4} 11:00", "%Y-%m-%d %H:%M")
assert scheduler._free_calendar(scheduler._busy(_gs.date(), _gs.date(), fresh=True), _gs, _ge) is None, "booking checks the gap too"
print("    ... the first free minute after an appointment + gap (10:30 + 20 = 10:50) is offered, and can be booked")
assert "10:50" in got and got.index("10:50") < got.index("11:00"), got
print("    ... and the latest start that still ends 20 minutes before it (30 min before 10:00: 9:10)")
assert "09:10" in got and got.index("09:00") < got.index("09:10") and "09:20" not in got, got
config.SCHEDULER_START_AFTER_GAP = False
assert "10:50" not in _t() and "09:10" not in _t(), "switched off: only the every-30-minutes times"
del config.SCHEDULER_START_AFTER_GAP
scheduler._hits.clear()
r = book(type="emergency", date=D4, time="10:50")
assert r.status_code == 200, r.get_json()
r = book(type="emergency", date=D4, time="10:40")
assert r.status_code == 409, "a minute that isn't offered is refused"
r = book(type="emergency", date=D4, time="09:10")
assert r.status_code == 200, r.get_json()
print("    ... an appointment in a chair that isn't bookable online adds no odd times")
config.CALENDAR_MAP = [{"ghl_calendar_id": "ONLY", "op": 12, "prov": 22},
                       {"ghl_calendar_id": "HYG", "op": 13, "prov": 22, "online": False}]
od.appts[92] = {"AptNum": 92, "AptDateTime": f"{D4} 14:00:00", "Op": 13, "Pattern": "X" * 6, "AptStatus": "Scheduled"}
_h = _t()
assert "14:50" not in _h and "13:10" not in _h and "14:00" in _h, _h
del od.appts[92]
config.CALENDAR_MAP = [{"ghl_calendar_id": "ONLY", "op": 12, "prov": 22}]
ghl.events.clear()
print("    ... a family visit: the next patient can take the minute after the first one's appointment + gap")
scheduler._hits.clear()
_fam = c.get(f"/scheduler/availability?type=emergency&hold={D4} 14:00|30").get_json()["days"][D4]
assert "14:50" in _fam, _fam
config.SCHEDULER_GAP_MINUTES = 0
od.appts.clear()

print("--- 18b. no gap between visits: the time right after the last one ends is offered too (Dec 23, Patrice)")
def _od(n, at, mins, op=12): od.appts[n] = {"AptNum": n, "AptDateTime": f"{D4} {at}:00", "Op": op, "Pattern": "X" * (mins // 5), "AptStatus": "Scheduled"}
_od(93, "10:20", 20)                                          # 10:20 - 10:40, like a visit moved by hand in Open Dental
got = _t()
assert "10:40" in got and got.index("10:40") < got.index("11:00") and "10:30" not in got and "10:00" not in got, got
assert "11:10" not in got and "09:50" not in got, ("only right after a visit", got)
_od(94, "11:00", 20)                                          # 10:40 - 11:00 is too short for 30 minutes
got = _t()
assert "10:40" not in got and "11:20" in got, got
_od(94, "11:00", 25)                                          # ends 11:25: Open Dental's schedule goes in steps
got = _t()
assert "11:25" not in got and "11:30" in got, got
_od(94, "11:00", 35)
got = _t()
assert "11:35" not in got and "11:40" in got, got
_od(94, "11:00", 45)
got = _t()
assert "11:45" in got, ("a schedule in steps of 15 minutes", got)
del od.appts[94]
scheduler._hits.clear(); ghl.events.clear(); scheduler._busy_cache.clear()
r = book(type="emergency", date=D4, time="10:50")
assert r.status_code == 409, "a minute that isn't offered is refused"
r = book(type="emergency", date=D4, time="10:40")
assert r.status_code == 200, r.get_json()
ghl.events.clear()
print("    ... never past closing time")
od.appts.clear()
_last = _t()[-1]
_end = datetime.strptime(_last, "%H:%M") + timedelta(minutes=30)
_od(95, (_end - timedelta(minutes=50)).strftime("%H:%M"), 30)       # 20 minutes left before closing
assert _t()[-1] < _last, _t()
od.appts.clear()
print("    ... with two chairs: only when it's that chair's visit that ends (a chair that's free all day adds no odd times)")
config.CALENDAR_MAP = [{"ghl_calendar_id": "ONLY", "op": 12, "prov": 22}, {"ghl_calendar_id": "TWO", "op": 13, "prov": 22}]
_od(96, "10:20", 20, op=13)
got = _t()
assert "10:40" not in got and "10:30" in got, got
_od(97, "10:20", 30, op=12)                                   # both busy at 10:30; chair 13 is free first
got = _t()
assert "10:40" in got and "10:30" not in got, got
config.CALENDAR_MAP = [{"ghl_calendar_id": "ONLY", "op": 12, "prov": 22}]
od.appts.clear()
print("    ... a family visit: the next patient right after the first one")
_fam = c.get(f"/scheduler/availability?type=emergency&hold={D4} 14:00|20").get_json()["days"][D4]
assert "14:20" in _fam and "14:00" not in _fam, _fam
_od(93, "10:20", 20)
config.SCHEDULER_START_AFTER_GAP = False
assert "10:40" not in _t(), "switched off for a clinic: only the every-30-minutes times"
del config.SCHEDULER_START_AFTER_GAP
od.appts.clear(); scheduler._hits.clear()

print("--- 19. SCHEDULER_OD_SCHEDULE_DAYS: a Saturday is offered only when Open Dental has a provider scheduled, at those hours")
class _R:
    def __init__(self, code, data): self.status_code, self._d = code, data
    def json(self): return self._d
    def raise_for_status(self):
        if self.status_code >= 400: raise requests.HTTPError(response=self)
_sat_open = d + timedelta(days=3)                     # a Saturday
while _sat_open.weekday() != 5: _sat_open += timedelta(days=1)
_sat_closed = _sat_open + timedelta(days=7)
asked = []
def _fake_get(url, headers=None, params=None, timeout=None):
    asked.append(params)
    if "date" in params:
        days = [params["date"]]
    else:                                              # a date range (dateStart .. dateEnd), like the real Open Dental
        a, b = date.fromisoformat(params["dateStart"]), date.fromisoformat(params["dateEnd"])
        days = [(a + timedelta(days=i)).isoformat() for i in range((b - a).days + 1)]
    rows = [r for dd in days if dd == _sat_open.isoformat() for r in (
        {"SchedDate": dd, "StartTime": "09:00:00", "StopTime": "15:00:00", "SchedType": "Provider", "ProvNum": "22"},
        {"SchedDate": dd, "StartTime": "12:00:00", "StopTime": "13:00:00", "SchedType": "Provider", "ProvNum": "49"})]
    return _R(200, rows) if rows else _R(404, {"error": "none"})
od.base_url, od.headers = "https://od.test", {}
_orig_get = scheduler.requests.get
scheduler.requests.get = _fake_get
config.SCHEDULER_OD_SCHEDULE_DAYS = [5]
scheduler._od_sched.update(at=0.0, days={}, failed_at=0.0)
def _days(): scheduler._busy_cache.clear(); return c.get("/scheduler/availability?type=emergency").get_json()["days"]
dd = _days()
assert dd[_sat_open.isoformat()][0] == "09:00" and dd[_sat_open.isoformat()][-1] == "14:30", dd[_sat_open.isoformat()]
assert dd[_sat_closed.isoformat()] == [], "no one scheduled in Open Dental: closed online"
assert dd[DAY] and dd[DAY][0] == "08:30", "weekdays still use SCHEDULER_HOURS"
assert all(p["SchedType"] == "Provider" and all(date.fromisoformat(p[k]).weekday() == 5 for k in ("dateStart", "dateEnd") if k in p)
           and ("date" not in p or date.fromisoformat(p["date"]).weekday() == 5) for p in asked), "only Saturdays are asked"
n_asked = len(asked); _days(); assert len(asked) == n_asked, "kept 10 minutes, not read on every look"
print("    ... only the listed providers' schedules count")
config.SCHEDULER_OD_SCHEDULE_PROVS = [24]
scheduler._od_sched.update(at=0.0, days={}, failed_at=0.0)
assert _days()[_sat_open.isoformat()] == []
config.SCHEDULER_OD_SCHEDULE_PROVS = [22, 49]
scheduler._od_sched.update(at=0.0, days={}, failed_at=0.0)
assert _days()[_sat_open.isoformat()][-1] == "14:30", "overlapping schedules are merged"
print("    ... Open Dental can't be read: those days are closed (never a time that isn't open), the rest still works")
def _down(*a, **k): raise requests.ConnectionError("down")
scheduler.requests.get = _down
scheduler._od_sched.update(at=0.0, days={}, failed_at=0.0)
dd = _days()
assert dd[_sat_open.isoformat()] == [] and dd[DAY], dd[DAY]
print("    ... a booking on a closed Saturday is refused")
scheduler._hits.clear()
r = book(type="emergency", date=_sat_closed.isoformat(), time="10:00")
assert r.status_code == 409, r.get_json()
scheduler.requests.get = _orig_get
config.SCHEDULER_OD_SCHEDULE_DAYS = []; config.SCHEDULER_OD_SCHEDULE_PROVS = []
del config.SCHEDULER_TYPES
config.CALENDAR_MAP = _saved_map

print("--- 20. a busy clinic: only the bookable chairs are read, page by page, each appointment once, no 1000 limit")
class _BigOD:
    def __init__(self): self.calls = []
    def get_appointments(self, date_start=None, date_end=None, offset=0, op=None):
        self.calls.append(op)
        rows = [{"AptNum": n, "AptDateTime": f"{D4} 08:00:00", "Op": 99, "Pattern": "X" * 6, "AptStatus": "Scheduled"}
                for n in range(1, 4001)] + [{"AptNum": 5000, "AptDateTime": f"{D4} 15:00:00", "Op": 12,
                                              "Pattern": "X" * 6, "AptStatus": "Scheduled"}]
        if op is not None:
            rows = [r for r in rows if str(r["Op"]) == str(op)]
        return rows[offset:offset + 250]          # this Open Dental answers 250 at a time
_big = _BigOD()
import calendar_sync as _cs
assert len(_cs._all_appointments(_big, D4, D4)) == 4001, "every appointment, once, past 1000"
_saved_clients = scheduler._clients
scheduler._clients = lambda: (_big, ghl)
config.CALENDAR_MAP = [{"ghl_calendar_id": "ONLY", "op": 12, "prov": 22},
                       {"ghl_calendar_id": "HYG", "op": 13, "prov": 22, "online": False}]
_big.calls.clear()
scheduler._busy_cache.clear()
_bz = scheduler._busy(date.fromisoformat(D4), date.fromisoformat(D4), fresh=True)
assert _big.calls == ["12"], _big.calls
assert any(s.hour == 15 for s, e in _bz["ONLY"]), _bz
scheduler._clients = _saved_clients
config.CALENDAR_MAP = [{"ghl_calendar_id": "ONLY", "op": 12, "prov": 22}]

print("--- 30. (Dec 29) the front desk takes the time while the patient's contact is being made: the form says it was just booked")
config.CALENDAR_MAP = [{"ghl_calendar_id": "CAL1", "op": 1, "prov": 1}]
_up = ghl.upsert_contact
def _desk_meanwhile(day_, at, after=0):
    left = [after]
    def up(*a, **k):
        if left[0] == 0:
            od.appts[900] = {"AptNum": 900, "AptDateTime": f"{day_} {at}:00", "Op": 1, "Pattern": "X" * 6, "AptStatus": "Scheduled"}
        left[0] -= 1
        return _up(*a, **k)
    ghl.upsert_contact = up
D30 = (d + timedelta(days=21)).isoformat()
def _start():
    od.appts.clear(); scheduler._busy_cache.clear(); scheduler._hits.clear(); queued.clear(); ghl.events.clear()
    return len(ghl.created)
n = _start(); _desk_meanwhile(D30, "09:00")
r = book(date=D30); j = r.get_json()
assert r.status_code == 409 and j["taken"] and "just booked" in j["error"] and len(ghl.created) == n and not queued, j
n = _start(); _desk_meanwhile(D30, "09:00")
r = c.post("/scheduler/book_many", json={"appointments": [dict(BODY, date=D30)]}); j = r.get_json()
assert r.status_code == 409 and j["taken"] and j["index"] == 0 and "just booked" in j["error"] and len(ghl.created) == n and not queued, j
n = _start(); _desk_meanwhile(D30, "11:00", after=1)      # a visit of two: the second one's time goes, the first is booked already
r = c.post("/scheduler/book_many", json={"appointments": [dict(BODY, date=D30), dict(BODY, date=D30, time="11:00", first_name="Second", email="s@t.com", phone="14165550122")]})
j = r.get_json(); assert r.status_code == 200 and [a["ok"] for a in j["appointments"]] == [True, False] and "just booked" in j["appointments"][1]["error"], j
assert len(ghl.created) == n + 1 and len(queued) == 1
config.PREVENT_DOUBLE_BOOKING = False                     # the chair allows double booking: as before, both
n = _start(); _desk_meanwhile(D30, "09:00")
assert book(date=D30).get_json()["ok"] and len(ghl.created) == n + 1
config.PREVENT_DOUBLE_BOOKING = True
n = _start(); _desk_meanwhile(D30, "13:00")
assert book(date=D30).get_json()["ok"] and len(ghl.created) == n + 1, "another time was taken: booked"
ghl.upsert_contact = _up

print("\nSCHEDULER TESTS PASSED")
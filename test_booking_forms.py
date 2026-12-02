"""Several booking forms per booking-only clinic: the booking form side (scheduler.py, the widget). No network.

    python test_booking_forms.py

Spec: docs/superpowers/specs/2026-12-01-booking-forms-design.md
Plan: docs/superpowers/plans/2026-12-01-booking-forms.md (Part A)
"""
import json
import os
import sys
import tempfile
from datetime import date, datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from flask import Flask  # noqa: E402

import booking_card  # noqa: E402
import config  # noqa: E402
import scheduler  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


os.chdir(tempfile.mkdtemp())   # the clinic's own folder (bookings.json)
config.PMS = "ghl_only"
config.GHL_TIMEZONE = "America/Chicago"
config.SCHEDULER_TYPES = [{"id": "emergency", "name": "Dental Emergency", "minutes": 30, "icon": "alert"},
                          {"id": "cleaning", "name": "Cleaning", "minutes": 60, "icon": "tooth"},
                          {"id": "consult", "name": "Consultation", "minutes": 30, "icon": "clipboard"}]
config.SCHEDULER_HOURS = {1: [("13:00", "17:00")]}            # the clinic: Tuesdays 1-5 PM
config.SCHEDULER_STEP_MINUTES = 60
config.SCHEDULER_CLOSED_DATES = []
config.SCHEDULER_GAP_MINUTES = 0
config.SCHEDULER_MIN_NOTICE_HOURS = 0
config.SCHEDULER_WINDOW_DAYS = 400
config.SCHEDULER_COLORS = {"main": "#1f3a68"}
EM = {"id": "emergency", "name": "Emergencies", "title": "Book an emergency visit", "color": "#c0392b",
      "types": ["emergency"], "calendar": {"ghl_calendar_id": "CAL-EM", "name": "Emergencies", "ghl_user_id": "U-EM"},
      "hours": {"1": [["08:00", "11:00"]]}}                       # its own hours: Tuesdays 8-11 AM
SV = {"id": "services", "name": "Our services", "title": "Book a visit", "color": "#2e7d32",
      "types": ["consult", "cleaning"], "calendar": {"ghl_calendar_id": "CAL-SV", "name": "Operatory 1", "ghl_user_id": "U-SV"},
      "hours": None}                                              # the clinic's hours
config.SCHEDULER_FORMS = [EM, SV]
config.CALENDAR_MAP = [{"op": "*", "name": "Emergencies", "ghl_calendar_id": "CAL-EM", "ghl_user_id": "U-EM"},
                       {"op": "*", "name": "Operatory 1", "ghl_calendar_id": "CAL-SV", "ghl_user_id": "U-SV"}]
d = date.today() + timedelta(days=10)
while d.weekday() != 1:
    d += timedelta(days=1)
TUE = d


class GHL:
    def __init__(self):
        self.events, self.created = [], []

    def get_calendar_events(self, cal, s, e, user_id=None):
        return [x for x in self.events if x["calendarId"] == cal]

    def find_contact_by_phone_or_email(self, phone=None, email=None):
        return None

    def upsert_contact(self, first, last, phone, email, tags=None, extra=None):
        return {"contact": {"id": "C1"}}

    def create_calendar_appointment(self, cal, contact, s, e, title, user_id=None, notify=True):
        self.created.append((cal, user_id, title, s))
        self.events.append({"id": f"EV{len(self.created)}", "calendarId": cal, "startTime": s, "endTime": e,
                            "appointmentStatus": "confirmed"})
        return f"EV{len(self.created)}"

    def add_contact_note(self, c, text):
        pass


ghl = GHL()
scheduler._clients = lambda: (None, ghl)
booking_card.ensure_card = lambda g, cid, name: "OPP"
app = Flask(__name__)
scheduler.init(app, lambda k, v: None)
c = app.test_client()


def times(form, type_id):
    scheduler._busy_cache.clear()
    r = c.get(f"/scheduler/availability?type={type_id}" + (f"&form={form}" if form else ""))
    return r.status_code, (r.get_json() or {}).get("days", {}).get(TUE.isoformat())


print("--- which form")
with app.test_request_context():
    check("a form by its id", scheduler._form("services")["id"] == "services")
    check("an unknown id -> the first form (an old or mistyped link still works)", scheduler._form("nope")["id"] == "emergency")
    check("no id -> the first form", scheduler._form(None)["id"] == "emergency")
    scheduler._use_form("emergency")
    check("on the emergency form: only its service", [t["id"] for t in scheduler._types()] == ["emergency"])
    check("on the emergency form: its own hours (Tue 8-11 AM)", scheduler._windows(TUE) == [(480, 660)])
    busy = {"CAL-EM": [(datetime.combine(TUE, datetime.min.time()) + timedelta(hours=9),
                        datetime.combine(TUE, datetime.min.time()) + timedelta(hours=10))], "CAL-SV": []}
    s9 = datetime.combine(TUE, datetime.min.time()) + timedelta(hours=9)
    check("on the emergency form: booked into its calendar only - busy there means no time, even with another "
          "calendar free", scheduler._free_calendar(busy, s9, s9 + timedelta(minutes=30)) is None)
    s8 = s9 - timedelta(hours=1)
    check("on the emergency form: a free time goes to its calendar and team member",
          (scheduler._free_calendar(busy, s8, s8 + timedelta(minutes=30)) or {}).get("ghl_user_id") == "U-EM")
    scheduler._use_form("services")
    check("on the services form: its services, in the form's order",
          [t["id"] for t in scheduler._types()] == ["consult", "cleaning"])
    check("on the services form: the clinic's hours (Tue 1-5 PM)", scheduler._windows(TUE) == [(780, 1020)])
    check("a service not on this form isn't found", scheduler._type("emergency") is None)

    scheduler._use_form("services")
    SV["breaks"] = [["14:00", "15:00"]]
    check("a form's lunch break is taken out of its hours (services: Tue 1-2 and 3-5)",
          scheduler._windows(TUE) == [(780, 840), (900, 1020)])
    SV["breaks"] = None

print("--- the form's pages")
j = c.get("/scheduler/config?form=emergency").get_json()
check("config: the form's title, colour and services",
      j["title"] == "Book an emergency visit" and j["colors"]["main"] == "#c0392b" and j["form"] == "emergency"
      and [t["id"] for t in j["types"]] == ["emergency"])
j = c.get("/scheduler/config").get_json()
check("config without a form: the first form", j["form"] == "emergency")
code, em = times("emergency", "emergency")
check("emergency times: Tue 8, 9 and 10 AM (its own hours)", code == 200 and em == ["08:00", "09:00", "10:00"])
code, sv = times("services", "consult")
check("services times: Tue 1-4 PM (the clinic's hours)", code == 200 and sv == ["13:00", "14:00", "15:00", "16:00"])
code, _x = times("services", "emergency")
check("a service of another form: refused (400)", code == 400)
BODY = {"first_name": "Ann", "last_name": "Lee", "birth_date": "1990-04-02", "phone": "+14165550199",
        "email": "ann@test.com", "gender": "Female", "notes": ""}
r = c.post("/scheduler/book_many", json={"form": "emergency", "appointments": [
    dict(BODY, type="emergency", date=TUE.isoformat(), time="09:00")]})
check("booking on the emergency form: its calendar, its team member",
      r.status_code == 200 and ghl.created and ghl.created[-1][:2] == ("CAL-EM", "U-EM"))
code, em = times("emergency", "emergency")
code2, sv = times("services", "consult")
check("the emergency booking takes 9 AM from the emergency form only",
      em == ["08:00", "10:00"] and sv == ["13:00", "14:00", "15:00", "16:00"])
r = c.post("/scheduler/book", json=dict(BODY, form="services", type="consult", date=TUE.isoformat(), time="14:00"))
check("booking one patient on the services form: its calendar", r.status_code == 200 and ghl.created[-1][:2] == ("CAL-SV", "U-SV"))
rows = json.load(open("bookings.json"))
check("the Bookings list says which form", [x.get("form") for x in rows] == ["Emergencies", "Our services"])

print("--- no forms yet / clinics with a practice system")
config.SCHEDULER_FORMS = []
r = c.get("/scheduler/config")
check("no forms: config says online booking isn't set up yet (503)",
      r.status_code == 503 and r.get_json()["error"] == "Online booking isn't set up yet.")
check("no forms: no times (503)", times(None, "consult")[0] == 503)
config.SCHEDULER_FORMS = []
config.PMS = "opendental"
with app.test_request_context():
    scheduler._use_form("emergency")
    check("Open Dental clinic with no forms: as before (all its services, its hours) (Part 2: forms apply once made)",
          scheduler._form("emergency") is None and len(scheduler._types()) == 3 and scheduler._windows(TUE) == [(780, 1020)])
config.PMS = "ghl_only"
config.SCHEDULER_FORMS = [EM, SV]

print("--- a form's calendar missing from CALENDAR_MAP (e.g. Setup step 3 saved again)")
config.CALENDAR_MAP = [{"op": "*", "name": "Operatory 1", "ghl_calendar_id": "CAL-SV", "ghl_user_id": "U-SV"}]
scheduler._busy_cache.clear()
read = scheduler._read_busy(TUE, TUE)
check("its busy times are still read (a booked time is never offered again)", "CAL-EM" in read and read["CAL-EM"])
code, em = times("emergency", "emergency")
check("so the emergency form still hides 9 AM", em == ["08:00", "10:00"])

print("--- Part 2: forms of an Open Dental clinic (chairs, not a calendar)")
config.PMS = "opendental"
config.CALENDAR_MAP = [{"op": 3, "name": "New Patient", "ghl_calendar_id": "CAL-3", "ghl_user_id": "U"},
                       {"op": 2, "name": "Post-OP", "ghl_calendar_id": "CAL-2", "ghl_user_id": "U"},
                       {"op": "*", "name": "Full schedule", "online": False, "ghl_calendar_id": "CAL-ALL", "ghl_user_id": "U"}]
config.SCHEDULER_OD_SCHEDULE_DAYS = [1]                      # Tuesdays follow the Open Dental schedule
real_od_windows = scheduler._od_windows
scheduler._od_windows = lambda day: [(540, 840)]             # Open Dental says 9 AM - 2 PM
MAIN = {"id": "main", "name": "Aroma", "title": "", "types": "*", "ops": [], "hours": None, "breaks": None}
EMG = {"id": "emergency", "name": "Emergencies", "title": "Emergencies", "types": ["emergency"], "ops": ["2"],
       "hours": {"1": [["08:00", "11:00"]]}, "breaks": None}
t0 = datetime.combine(TUE, datetime.min.time())
s10 = t0 + timedelta(hours=10)
free = {"CAL-3": [], "CAL-2": [], "CAL-ALL": []}
two_busy = {"CAL-3": [], "CAL-2": [(s10, s10 + timedelta(hours=1))], "CAL-ALL": []}
try:
    config.SCHEDULER_FORMS = []
    with app.test_request_context():
        scheduler._use_form(None)
        check("no forms: exactly as today (all services, Open Dental's Tuesday, the preferred chair first)",
              scheduler._form(None) is None and not scheduler._not_set_up() and len(scheduler._types()) == 3
              and scheduler._windows(TUE) == [(540, 840)]
              and scheduler._free_calendar(free, s10, s10 + timedelta(minutes=30), want_op="2")["ghl_calendar_id"] == "CAL-2"
              and scheduler._free_calendar(two_busy, s10, s10 + timedelta(minutes=30), want_op="2")["ghl_calendar_id"] == "CAL-3")
    check("no forms: the form's page answers as today (not 'not set up')", c.get("/scheduler/config").status_code == 200)
    config.SCHEDULER_FORMS = [MAIN, EMG]
    with app.test_request_context():
        scheduler._use_form(None)
        check("Form 1 (the current form): every service, Open Dental's Tuesday, any chair (preferred first), as today",
              scheduler._form(None)["id"] == "main" and len(scheduler._types()) == 3
              and scheduler._windows(TUE) == [(540, 840)]
              and scheduler._free_calendar(free, s10, s10 + timedelta(minutes=30), want_op="2")["ghl_calendar_id"] == "CAL-2"
              and scheduler._free_calendar(free, s10, s10 + timedelta(minutes=30), want_op="3")["ghl_calendar_id"] == "CAL-3")
        scheduler._use_form("emergency")
        check("the emergency form: its service only", [t["id"] for t in scheduler._types()] == ["emergency"])
        check("its own hours replace the Open Dental schedule's (Tue 8-11)", scheduler._windows(TUE) == [(480, 660)])
        check("it books chair 2 only, even when the visit's preferred chair is 3",
              scheduler._free_calendar(free, s10, s10 + timedelta(minutes=30), want_op="3")["ghl_calendar_id"] == "CAL-2")
        check("chair 2 busy: no time, never chair 3 instead",
              scheduler._free_calendar(two_busy, s10, s10 + timedelta(minutes=30)) is None)
    j = c.get("/scheduler/config?form=emergency").get_json()
    check("its page: only its service", [t["id"] for t in j["types"]] == ["emergency"] and j["form"] == "emergency")
finally:
    scheduler._od_windows = real_od_windows
    config.SCHEDULER_OD_SCHEDULE_DAYS = []
    config.PMS = "ghl_only"

print("--- Part 2: an Oryx clinic's form (its calendars)")
config.PMS = "oryx"
config.CALENDAR_MAP = [{"op": "provider:13", "name": "Dr. Sam", "ghl_calendar_id": "CAL-P13", "ghl_user_id": "U"},
                       {"op": "provider:14", "name": "Dr. Lee", "ghl_calendar_id": "CAL-P14", "ghl_user_id": "U"}]
config.SCHEDULER_FORMS = [{"id": "main", "name": "M", "title": "", "types": "*", "ops": [], "hours": None, "breaks": None},
                          {"id": "lee", "name": "Lee", "title": "Lee", "types": "*", "ops": ["provider:14"],
                           "hours": None, "breaks": None}]
busy13 = {"CAL-P13": [], "CAL-P14": [(s10, s10 + timedelta(hours=1))]}
try:
    with app.test_request_context():
        scheduler._use_form("lee")
        check("the Dr. Lee form books only Dr. Lee's calendar; busy there means no time",
              scheduler._free_calendar(busy13, s10, s10 + timedelta(minutes=30)) is None
              and scheduler._free_calendar(free | {"CAL-P13": [], "CAL-P14": []}, s10, s10 + timedelta(minutes=30))["ghl_calendar_id"] == "CAL-P14")
        scheduler._use_form("main")
        check("Form 1: any of its calendars, as today",
              scheduler._free_calendar(busy13, s10, s10 + timedelta(minutes=30))["ghl_calendar_id"] == "CAL-P13")
finally:
    config.PMS = "ghl_only"
    config.SCHEDULER_FORMS = [EM, SV]

print("--- Task 2: the widget names its form")
js = open(os.path.join(HERE, "scheduler_widget.js"), encoding="utf-8").read()
check("the widget reads its form from its own address (widget.js?form=...), letters, digits and - only",
      'searchParams.get("form")' in js and "replace(/[^a-z0-9-]/g" in js)
check("it opens in its own box (od-scheduler-<form>), or the old od-scheduler box for an old website code",
      '"od-scheduler-" + FORM' in js and 'getElementById("od-scheduler")' in js)
check("it names its form on config, times and booking",
      '"/config" + (FORM ? "?form="' in js and '(FORM ? "&form="' in js and "form: FORM" in js)
check("it shows the form's title, and the 'not set up' message", "c.title" in js and "c.error" in js)
page = c.get("/scheduler?form=emergency").get_data(as_text=True)
check("the form's own page loads the widget for that form, in its box",
      'src="scheduler/widget.js?form=emergency"' in page and 'id="od-scheduler-emergency"' in page)
page = c.get('/scheduler?form="><script>').get_data(as_text=True)
check("a strange form name never reaches the page", "<script>alert" not in page and '"><script>' not in page
      and 'src="scheduler/widget.js?form=script"' in page)

if failed:
    print(f"{failed} failed")
    sys.exit(1)
print("all passed")

"""Part 17 on the booking form (scheduler.py): a service with its own GHL calendar (Dec 3).
    python test_part17_scheduler.py
A booking-only clinic's form books each service into the service's own calendar when the form gives it one, else
into the form's calendar. Times are free when THAT calendar is free (never the other one)."""
import os
import sys
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_booking_forms.py"), encoding="utf-8").read()
exec(src.split('print("--- which form")')[0])            # a booking-only clinic: two forms, a fake GHL, Tuesday TUE

SV["svc_calendars"] = {"cleaning": {"ghl_calendar_id": "CAL-CL", "name": "Hygiene", "ghl_user_id": "U-CL"}}
config.CALENDAR_MAP = config.CALENDAR_MAP + [{"op": "*", "name": "Hygiene", "ghl_calendar_id": "CAL-CL",
                                              "ghl_user_id": "U-CL"}]
t0 = datetime.combine(TUE, datetime.min.time())
s13 = t0 + timedelta(hours=13)
print("--- which calendar")
with app.test_request_context():
    scheduler._use_form("services")
    busy = {"CAL-SV": [], "CAL-CL": []}
    check("cleaning (its own calendar): Hygiene, with its team member",
          (scheduler._free_calendar(busy, s13, s13 + timedelta(hours=1), type_id="cleaning") or {}).get("ghl_user_id")
          == "U-CL")
    check("consult (none of its own): the form's calendar",
          (scheduler._free_calendar(busy, s13, s13 + timedelta(minutes=30), type_id="consult") or {})
          .get("ghl_calendar_id") == "CAL-SV")
    busy = {"CAL-SV": [], "CAL-CL": [(s13, s13 + timedelta(hours=1))]}
    check("Hygiene busy: no time for cleaning, even with the form's calendar free",
          scheduler._free_calendar(busy, s13, s13 + timedelta(hours=1), type_id="cleaning") is None)
    check("... while consult is still free", scheduler._free_calendar(busy, s13, s13 + timedelta(minutes=30),
                                                                      type_id="consult") is not None)
    scheduler._use_form("emergency")
    check("another form without service calendars: as before",
          scheduler._free_calendar({"CAL-EM": []}, t0 + timedelta(hours=8), t0 + timedelta(hours=9),
                                   type_id="emergency")["ghl_calendar_id"] == "CAL-EM")

BODY = {"first_name": "Ann", "last_name": "Lee", "birth_date": "1990-04-02", "phone": "+14165550199",
        "email": "ann@test.com", "gender": "Female", "notes": ""}
print("--- the form's times and bookings")
config.CALENDAR_MAP = [c for c in config.CALENDAR_MAP if c["ghl_calendar_id"] != "CAL-CL"]   # even if missing there
scheduler._busy_cache.clear()
check("the service's calendar is read (its busy times count)", "CAL-CL" in scheduler._read_busy(TUE, TUE))
ghl.events.append({"id": "X", "calendarId": "CAL-CL", "startTime": (t0 + timedelta(hours=14)).isoformat(),
                   "endTime": (t0 + timedelta(hours=15)).isoformat(), "appointmentStatus": "confirmed"})
code, cl = times("services", "cleaning")
code2, co = times("services", "consult")
check("a visit on Hygiene at 2 PM: cleaning loses 2 PM, consult keeps it",
      code == 200 and "14:00" not in cl and "13:00" in cl and "14:00" in co)
r = c.post("/scheduler/book", json=dict(BODY, form="services", type="cleaning", date=TUE.isoformat(), time="15:00"))
check("booking a cleaning: into Hygiene, for its team member",
      r.status_code == 200 and ghl.created[-1][:2] == ("CAL-CL", "U-CL"))
r = c.post("/scheduler/book_many", json={"form": "services", "appointments": [
    dict(BODY, type="consult", date=TUE.isoformat(), time="16:00"),
    dict(BODY, first_name="Ben", type="cleaning", date=TUE.isoformat(), time="13:00")]})
check("booking a family: each service into its own calendar",
      r.status_code == 200 and [x[:2] for x in ghl.created[-2:]] == [("CAL-SV", "U-SV"), ("CAL-CL", "U-CL")])

if failed:
    print(f"{failed} failed")
    sys.exit(1)
print("\nALL PART 17 (BOOKING FORM) TESTS PASSED")

"""Booking-only clinics ("No practice system", PMS "ghl_only"): the program side. No network.

    python test_ghl_only.py

Design: docs/superpowers/specs/2026-12-01-booking-only-clinics-design.md
Plan:   docs/superpowers/plans/2026-12-01-booking-only-clinics.md (Part 1)
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import requests  # noqa: E402
import pms  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


def raises_404(fn):
    try:
        fn()
    except requests.HTTPError as e:
        return getattr(e.response, "status_code", None) == 404
    return False


print("--- Task 1: the clinic type and what it can do")
check("its own name, also written other ways",
      all(pms.name(v) == "ghl_only" for v in ("ghl_only", "GHL only", "ghl-only", "no pms", "No practice system",
                                              "booking only")))
check("an empty / none PMS still means Open Dental (unchanged)", pms.name("") == pms.name("none") == "opendental")
caps = pms.capabilities("ghl_only")
check("capabilities: no practice system, read-only, nothing polled",
      (caps.label, caps.writes_appointments, caps.pushes_events, caps.has_pms)
      == ("No practice system", False, True, False))
check("Open Dental and Oryx have a practice system",
      pms.capabilities("opendental").has_pms is True and pms.capabilities("oryx").has_pms is True)
check("no keys are required", pms.REQUIRED_SETTINGS.get("ghl_only") == [])
c = pms.make_client("ghl_only")
check("its client reads nothing", c.get_appointments("2026-12-01", "2026-12-31") == []
      and c.get_appointments("2026-12-01", "2026-12-31", offset=0, op=3) == []
      and c.get_patient(5) == {} and c.get_procedures_for_appointment(5) == [])
check("an appointment is never found (the usual 404)", raises_404(lambda: c.get_appointment(5)))
check("nothing to start in the background", pms.start(None, "ghl_only") is None)

print("--- Task 2: the booking form: the set hours, minus what is booked in the GHL calendar")
from datetime import date, datetime, timedelta  # noqa: E402
import config  # noqa: E402
import scheduler  # noqa: E402

config.PMS = "ghl_only"
config.GHL_TIMEZONE = "America/Chicago"
config.CALENDAR_MAP = [{"op": "*", "name": "Online booking", "ghl_calendar_id": "CAL"}]
config.SCHEDULER_HOURS = {1: [("13:00", "17:00")]}          # Tuesdays 1-5 PM
config.SCHEDULER_STEP_MINUTES = 60
config.SCHEDULER_OD_SCHEDULE_DAYS = [1]                       # ignored: no practice system
config.SCHEDULER_CLOSED_DATES = []
config.SCHEDULER_GAP_MINUTES = 0
TUE = date(2026, 12, 8)


class NoPmsSpy:
    asked = 0

    def get_appointments(self, *a, **k):
        NoPmsSpy.asked += 1
        return []


class FakeGHL:
    def __init__(self, events):
        self.events = events

    def get_calendar_events(self, calendar_id, start_ms, end_ms, user_id=None):
        return list(self.events)


EVENTS = [{"startTime": "2026-12-08T14:00:00-06:00", "endTime": "2026-12-08T15:00:00-06:00",
           "appointmentStatus": "confirmed", "title": "Ann - New Patient Exam"},
          {"startTime": "2026-12-08T15:00:00-06:00", "endTime": "2026-12-08T16:00:00-06:00",
           "appointmentStatus": "cancelled", "title": "Bob - New Patient Exam"}]
scheduler._clients = lambda: (NoPmsSpy(), FakeGHL(EVENTS))
scheduler._busy_cache.clear()
busy = scheduler._read_busy(TUE, TUE)
offered = [s.strftime("%H:%M") for s in scheduler._candidates(TUE, 60, datetime(2026, 1, 1), busy)
           if scheduler._free_calendar(busy, s, s + timedelta(minutes=60))]
check("Tuesday 1-5 PM with 2 PM booked: 1, 3 and 4 PM are offered (Patrice's example)",
      offered == ["13:00", "15:00", "16:00"])
check("a cancelled booking frees its time again", "15:00" in offered)
check("the hours come from the set hours, never the practice system's schedule", scheduler._od_schedule_days() == set())
check("no practice system is read", NoPmsSpy.asked == 0)
check("a day without set hours offers nothing", scheduler._candidates(date(2026, 12, 9), 60, datetime(2026, 1, 1), busy) == [])

print("--- Task 3: every booking gets its card in Appointment Booked (an open card is reused)")
import booking_card  # noqa: E402

config.GHL_PIPELINE_ID = "PIPE"
config.GHL_STAGE_ID_NEW_APPOINTMENT = "S_BOOKED"


class CardGHL:
    def __init__(self, opps=(), boom=False):
        self.opps, self.boom, self.created, self.calls = list(opps), boom, [], []
        booking_card._recent.clear()   # each case is a fresh server: no card remembered from the last one

    def search_opportunities_by_contact(self, contact_id, pipeline_id=None, status=None):
        self.calls.append(("search", contact_id, pipeline_id))
        return [o for o in self.opps if o.get("contactId") == contact_id]

    def create_opportunity(self, contact_id, name, monetary_value=0, source=None, custom_fields=None, stage_id=None):
        if self.boom:
            raise RuntimeError("GHL said no")
        self.created.append((contact_id, name, stage_id, source))
        o = {"id": f"OPP{len(self.created)}", "contactId": contact_id, "status": "open", "pipelineStageId": stage_id}
        self.opps.append(o)
        return o


logged = []
booking_card.log = logged.append
g = CardGHL()
check("no card yet: one made in Appointment Booked, from the online booking",
      booking_card.ensure_card(g, "C1", "Ann Lee") == "OPP1"
      and g.created == [("C1", "Ann Lee", "S_BOOKED", "Online booking")] and g.calls[0][2] == "PIPE")
g = CardGHL([{"id": "OLD", "contactId": "C1", "status": "open", "pipelineStageId": "S_TREAT"}])
check("an open card (even further along, e.g. Treatment Started) is reused and not moved",
      booking_card.ensure_card(g, "C1", "Ann Lee") == "OLD" and g.created == [])
g = CardGHL([{"id": "WON", "contactId": "C1", "status": "won"}])
check("a won / lost card isn't reused: a new booking gets a new card",
      booking_card.ensure_card(g, "C1", "Ann Lee") == "OPP1")
config.GHL_PIPELINE_ID = ""
g = CardGHL()
check("no pipeline set: no card, no GHL call, never an error", booking_card.ensure_card(g, "C1", "Ann") is None
      and g.calls == [] and any("pipeline" in l for l in logged))
config.GHL_PIPELINE_ID = "PIPE"
check("GHL refusing: None and a log line, never an error",
      booking_card.ensure_card(CardGHL(boom=True), "C1", "Ann") is None and any("GHL said no" in l for l in logged))
check("no contact: nothing", booking_card.ensure_card(CardGHL(), "", "Ann") is None)
import ast  # noqa: E402
src = open(os.path.join(HERE, "scheduler.py"), encoding="utf-8").read()
check("scheduler_book_many finishes each booking with _after_booking", "_after_booking(ghl, *one)" in src.split("def scheduler_book_many")[1].split("\ndef ")[0])
tree = ast.parse(src)
for fn in ("scheduler_book", "_after_booking"):      # _after_booking: what scheduler_book_many does for each booking
    node = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == fn)
    check(f"{fn} makes the card for a booking-only clinic", "_card_for_booking(" in ast.get_source_segment(src, node))
calls = []
real = booking_card.ensure_card
booking_card.ensure_card = lambda ghl, cid, name: calls.append((cid, name)) or "X"
try:
    scheduler._card_for_booking(object(), "C9", {"first": "Ann", "last": "Lee"})
    config.PMS = "opendental"
    scheduler._card_for_booking(object(), "C9", {"first": "Ann", "last": "Lee"})
    config.PMS = "oryx"
    scheduler._card_for_booking(object(), "C9", {"first": "Ann", "last": "Lee"})
finally:
    config.PMS = "ghl_only"
    booking_card.ensure_card = real
check("only a booking-only clinic gets the card at booking time (Open Dental / Oryx unchanged)",
      calls == [("C9", "Ann Lee")])

print("--- Task 9: each online booking is listed for the clinic (bookings.json: when, visit, name)")
import json  # noqa: E402
import tempfile  # noqa: E402
from datetime import datetime  # noqa: E402
here = os.getcwd()
os.chdir(tempfile.mkdtemp())   # the clinic's own folder
try:
    booking_card.ensure_card = lambda ghl, cid, name: "X"
    config.PMS = "ghl_only"
    scheduler._card_for_booking(object(), "C9", {"first": "Ann", "last": "Lee"}, datetime(2026, 12, 8, 14, 0), "Cleaning")
    rows = json.load(open("bookings.json"))
    check("a booking-only clinic's online booking is listed: when, visit type, name (nothing else)",
          len(rows) == 1 and rows[0]["when"] == "2026-12-08T14:00" and rows[0]["type"] == "Cleaning"
          and rows[0]["name"] == "Ann Lee" and set(rows[0]) == {"when", "type", "name", "at"})
    for i in range(booking_card.MAX_BOOKINGS + 5):
        booking_card.record(datetime(2027, 1, 1), "Cleaning", f"P{i}")
    rows = json.load(open("bookings.json"))
    check("the list keeps the latest MAX_BOOKINGS only", len(rows) == booking_card.MAX_BOOKINGS and rows[-1]["name"].endswith(
        str(booking_card.MAX_BOOKINGS + 4)))
    os.remove("bookings.json")
    config.PMS = "opendental"
    scheduler._card_for_booking(object(), "C9", {"first": "Ann", "last": "Lee"}, datetime(2026, 12, 8, 14, 0), "Cleaning")
    check("an Open Dental clinic keeps no such list (its bookings are in Open Dental)", not os.path.exists("bookings.json"))
finally:
    config.PMS = "ghl_only"
    booking_card.ensure_card = real
    os.chdir(here)
for fn in ("scheduler_book", "_after_booking"):      # _after_booking: what scheduler_book_many does for each booking
    node = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == fn)
    check(f"{fn} passes the time and the visit type for the list",
          "_card_for_booking(ghl, contact_id, f, start, t[\"name\"], event_id)" in ast.get_source_segment(src, node))

if failed:
    print(f"{failed} failed")
    sys.exit(1)
print("all passed")

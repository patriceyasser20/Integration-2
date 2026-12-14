"""A service books only into its preferred chair, with two switches (Dec 14, Patrice):  python test_preferred_chair_only.py
Before, a service tried its preferred chair first and went to any other free chair when that one was busy (Nicolas's
Dental Emergency, preferred Operatory 2, landed in Operatory 1). Now: preferred chair busy -> that time isn't offered
and can't be booked. "Any chair" (no preferred chair) books into any free chair as before. A preferred chair that
isn't bookable online any more (taken out of the map, or "online": false) falls back to any chair, so the service
never disappears from the form. Booking-only clinics' forms are not touched.
Switches (Dec 14, 10:13 AM): per service "Only this chair" (on by default); off -> "If busy, move to" a chair the
clinic picks (or any free chair). Per clinic "Allow double booking" (PREVENT_DOUBLE_BOOKING false): a busy time is
still offered and booked into the service's chair (its preferred one, else the first chair)."""
import os
import sys
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import config  # noqa: E402
import scheduler  # noqa: E402

fails = []


def check(name, ok):
    print(("PASS " if ok else "FAIL ") + name)
    if not ok:
        fails.append(name)


def cal_of(busy, s, e, want_op=None, type_id=None):
    c = scheduler._free_calendar(busy, s, e, want_op, type_id)
    return c and c["ghl_calendar_id"]


s, e = datetime(2026, 12, 15, 13, 0), datetime(2026, 12, 15, 13, 30)
saved = (config.CALENDAR_MAP, getattr(config, "PMS", None), scheduler._cur_form)
saved_dbl = getattr(config, "PREVENT_DOUBLE_BOOKING", True)
try:
    config.PMS = "opendental"
    config.CALENDAR_MAP = [{"op": 1, "ghl_calendar_id": "OP1"}, {"op": 2, "ghl_calendar_id": "OP2"},
                           {"op": 3, "ghl_calendar_id": "OP3"}, {"op": 9, "ghl_calendar_id": "HYG", "online": False}]
    scheduler._cur_form = lambda: {"id": "main", "ops": [], "types": "*"}     # an Open Dental clinic's form
    op2_busy = {"OP2": [(s, e)]}
    print("--- Open Dental")
    check("preferred chair free: books into it", cal_of({}, s, e, want_op="2") == "OP2")
    check("preferred chair 2 busy: NOT moved to chair 1 (Nicolas's case), the time is not free",
          cal_of(op2_busy, s, e, want_op="2") is None)
    check("...the same when the preferred chair comes as a number", cal_of(op2_busy, s, e, want_op=2) is None)
    check("other chairs busy, preferred free: books into the preferred one",
          cal_of({"OP1": [(s, e)], "OP3": [(s, e)]}, s, e, want_op="2") == "OP2")
    check("Any chair (no preferred chair): any free chair, as before",
          cal_of(op2_busy, s, e) == "OP1" and cal_of({"OP1": [(s, e)]}, s, e, want_op="") == "OP2")
    check("preferred chair no longer in the map: any free chair (the service doesn't vanish)",
          cal_of({}, s, e, want_op="7") == "OP1")
    check("preferred chair not bookable online (hygiene, online false): any free chair",
          cal_of({}, s, e, want_op="9") == "OP1")
    held = scheduler._with_holds({"OP1": [], "OP2": [], "OP3": []}, [(s, e)], "2")
    check("a held time (another patient on the same booking) uses up the preferred chair only",
          held["OP2"] == [(s, e)] and held["OP1"] == [] and
          scheduler._free_calendar(held, s, e, "2") is None)

    print("--- the service's switch: Only this chair OFF -> If busy, move to")
    config.SCHEDULER_TYPES = [{"id": "emergency", "name": "Dental Emergency", "minutes": 30, "op": 2,
                               "op_only": False, "op_else": 3},
                              {"id": "anyfree", "name": "Cleaning", "minutes": 30, "op": 2, "op_only": False},
                              {"id": "strict", "name": "Exam", "minutes": 30, "op": 2}]
    check("chair 2 busy, move to chair 3: chair 3", cal_of(op2_busy, s, e, "2", "emergency") == "OP3")
    check("chair 2 busy AND chair 3 busy: not chair 1 (only the chair picked)",
          cal_of({"OP2": [(s, e)], "OP3": [(s, e)]}, s, e, "2", "emergency") is None)
    check("chair 2 free: still chair 2 first", cal_of({}, s, e, "2", "emergency") == "OP2")
    check("move to 'Any free chair': the first free one", cal_of(op2_busy, s, e, "2", "anyfree") == "OP1")
    check("no switch saved yet (older services): only the preferred chair", cal_of(op2_busy, s, e, "2", "strict") is None)

    print("--- the clinic's switch: Allow double booking")
    config.PREVENT_DOUBLE_BOOKING = False
    check("allowed: the busy preferred chair is booked anyway (two appointments at once)",
          cal_of(op2_busy, s, e, "2", "strict") == "OP2")
    check("allowed: a free chair to move to still comes before double booking",
          cal_of(op2_busy, s, e, "2", "emergency") == "OP3")
    check("allowed, every chair busy, Any chair: the first chair",
          cal_of({"OP1": [(s, e)], "OP2": [(s, e)], "OP3": [(s, e)]}, s, e) == "OP1")
    config.PREVENT_DOUBLE_BOOKING = True
    check("not allowed (the default): the busy chair isn't booked", cal_of(op2_busy, s, e, "2", "strict") is None)
    del config.SCHEDULER_TYPES

    print("--- Oryx (preferred calendar)")
    config.PMS = "oryx"
    check("preferred calendar busy: not offered", cal_of(op2_busy, s, e, want_op="2") is None)
    check("preferred calendar free: books there", cal_of({"OP1": [(s, e)]}, s, e, want_op="2") == "OP2")

    print("--- booking-only clinic (not touched)")
    config.PMS = "ghl_only"
    scheduler._cur_form = lambda: {"id": "bk", "calendar": {"ghl_calendar_id": "CB"}, "types": ["x"]}
    check("its form's own calendar, whatever the service says", cal_of({}, s, e, want_op="2") == "CB")
finally:
    config.CALENDAR_MAP, config.PMS, scheduler._cur_form = saved
    config.PREVENT_DOUBLE_BOOKING = saved_dbl

print("--- the form editor's wording")
html = open(os.path.join(HERE, "dashboard", "templates", "booking_form.html"), encoding="utf-8").read()
check("says each service books only into its preferred chair; Any chair = whichever is free",
      "tries its preferred" not in html and "Each service books only into its preferred {{ 'calendar' if oryx else 'chair' }}"
      " (Any {{ 'calendar' if oryx else 'chair' }}: whichever is free)." in html
      and "to pick where its bookings move when that one is busy" in html)

print("--- Setup: the Save bar keeps a gap above the next box (Remove this clinic)")
body = open(os.path.join(HERE, "dashboard", "templates", "_booking_body.html"), encoding="utf-8").read()
import re  # noqa: E402
sb = re.search(r"\.savebar\{([^}]*)\}", body)
check("the Save bar has the same 18px below it as every card", sb is not None and "margin-bottom:18px" in sb.group(1))

print("\n" + ("all passed" if not fails else f"{len(fails)} FAILED"))
sys.exit(1 if fails else 0)

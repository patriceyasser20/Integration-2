"""Only the preferred calendar (Dec 2, part 13):  python test_part13.py
The form editor's list of calendars (Oryx) / chairs (Open Dental) at the bottom is gone: a form books into any of
the clinic's calendars or chairs bookable online, each service's preferred one tried first."""
import json
import os
import re
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_booking_forms_od_screen.py"), encoding="utf-8").read()
exec(src.split("before = {k: st()[k]")[0])          # an Open Dental clinic (od100001) on the dashboard, boss signed in
import config  # noqa: E402
import scheduler  # noqa: E402

ed = a.get(base + "/forms/new").get_data(as_text=True)
assert not re.search(r'name="op_\d+"', ed) and "this form's bookings go into them" not in ed
head = ed.split('class="small muted"><th></th>')[1].split("</tr>")[0]
assert ">Preferred chair</th>" in head                                   # the only choice: per service
assert 'name="svc_op_np-exam"' in ed
print("ok  editor: no chairs / calendars list; each service's preferred chair stays")

r = save(base + "/forms/new", title="Kids", hours_mode="clinic", **{"type_np-exam": "1"}, op_2="1")   # an old field
assert r.status_code == 302
fm = [x for x in json.loads(st()["CFG_SCHEDULER_FORMS"]) if x["id"] == "kids"][0]
assert fm["ops"] == []                                                   # every chair bookable online
page = a.get(base).get_data(as_text=True)
assert "every bookable chair" not in page and "chairs:" not in page.split('id="forms"')[1]
print("ok  saved: the form uses every chair bookable online")

# the booking form: a form saved before with chairs listed now uses every chair too (its service's preferred first)
config.CALENDAR_MAP = [{"op": 2, "ghl_calendar_id": "C2"}, {"op": 3, "ghl_calendar_id": "C3"}]
config.PMS = "opendental"
scheduler._cur_form = lambda: {"id": "old", "ops": ["2"], "types": "*"}
s, e = datetime(2026, 12, 7, 9, 0), datetime(2026, 12, 7, 10, 0)
assert scheduler._free_calendar({"C2": [(s, e)]}, s, e)["ghl_calendar_id"] == "C3"       # chair 2 busy: chair 3
assert scheduler._free_calendar({}, s, e, want_op=3)["ghl_calendar_id"] == "C3"          # preferred first
assert scheduler._free_calendar({}, s, e)["ghl_calendar_id"] == "C2"
scheduler._cur_form = lambda: {"id": "bk", "calendar": {"ghl_calendar_id": "CB"}, "types": ["x"]}   # booking-only
config.PMS = "ghl_only"
assert scheduler._free_calendar({}, s, e)["ghl_calendar_id"] == "CB"                      # unchanged
print("ok  booking form: every chair / calendar, the service's preferred first (older forms too)")
print("\nALL PART 13 TESTS PASSED")

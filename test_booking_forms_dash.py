"""Several booking forms per booking-only clinic: the dashboard side (the model in dashboard/booking_forms.py and
the Forms screen). A fake GHL, a local SQLite vault, nothing real touched.

    python test_booking_forms_dash.py

Spec: docs/superpowers/specs/2026-12-01-booking-forms-design.md
Plan: docs/superpowers/plans/2026-12-01-booking-forms.md (Part B)
"""
import json
import os
import sys

from werkzeug.datastructures import MultiDict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from dashboard import booking_forms as bf  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


print("--- Task 3: the forms model")
check("a form id from its name", bf.make_id("Emergencies!", set()) == "emergencies")
check("a taken id gets -2", bf.make_id("Emergencies", {"emergencies"}) == "emergencies-2")
check("an empty name still gets an id", bf.make_id("!!", set()) == "form")
CATALOG = [{"id": "emergency", "name": "Dental Emergency", "minutes": 30, "icon": "alert"},
           {"id": "cleaning", "name": "Cleaning", "minutes": 60, "icon": "tooth"}]
CALS = {"CAL-EM": {"name": "Emergencies", "user": "U-1", "team": ["U-1", "U-3"]},
        "CAL-0": {"name": "Nobody", "user": "", "team": []}}
OK = {"name": "Emergencies", "title": "Book an emergency visit", "color": "#c0392b", "calendar": "CAL-EM",
      "type_emergency": "1", "hours_mode": "clinic"}


def parse(**kw):
    data = dict(OK, **kw)
    return bf.parse(MultiDict({k: v for k, v in data.items() if v is not None}), CATALOG, CALS, None, set())


rec, cat, err = parse()
check("a good form", err is None and rec == {
    "id": "emergencies", "name": "Emergencies", "title": "Book an emergency visit", "color": "#c0392b",
    "types": ["emergency"], "calendar": {"ghl_calendar_id": "CAL-EM", "name": "Emergencies", "ghl_user_id": "U-1"},
    "hours": None, "assign": ""} and cat == CATALOG)
for what, kw, word in (("no name", {"name": ""}, "name"),
                       ("no service", {"type_emergency": None}, "service"),
                       ("no calendar", {"calendar": ""}, "calendar"),
                       ("a calendar not in GHL", {"calendar": "CAL-X"}, "calendar"),
                       ("a calendar with no team member", {"calendar": "CAL-0"}, "team member"),
                       ("its own hours, none open", {"hours_mode": "own"}, "open"),
                       ("its own hours, closing before opening",
                        {"hours_mode": "own", "open_1": "1", "from_1": "11:00", "to_1": "08:00"}, "before"),
                       ("a bad colour", {"color": "red;x"}, "colour")):
    _r, _c, err = parse(**kw)
    check(f"refused: {what}", err is not None and word in err.lower())
rec, cat, err = parse(hours_mode="own", open_1="1", from_1="08:00", to_1="11:00")
check("its own hours: kept per weekday (0 = Monday)", err is None and rec["hours"] == {"1": [["08:00", "11:00"]]})
rec, cat, err = parse(new_name_0="Toothache", new_min_0="45", new_icon_0="alert")
check("a typed service: added to the clinic's services with a new id, and on this form",
      err is None and rec["types"] == ["emergency", "toothache"]
      and cat[-1] == {"id": "toothache", "name": "Toothache", "minutes": 45, "icon": "alert"} and len(cat) == 3)
for what, kw in (("minutes too short", {"new_name_0": "X", "new_min_0": "2", "new_icon_0": "tooth"}),
                 ("an icon that isn't one of the four", {"new_name_0": "X", "new_min_0": "30", "new_icon_0": "star"})):
    _r, _c, err = parse(**kw)
    check(f"refused: a typed service with {what}", err is not None)
_r, cat2, err = parse(new_name_0="cleaning", new_min_0="30", new_icon_0="tooth")
check("a typed service named like an existing one: the existing one is used (no duplicate)",
      err is None and len(cat2) == 2 and _r["types"] == ["emergency", "cleaning"])
USERS = {"U-1": "Dr. Amal", "U-2": "Front Desk", "U-3": "Hygienist"}
rec3, _c, err = bf.parse(MultiDict(dict(OK, assign="U-3")), CATALOG, CALS, None, set(), USERS)
check("assign bookings to a chosen user on the calendar's team",
      err is None and rec3["assign"] == "U-3" and rec3["calendar"]["ghl_user_id"] == "U-3")
_r, _c, err = bf.parse(MultiDict(dict(OK, assign="U-2")), CATALOG, CALS, None, set(), USERS)
check("refused: a user who isn't on the calendar's team (GHL would refuse), named in the reason",
      err is not None and "Front Desk" in err and "team" in err)
_r, _c, err = bf.parse(MultiDict(dict(OK, assign="U-404")), CATALOG, CALS, None, set(), USERS)
check("refused: someone who isn't a user of the sub-account", err is not None and "user" in err)
old = dict(rec, id="emergencies")
rec2, _c, err = bf.parse(MultiDict(dict(OK, name="Urgent care")), CATALOG, CALS, old, {"emergencies"})
check("editing keeps the form's id (it is in the website code)", err is None and rec2["id"] == "emergencies")
forms = [rec, dict(rec, id="services", calendar={"ghl_calendar_id": "CAL-EM", "name": "Emergencies", "ghl_user_id": "U-1"})]
st = bf.settings_for(forms, cat)
check("settings: the forms, the services, and CALENDAR_MAP = the forms' calendars (each once)",
      json.loads(st["CFG_SCHEDULER_FORMS"]) == forms and json.loads(st["CFG_SCHEDULER_TYPES"]) == cat
      and json.loads(st["CFG_CALENDAR_MAP"]) == [{"op": "*", "name": "Emergencies", "ghl_calendar_id": "CAL-EM",
                                                   "ghl_user_id": "U-1"}])
check("load: the saved forms, [] when none or broken",
      bf.load({"CFG_SCHEDULER_FORMS": st["CFG_SCHEDULER_FORMS"]}) == forms and bf.load({}) == []
      and bf.load({"CFG_SCHEDULER_FORMS": "not json"}) == [])
e = bf.embed("https://profound-connector.onrender.com", "bk514768", "emergencies")
check("the form's link and website code", e == {
    "link": "https://profound-connector.onrender.com/c/bk514768/scheduler?form=emergencies",
    "code": '<div id="od-scheduler-emergencies"></div>\n'
            '<script src="https://profound-connector.onrender.com/c/bk514768/scheduler/widget.js?form=emergencies"></script>'})

if failed:
    print(f"{failed} failed")
    sys.exit(1)
print("all passed")

"""Several booking forms per booking-only clinic: the dashboard side (the model in dashboard/booking_forms.py and
the Forms screen). A fake GHL, a local SQLite vault, nothing real touched.

    python test_booking_forms_dash.py

Spec: docs/superpowers/specs/2026-12-01-booking-forms-design.md
Plan: docs/superpowers/plans/2026-12-01-booking-forms.md (Part B)
"""
import json
import os
import re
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
OK = {"title": "Emergencies", "calendar": "CAL-EM", "type_emergency": "1", "hours_mode": "clinic"}


def parse(**kw):
    data = dict(OK, **kw)
    return bf.parse(MultiDict({k: v for k, v in data.items() if v is not None}), CATALOG, CALS, None, set())


rec, cat, err = parse()
check("a good form: one title (also its name in the dashboard), the clinic's colour", err is None and rec == {
    "id": "emergencies", "name": "Emergencies", "title": "Emergencies", "color": "",
    "types": ["emergency"], "calendar": {"ghl_calendar_id": "CAL-EM", "name": "Emergencies", "ghl_user_id": "U-1"},
    "hours": None, "breaks": None, "assign": ""} and cat == CATALOG)
for what, kw, word in (("no title", {"title": ""}, "title"),
                       ("no service", {"type_emergency": None}, "service"),
                       ("no calendar", {"calendar": ""}, "calendar"),
                       ("a calendar not in GHL", {"calendar": "CAL-X"}, "calendar"),
                       ("a calendar with no team member", {"calendar": "CAL-0"}, "team member"),
                       ("its own hours, none open", {"hours_mode": "own"}, "open"),
                       ("its own hours, closing before opening",
                        {"hours_mode": "own", "open_1": "1", "from_1": "11:00", "to_1": "08:00"}, "before"),
                       ("an existing service's minutes too long", {"min_emergency": "600"}, "minutes"),
                       ("an existing service's icon unknown", {"icon_emergency": "star"}, "icon")):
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
_r, cat3, err = parse(min_emergency="45", icon_emergency="checkup", min_cleaning="50")
check("a standard service's minutes and icon can be changed (for every form using it)",
      err is None and cat3[0] == {"id": "emergency", "name": "Dental Emergency", "minutes": 45, "icon": "checkup"}
      and cat3[1]["minutes"] == 50 and CATALOG[0]["minutes"] == 30)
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
rec2, _c, err = bf.parse(MultiDict(dict(OK, title="Urgent care")), CATALOG, CALS, old, {"emergencies"})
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
check("the form's link and website code (and the Lovable / React code: test_part5.py)", {k: e[k] for k in ("link", "code")} == {
    "link": "https://profound-connector.onrender.com/c/bk514768/scheduler?form=emergencies",
    "code": '<div id="od-scheduler-emergencies"></div>\n'
            '<script src="https://profound-connector.onrender.com/c/bk514768/scheduler/widget.js?form=emergencies"></script>'})

from dashboard import booking as dbooking  # noqa: E402
js = open(os.path.join(HERE, "scheduler_widget.js"), encoding="utf-8").read()
widget_icons = set(re.findall(r'^\s{4}"?([a-z-]+)"?: \'<', js[js.index("var ICONS"):js.index("function icon(")], re.M))
check("more pictures: at least 12, the same set in the dashboard and on the booking form",
      len(bf.ICON_SVG) >= 12 and set(bf.ICON_SVG) == widget_icons == set(dict(bf.ICONS))
      and dbooking.ICONS == bf.ICONS)

print("--- a form's own hours: an excluded time per day (Dec 2: instead of one lunch break)")
OWN = dict(hours_mode="own", open_0="1", from_0="09:00", to_0="17:00")
rec_b, _c, err = parse(**OWN, ex_from_0="12:00", ex_to_0="13:00")
check("an excluded time: saved on the form, for its day", err is None and rec_b["breaks"] == {"0": [["12:00", "13:00"]]})
rec_n, _c, err = parse(**OWN)
check("none given: no break", err is None and rec_n["breaks"] is None)
rec_c, _c, err = parse(hours_mode="clinic", ex_from_0="12:00", ex_to_0="13:00")
check("the clinic's hours: the clinic's Exclude times apply, none on the form", err is None and rec_c["breaks"] is None)
for what, kw in (("ending before it starts", {"ex_from_0": "13:00", "ex_to_0": "12:00"}),
                 ("a time that isn't hh:mm", {"ex_from_0": "noon", "ex_to_0": "13:00"})):
    _r, _c, err = parse(**OWN, **kw)
    check(f"refused: an excluded time {what}", err is not None and "Monday" in err)
check("the hours GHL gets: the lunch break cut out of each day",
      bf.minus_breaks({"0": [["09:00", "17:00"]], "5": [["09:00", "14:00"]], "6": [["12:00", "13:00"]]},
                      [["12:00", "13:00"]]) == {"0": [["09:00", "12:00"], ["13:00", "17:00"]],
                                                "5": [["09:00", "12:00"], ["13:00", "14:00"]]})
check("per day too: only that day's hours are cut",
      bf.minus_breaks({"0": [["09:00", "17:00"]], "1": [["09:00", "17:00"]]}, {"1": [["12:00", "13:00"]]})
      == {"0": [["09:00", "17:00"]], "1": [["09:00", "12:00"], ["13:00", "17:00"]]})
check("no break: the hours unchanged", bf.minus_breaks({"0": [["09:00", "17:00"]]}, None) == {"0": [["09:00", "17:00"]]})

print("--- Part 2: forms of an Open Dental clinic (chairs mode)")
OD_CATALOG = [{"id": "np-exam", "name": "New Patient Exam", "minutes": 60, "icon": "user-plus", "op": 3, "codes": ["D0150"]},
              {"id": "emergency-exam", "name": "Emergency Exam", "minutes": 60, "icon": "alert", "op": 2}]


def odparse(old=None, **kw):
    data = dict({"title": "Emergencies", "type_emergency-exam": "1", "hours_mode": "clinic"}, **kw)
    return bf.parse(MultiDict({k: v for k, v in data.items() if v is not None}), OD_CATALOG, {}, old, {"main"},
                    mode="chairs", bookable=["3", "2"])


rec, cat, err = odparse(op_2="1")
check("a form with its chairs: no calendar needed, its chair(s) saved",
      err is None and rec["ops"] == ["2"] and rec["types"] == ["emergency-exam"] and "calendar" not in rec
      and cat == OD_CATALOG)
rec, _c, err = odparse()
check("no chair ticked: every bookable chair (as today)", err is None and rec["ops"] == [])
rec, _c, err = odparse(all_types="1")
check("'All visit types': every visit type, new ones included", err is None and rec["types"] == "*")
_r, _c, err = odparse(op_9="1")
check("refused: a chair that isn't bookable online", err is not None and "chair" in err.lower())
_r, cat2, err = odparse(**{"type_emergency-exam": None})
check("refused: no service", err is not None and "service" in err.lower())
_r, cat3, err = odparse(new_name_0="Toothache", new_min_0="45", new_icon_0="alert", min_emergency_exam="10",
                        **{"min_emergency-exam": "15", "icon_emergency-exam": "tooth"})
check("as on a booking-only form (Dec 2): minutes and pictures changed here, a typed service added; chair and codes kept",
      err is None and cat3[0] == OD_CATALOG[0]
      and cat3[1] == dict(OD_CATALOG[1], minutes=15, icon="tooth")
      and cat3[2] == {"id": "toothache", "name": "Toothache", "minutes": 45, "icon": "alert"}
      and _r["types"] == ["emergency-exam", "toothache"] and OD_CATALOG[1]["minutes"] == 60)
f1 = bf.form1("Aroma Dental")
check("Form 1: today's form (every visit type, every chair, the clinic's hours, no title, no break)",
      f1 == {"id": "main", "name": "Aroma Dental (the current form)", "title": "", "color": "", "types": "*", "ops": [],
             "hours": None, "breaks": None})
rec, _c, err = odparse(old=f1, title="Our services", all_types="1")
check("editing Form 1 keeps its id 'main'", err is None and rec["id"] == "main")
st = bf.settings_for([f1, rec], [], chairs=True)
check("saving an Open Dental clinic's forms, services unchanged: only its forms (never its chairs' calendars)",
      set(st) == {"CFG_SCHEDULER_FORMS"} and json.loads(st["CFG_SCHEDULER_FORMS"])[0]["id"] == "main")
st = bf.settings_for([f1, rec], cat3, chairs=True)
check("... services changed on the form: its forms and visit types, still never its chairs' calendars",
      set(st) == {"CFG_SCHEDULER_FORMS", "CFG_SCHEDULER_TYPES"} and json.loads(st["CFG_SCHEDULER_TYPES"]) == cat3)

if failed:
    print(f"{failed} failed")
    sys.exit(1)
print("all passed")

"""A booking-only clinic's services can be renamed and removed, as on an Open Dental / Oryx clinic's form (Dec 3,
part 16):  python test_part16.py
Demo Dental's form editor gets what Mississauga's has: each service's name in a box (changed for every form using
it) and the trash icon (taken off every form, after 'Yes, remove them from every form'). The name boxes are wide
enough for a whole name on both."""
import json
import os
import re
import sys

from werkzeug.datastructures import MultiDict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_booking_forms_screen.py"), encoding="utf-8").read()
exec(src.split('print("--- Task 4: the Forms section")')[0])   # a booking-only clinic (bk100001), boss signed in
from dashboard import booking_forms as bf  # noqa: E402

CATALOG = [{"id": "emergency", "name": "Dental Emergency", "minutes": 30, "icon": "alert"},
           {"id": "cleaning", "name": "Cleaning", "minutes": 60, "icon": "tooth"},
           {"id": "test", "name": "test", "minutes": 10, "icon": "brush"}]
GCALS = {"CAL-EM": {"name": "Emergencies", "user": "U-1", "team": ["U-1"]}}
OK = {"title": "Emergencies", "type_emergency": "1", "hours_mode": "clinic",   # Dec 3: each service its calendar
      "svc_cal_emergency": "CAL-EM", "svc_cal_cleaning": "CAL-EM", "svc_cal_test": "CAL-EM", "new_svccal_0": "CAL-EM"}
ALLCAL = {f"svc_cal_{i}": "CAL-EM" for i in ("cosmetic", "emergency", "aligners", "np-adult", "np-child", "np-exam")}


def parse(**kw):
    data = dict(OK, **kw)
    return bf.parse(MultiDict({k: v for k, v in data.items() if v is not None}), CATALOG, GCALS, None, set())


print("--- the form: rename a service")
rec, cat, err = parse(name_emergency="  Urgent   Visit ")
check("a service renamed on the form: its new name (for every form using it), id unchanged",
      err is None and cat[0] == dict(CATALOG[0], name="Urgent Visit") and CATALOG[0]["name"] == "Dental Emergency")
rec, cat, err = parse()
check("no name sent (an older page): the names stay", err is None and [t["name"] for t in cat] ==
      ["Dental Emergency", "Cleaning", "test"])
_r, _c, err = parse(name_cleaning="  ")
check("refused: an empty name (the trash icon takes a service off)", err is not None and "name" in err
      and "trash" in err)
_r, _c, err = parse(name_cleaning="dental emergency")
check("refused: two services with the same name", err is not None and "Dental Emergency" in err.title())

print("--- the form: remove a service (the trash icon)")
_r, _c, err = parse(remove_test="1")
check("refused without 'Yes, remove them from every form'", err is not None and "Yes, remove them" in err)
rec, cat, err = parse(remove_test="1", confirm_remove="1", type_test="1")
check("removed: off the clinic's services and off this form",
      err is None and [t["id"] for t in cat] == ["emergency", "cleaning"] and rec["types"] == ["emergency"])
_r, _c, err = parse(remove_emergency="1", confirm_remove="1")
check("refused: the form's only service removed", err is not None and "service" in err.lower())
_r, _c, err = parse(remove_emergency="1", remove_cleaning="1", remove_test="1", confirm_remove="1")
check("refused: every service removed", err is not None and "at least one service" in err)
rec, cat, err = parse(remove_test="1", confirm_remove="1", new_name_0="test", new_min_0="15", new_icon_0="tooth")
check("removed, and a new one typed with its name: a new service with a new id (other forms never get it)",
      err is None and [(t["id"], t["minutes"]) for t in cat if t["name"] == "test"] == [("test-2", 15)]
      and rec["types"] == ["emergency", "test-2"])

OD = [{"id": "np-exam", "name": "New Patient Exam", "minutes": 60, "icon": "user-plus", "op": 3},
      {"id": "emergency-exam", "name": "Emergency Exam", "minutes": 60, "icon": "alert"}]
rec, cat, err = bf.parse(MultiDict({"title": "Kids", "hours_mode": "clinic", "type_np-exam": "1",
                                    "remove_emergency-exam": "1", "confirm_remove": "1",
                                    "new_name_0": "Emergency Exam", "new_min_0": "30", "new_icon_0": "alert"}),
                         OD, {}, None, {"main"}, mode="chairs", bookable=["3"])
check("the same on an Open Dental / Oryx form: a removed service's id is never reused",
      err is None and [t["id"] for t in cat] == ["np-exam", "emergency-exam-2"])

print("--- the editor")
ed = a.get(base + "/forms/new").get_data(as_text=True)
rows = re.findall(r'<tr class="svc-row" data-id="([^"]+)">(.*?)</tr>', ed, re.S)
check("each service: its name in a box, and a trash icon (remove from every form)",
      len(rows) == 6 and all(f'name="name_{i}"' in r and f'name="remove_{i}"' in r for i, r in rows)
      and 'value="New Patient Exam and Cleaning (Adult)"' in ed)
check("... with 'Yes, remove them from every form' (shown once a trash icon is on)",
      'name="confirm_remove"' in ed and "Yes, remove them from every form" in ed)
check("the name boxes are wide enough for a whole name (here and on an Open Dental form)",
      all('class="svcname"' in r for _i, r in rows) and ".svcname{width:320px" in ed and 'style="width:170px"' not in ed
      and 'style="width:220px"' not in ed)
check("the note says a name can change too", "A change to a service's name, minutes or icon applies to every form "
                                             "using it" in ed)

print("--- saving")


def make(title, *types):
    data = dict(ALLCAL, title=title, hours_mode="clinic")
    data.update({f"type_{t}": "1" for t in types})
    r = save(base + "/forms/new", **data)
    assert r.status_code == 302, r.get_data(as_text=True)[:500]
    return [x for x in json.loads(st()["CFG_SCHEDULER_FORMS"]) if x["title"] == title][0]


fa = make("Emergencies", "emergency", "cosmetic")
fb = make("Cosmetic", "cosmetic")
before = dict(st())
r = save(f"{base}/forms/{fa['id']}", title="Emergencies", hours_mode="clinic", **ALLCAL,
         type_emergency="1", remove_cosmetic="1", confirm_remove="1")
check("refused: removing the only service of another form (named), nothing saved",
      r.status_code == 200 and "Cosmetic" in r.get_data(as_text=True) and "no service left" in
      r.get_data(as_text=True) and st() == before)
make("Cosmetic 2", "cosmetic", "aligners")
before = dict(st())
r = save(f"{base}/forms/{fa['id']}", title="Emergencies", hours_mode="clinic", **ALLCAL,
         type_emergency="1", type_aligners="1", remove_cosmetic="1", remove_aligners="1", confirm_remove="1",
         **{"name_np-exam": "Exam Only"})
check("refused again: 'Cosmetic' would still be left with nothing", r.status_code == 200 and st() == before)
save(f"{base}/forms/{fb['id']}", title="Cosmetic", hours_mode="clinic", **ALLCAL, type_cosmetic="1",
     **{"type_np-exam": "1"})
r = save(f"{base}/forms/{fa['id']}", title="Emergencies", hours_mode="clinic", **ALLCAL,
         type_emergency="1", remove_cosmetic="1", confirm_remove="1", **{"name_np-exam": "Exam Only"})
saved = {x["title"]: x for x in json.loads(st()["CFG_SCHEDULER_FORMS"])}
types = json.loads(st()["CFG_SCHEDULER_TYPES"])
check("saved: the service is off the clinic's services and off every form; the rename kept",
      r.status_code == 302 and "cosmetic" not in [t["id"] for t in types]
      and all("cosmetic" not in x["types"] for x in saved.values())
      and saved["Cosmetic"]["types"] == ["np-exam"] and saved["Cosmetic 2"]["types"] == ["aligners"]
      and [t["name"] for t in types if t["id"] == "np-exam"] == ["Exam Only"])
ed = a.get(f"{base}/forms/{fb['id']}").get_data(as_text=True)
check("the other form's editor: the renamed service, the removed one gone",
      'value="Exam Only"' in ed and 'name="name_cosmetic"' not in ed)

if failed:
    print(f"{failed} failed")
    sys.exit(1)
print("\nALL PART 16 TESTS PASSED")

"""A booking-only clinic's form editor without the form's own GHL calendar (Dec 3, part 18):  python test_part18.py
The "GHL calendar (this form's bookings go there)" part and "Assign bookings to" are gone: every service on the form
picks its own GHL calendar (bookings go to that calendar's main team member). A "Create new calendar in GHL" button
makes a calendar in the clinic's GHL without saving or losing what is typed. The page is in sections (Form title,
Services, Hours) with the Save button always in reach."""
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
           {"id": "cleaning", "name": "Cleaning", "minutes": 60, "icon": "tooth"}]
GCALS = {"CAL-EM": {"name": "Emergencies", "user": "U-1", "team": ["U-1", "U-3"]},
         "CAL-OP2": {"name": "Operatory 2", "user": "U-2", "team": ["U-2"]}}
OK = {"title": "Emergencies", "type_emergency": "1", "svc_cal_emergency": "CAL-EM", "hours_mode": "clinic"}
EM = {"ghl_calendar_id": "CAL-EM", "name": "Emergencies", "ghl_user_id": "U-1"}
OP2 = {"ghl_calendar_id": "CAL-OP2", "name": "Operatory 2", "ghl_user_id": "U-2"}


def parse(**kw):
    data = dict(OK, **kw)
    return bf.parse(MultiDict({k: v for k, v in data.items() if v is not None}), CATALOG, GCALS, None, set())


print("--- the form: each service's calendar, no calendar of the form's own")
rec, cat, err = parse()
check("a good form: its service's calendar (for the calendar's main team member); no 'assign'",
      err is None and rec == {"id": "emergencies", "name": "Emergencies", "title": "Emergencies", "color": "",
                              "types": ["emergency"], "calendar": EM, "svc_calendars": {"emergency": EM},
                              "hours": None, "breaks": None, "thank_you_url": ""} and cat == CATALOG)
rec, _c, err = parse(type_cleaning="1", svc_cal_cleaning="CAL-OP2")
check("two services, two calendars: each its own (the form's 'calendar' = its first service's, for older code)",
      err is None and rec["svc_calendars"] == {"emergency": EM, "cleaning": OP2} and rec["calendar"] == EM)
_r, _c, err = parse(svc_cal_emergency="")
check("refused: a service on the form without a calendar (named, pointing at the new-calendar button)",
      err is not None and "Dental Emergency" in err and "GHL calendar" in err and "Create new calendar in GHL" in err)
_r, _c, err = parse(svc_cal_emergency=None, calendar="CAL-EM")
check("an older page's form calendar isn't used any more: still refused", err is not None and "Dental Emergency" in err)
rec, _c, err = parse(assign="U-3")
check("an older page's 'Assign bookings to' is ignored: the calendar's main team member",
      err is None and rec["calendar"]["ghl_user_id"] == "U-1" and "assign" not in rec)
rec, _c, err = parse(svc_cal_cleaning="CAL-OP2")
check("a service not on the form: its calendar isn't kept", err is None and list(rec["svc_calendars"]) == ["emergency"])

print("--- the editor")
CALS["calendars"].append({"id": "CAL-OP2", "name": "Operatory 2", "teamMembers": [{"userId": "U-2", "isPrimary": True}]})
ed = a.get(base + "/forms/new").get_data(as_text=True)
check("no form calendar, no 'Assign bookings to'",
      'name="calendar"' not in ed and 'name="assign"' not in ed and "Assign bookings to" not in ed
      and "this form's bookings go there" not in ed and 'value="__new__"' not in ed)
rows = re.findall(r'<tr class="svc-row" data-id="([^"]+)">(.*?)</tr>', ed, re.S)
check("each service: a GHL calendar to pick (none picked on a new form)",
      len(rows) == 6 and all(re.search(rf'<select name="svc_cal_{re.escape(i)}"[^>]*>\s*<option value="" selected>'
                                       rf'Pick a calendar…</option>.*value="CAL-OP2"', r, re.S) for i, r in rows)
      and "The form's calendar" not in ed)
nc = re.search(r'<details class="newcal"[^>]*>(.*?)</details>', ed, re.S)
check("a 'Create new calendar in GHL' button: a name, a team member (every GHL user), Create",
      nc is not None and ">Create new calendar in GHL</summary>" in nc.group(1)
      and 'name="new_cal_name"' in nc.group(1) and all(f'value="{u["id"]}"' in nc.group(1) for u in USERS)
      and re.search(r'<button[^>]*name="action" value="new_calendar"[^>]*formnovalidate', nc.group(1)) is not None)
form_html = ed[ed.index('<form method="post" class="bf'):]
first_submit = re.search(r'<button(?![^>]*type="button")[^>]*>', form_html).group(0)
check("pressing Enter saves the form (the first button is Save), never makes a calendar",
      'name="action"' not in first_submit)
check("in sections: Form title, Services, Hours, then Save always in reach",
      [h for h in re.findall(r'<section class="card fsec[^"]*"[^>]*>\s*<div class="shead"><div><h3>([^<]+)</h3>', ed)]
      == ["Form title", "Services", "Hours"] and 'class="actions' in ed and ".actions{position:sticky" in ed)

print("--- Create new calendar in GHL")
made.clear()
before = dict(st())
path = base + "/forms/new"
r = save(path, action="new_calendar", new_cal_name="  Hygiene  ", new_cal_user="U-2", title="Cleanings",
         type_aligners="1", min_aligners="45")
h = r.get_data(as_text=True)
check("made in GHL with its name and team member; nothing else saved",
      r.status_code == 200 and made == [("Hygiene", "U-2")] and st() == before)
check("the page says so, offers it on every service (and an added one), and keeps what was typed",
      'Calendar "Hygiene" made in GHL' in h.replace("&#34;", '"') and h.count('<option value="CAL-NEW"') == 7
      and 'value="Cleanings"' in h and re.search(r'name="type_aligners" value="1"[^>]*checked', h) is not None
      and 'name="min_aligners" min="5" max="480" step="5" value="45"' in h)
check("... the panel closed and emptied for the next one",
      '<details class="newcal">' in h and 'name="new_cal_name" maxlength="100" value=""' in h)
for what, kw, word in (("no name", {"new_cal_name": " ", "new_cal_user": "U-2"}, "name"),
                       ("no team member", {"new_cal_name": "X", "new_cal_user": ""}, "team member"),
                       ("someone not in the clinic's GHL", {"new_cal_name": "X", "new_cal_user": "U-404"}, "user")):
    made.clear()
    r = save(path, action="new_calendar", title="Cleanings", **kw)
    h = r.get_data(as_text=True)
    check(f"refused: {what} (the reason in the open panel, nothing made)",
          r.status_code == 200 and not made and '<details class="newcal" open>' in h
          and word in h.split('<details class="newcal" open>')[1].split("</details>")[0])
real_create = calendars.create_calendar


def broken(*a, **k):
    raise RuntimeError("GHL said no")


calendars.create_calendar = lambda cid, loc, name, user, description=None: "CAL-LATE"   # GHL lists it later
r = save(path, action="new_calendar", new_cal_name="Late", new_cal_user="U-2", title="Cleanings")
check("GHL doesn't list the new calendar yet: it's still offered on every service",
      r.get_data(as_text=True).count('<option value="CAL-LATE" >Late</option>') == 7)
calendars.create_calendar = broken
r = save(path, action="new_calendar", new_cal_name="X", new_cal_user="U-2", title="Cleanings")
check("GHL refuses: its reason in the open panel", "GHL said no" in r.get_data(as_text=True)
      and '<details class="newcal" open>' in r.get_data(as_text=True))
calendars.create_calendar = real_create

print("--- saving")
hours_set.clear()
r = save(path, title="Cleanings", type_aligners="1", svc_cal_aligners="CAL-OP2", type_emergency="1",
         svc_cal_emergency="CAL-EM", hours_mode="clinic")
fm = [x for x in json.loads(st()["CFG_SCHEDULER_FORMS"]) if x["title"] == "Cleanings"][0]
check("saved: each service's calendar; the clinic's list has both; GHL gets the hours on both",
      r.status_code == 302 and fm["svc_calendars"]["aligners"]["ghl_calendar_id"] == "CAL-OP2"
      and fm["svc_calendars"]["emergency"]["ghl_calendar_id"] == "CAL-EM"
      and {c["ghl_calendar_id"] for c in json.loads(st()["CFG_CALENDAR_MAP"])} == {"CAL-EM", "CAL-OP2"}
      and {c for c, _h in hours_set} == {"CAL-EM", "CAL-OP2"})
r = save(path, title="Nothing picked", type_aligners="1", hours_mode="clinic")
check("refused on the page: a service without its calendar", r.status_code == 200
      and "pick its GHL calendar" in r.get_data(as_text=True))
old = {"id": "older", "name": "Older", "title": "Older", "color": "", "types": ["emergency"],
       "calendar": {"ghl_calendar_id": "CAL-OP2", "name": "Operatory 2", "ghl_user_id": "U-2"}, "hours": None,
       "breaks": None, "assign": ""}
clinic_registry.update_settings("bk100001", {"CFG_SCHEDULER_FORMS": json.dumps(
    json.loads(st()["CFG_SCHEDULER_FORMS"]) + [old])})
ed = a.get(base + "/forms/older").get_data(as_text=True)
check("a form saved before: its calendar shows on every service (as it booked before), nothing to redo",
      all(re.search(rf'name="svc_cal_{re.escape(i)}"[^>]*>.*?<option value="CAL-OP2" selected>', r, re.S)
          for i, r in re.findall(r'<tr class="svc-row" data-id="([^"]+)">(.*?)</tr>', ed, re.S)))

ed = a.get(f"{base}/forms/{fm['id']}").get_data(as_text=True)
check("a form saved now: a service that's off shows no calendar (it gets one when switched on)",
      re.search(r'name="svc_cal_np-exam"[^>]*>\s*<option value="" selected>', ed) is not None
      and re.search(r'name="svc_cal_aligners"[^>]*>.*?<option value="CAL-OP2" selected>', ed, re.S) is not None)

if failed:
    print(f"{failed} failed")
    sys.exit(1)
print("\nALL PART 18 TESTS PASSED")

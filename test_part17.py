"""A GHL calendar for each service of a booking-only clinic's form (Dec 3, part 17):  python test_part17.py
Next to the form's own GHL calendar ("this form's bookings go there"), each service on the form can have its own:
that service's bookings go there instead; "The form's calendar" (the default) keeps them on the form's. It belongs to
the form (another form can send the same service elsewhere). "Assign bookings to" must be on that calendar's team
too, or GHL would refuse the bookings."""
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
         "CAL-OP2": {"name": "Operatory 2", "user": "U-2", "team": ["U-2", "U-3"]},
         "CAL-0": {"name": "Nobody", "user": "", "team": []}}
GUSERS = {"U-1": "Dr. Amal", "U-2": "Front Desk", "U-3": "Hygienist"}
OK = {"title": "Emergencies", "calendar": "CAL-EM", "type_emergency": "1", "type_cleaning": "1", "hours_mode": "clinic"}


def parse(**kw):
    data = dict(OK, **kw)
    return bf.parse(MultiDict({k: v for k, v in data.items() if v is not None}), CATALOG, GCALS, None, set(), GUSERS)


print("--- the form: a calendar per service")
rec, cat, err = parse(svc_cal_cleaning="CAL-OP2", svc_cal_emergency="")
check("a service with its own calendar: kept on the form with that calendar's team member; the others use the form's",
      err is None and rec.get("svc_calendars") == {"cleaning": {"ghl_calendar_id": "CAL-OP2", "name": "Operatory 2",
                                                            "ghl_user_id": "U-2"}}
      and rec["calendar"]["ghl_calendar_id"] == "CAL-EM" and cat == CATALOG)
rec, _c, err = parse()
check("none chosen (or an older page): no service calendars, the form as before",
      err is None and "svc_calendars" not in rec)
rec, _c, err = parse(type_cleaning=None, svc_cal_cleaning="CAL-OP2")
check("a service not on the form: its calendar isn't kept", err is None and "svc_calendars" not in rec)
_r, _c, err = parse(svc_cal_cleaning="CAL-X")
check("refused: a calendar no longer in GHL, naming the service", err is not None and "Cleaning" in err
      and "calendar" in err)
_r, _c, err = parse(svc_cal_cleaning="CAL-0")
check("refused: a calendar with no team member (GHL would refuse its bookings)", err is not None and "Cleaning" in err
      and "team member" in err)
rec, _c, err = parse(svc_cal_cleaning="CAL-OP2", assign="U-3")
check("'Assign bookings to' someone on both teams: both calendars book for them",
      err is None and rec["calendar"]["ghl_user_id"] == "U-3" and (rec.get("svc_calendars") or {}).get("cleaning", {}).get("ghl_user_id") == "U-3")
_r, _c, err = parse(svc_cal_cleaning="CAL-OP2", assign="U-1")
check("refused: 'Assign bookings to' someone not on the service's calendar team (named, with the service)",
      err is not None and "Dr. Amal" in err and "Operatory 2" in err and "Cleaning" in err)
rec, cat, err = parse(new_name_0="Whitening", new_min_0="45", new_icon_0="sparkle", new_svccal_0="CAL-OP2")
check("a service added on the form can get its calendar too",
      err is None and rec.get("svc_calendars") == {"whitening": {"ghl_calendar_id": "CAL-OP2", "name": "Operatory 2",
                                                             "ghl_user_id": "U-2"}})
fm = dict(rec, id="em", svc_calendars={"cleaning": {"ghl_calendar_id": "CAL-OP2", "name": "Operatory 2",
                                                     "ghl_user_id": "U-2"}})
check("a form's calendars: its own first, then its services' (each once)",
      [c["ghl_calendar_id"] for c in bf.calendars_of(dict(fm, svc_calendars=dict(
          fm["svc_calendars"], x={"ghl_calendar_id": "CAL-EM", "name": "Emergencies", "ghl_user_id": "U-1"})))]
      == ["CAL-EM", "CAL-OP2"])
cmap = json.loads(bf.settings_for([fm], cat)["CFG_CALENDAR_MAP"])
check("the clinic's calendar list has the services' calendars too (their busy times are read, bookings allowed)",
      [(c["ghl_calendar_id"], c["ghl_user_id"]) for c in cmap] == [("CAL-EM", "U-1"), ("CAL-OP2", "U-2")])

print("--- the editor")
CALS["calendars"].append({"id": "CAL-OP2", "name": "Operatory 2", "teamMembers": [{"userId": "U-2", "isPrimary": True}]})
ed = a.get(base + "/forms/new").get_data(as_text=True)
head = ed.split('class="small muted"><th></th>')[1].split("</tr>")[0]
rows = re.findall(r'<tr class="svc-row" data-id="([^"]+)">(.*?)</tr>', ed, re.S)
check("a GHL calendar column: each service picks the form's calendar or one of the clinic's",
      ">GHL calendar</th>" in head and len(rows) == 6
      and all(re.search(rf'<select name="svc_cal_{re.escape(i)}"[^>]*>\s*<option value="" selected>The form\'s '
                        rf'calendar</option>.*value="CAL-OP2"', r, re.S) for i, r in rows))
tpl = ed.split('<template id="newsvc">')[1].split("</template>")[0]
check("... an added service too", 'name="new_svccal___i__"' in tpl and "The form's calendar" in tpl)

print("--- saving")
hours_set.clear()
r = save(base + "/forms/new", title="Emergency", calendar="CAL-EM", hours_mode="clinic", type_emergency="1",
         type_cosmetic="1", svc_cal_cosmetic="CAL-OP2")
forms = json.loads(st()["CFG_SCHEDULER_FORMS"])
em = [x for x in forms if x["title"] == "Emergency"][0]
check("saved: the service's calendar on the form, and in the clinic's calendar list",
      r.status_code == 302 and (em.get("svc_calendars") or {}).get("cosmetic", {}).get("ghl_calendar_id") == "CAL-OP2"
      and "CAL-OP2" in [c["ghl_calendar_id"] for c in json.loads(st()["CFG_CALENDAR_MAP"])])
check("GHL gets the clinic's hours on the service's calendar too", {c for c, _h in hours_set} == {"CAL-EM", "CAL-OP2"})
ed = a.get(f"{base}/forms/{em['id']}").get_data(as_text=True)
check("reopened: the service's calendar is chosen",
      re.search(r'name="svc_cal_cosmetic"[^>]*>.*?<option value="CAL-OP2" selected>', ed, re.S) is not None
      and re.search(r'name="svc_cal_emergency"[^>]*>\s*<option value="" selected>', ed) is not None)
page = a.get(base).get_data(as_text=True)
check("the Forms list names both calendars", "calendars: Emergencies, Operatory 2" in page)
hours_set.clear()
r = a.post(base, data={"csrf": csrf_of(a.get(base)), "c_name": "Bright Smile", "open_1": "1", "from_1": "09:00",
                       "to_1": "12:00", "step": "60", "notice": "4", "window": "60"})
check("the clinic's hours changed: they go to the services' own calendars too", {c for c, _h in hours_set} >=
      {"CAL-EM", "CAL-OP2"} and len(hours_set) == len({c for c, _h in hours_set}))
r = save(base + "/forms/new", title="Other", calendar="CAL-EM", hours_mode="clinic", type_emergency="1",
         type_aligners="1", svc_cal_emergency="CAL-OP2")
check("another form can send the same service elsewhere",
      [x for x in json.loads(st()["CFG_SCHEDULER_FORMS"]) if x["title"] == "Other"][0].get("svc_calendars")
      == {"emergency": {"ghl_calendar_id": "CAL-OP2", "name": "Operatory 2", "ghl_user_id": "U-2"}})
r = save(f"{base}/forms/{em['id']}", title="Emergency", calendar="CAL-EM", hours_mode="clinic", type_cosmetic="1",
         svc_cal_cosmetic="CAL-OP2", remove_emergency="1", confirm_remove="1")
forms = {x["title"]: x for x in json.loads(st()["CFG_SCHEDULER_FORMS"])}
check("a service removed (trash icon): its calendar comes off the other forms too",
      r.status_code == 302 and forms["Other"]["types"] == ["aligners"] and not forms["Other"].get("svc_calendars"))

if failed:
    print(f"{failed} failed")
    sys.exit(1)
print("\nALL PART 17 TESTS PASSED")

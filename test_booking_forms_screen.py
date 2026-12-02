"""Several booking forms per booking-only clinic: the Forms screen on the Online booking tab. A fake GHL, a local
SQLite vault, nothing real touched.

    python test_booking_forms_screen.py

Spec: docs/superpowers/specs/2026-12-01-booking-forms-design.md
Plan: docs/superpowers/plans/2026-12-01-booking-forms.md (Part B, Task 4-5)
"""
import json
import os
import re
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = tempfile.mkdtemp()
os.environ.update(VAULT_SQLITE=os.path.join(ROOT, "vault.db"), DATABASE_URL="", DATA_ROOT=ROOT, DATA_DIR=ROOT,
                  DASHBOARD_DIR=os.path.join(ROOT, "dashboard"), DASHBOARD_SECRET_KEY="x" * 40,
                  DASHBOARD_INSECURE_COOKIES="1", GHL_APP_CLIENT_ID="app1-x", GHL_APP_CLIENT_SECRET="s",
                  CLINICS="demo", DEMO__GHL_PRIVATE_TOKEN="pt", DEMO__GHL_LOCATION_ID="LOC-DEMO",
                  DEMO__GHL_PIPELINE_ID="P", DEMO__GHL_STAGE_ID_NEW_APPOINTMENT="S", DEMO__WEBHOOK_SECRET="w",
                  DEMO__OPENDENTAL_CUSTOMER_KEY="k", PUBLIC_URL="https://pc.example.com")
os.environ.pop("DASHBOARD_CLINICS", None)

import vault  # noqa: E402

os.environ["VAULT_KEY"] = vault.make_key()
import launcher  # noqa: E402

launcher.CHILD_CMD = [sys.executable, "-c", "import time; time.sleep(60)"]
import clinic_registry  # noqa: E402

clinic_registry.install(launcher, os.environ)
from werkzeug.security import generate_password_hash  # noqa: E402

from dashboard import app as appmod  # noqa: E402
from dashboard import calendars, clinics, create_app, store  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


LABEL = {"oryx": "Oryx", "opendental": "Open Dental", "ghl_only": "No practice system"}
clinics.PROBE = lambda cid: {"system": LABEL[os.environ.get(launcher.env_prefix(cid) + "CFG_PMS", "opendental")],
                             "system_key": os.environ.get(launcher.env_prefix(cid) + "CFG_PMS", "opendental"),
                             "settings": {}}
clinics.PROBE_TTL = 0
for email, role in (("boss@profoundmarketing.com", "profound_admin"), ("admin@clinic.com", "clinic_admin")):
    store.add_user(email, role, clinic="bk100001" if role == "clinic_admin" else None)
users = json.load(open(os.path.join(ROOT, "dashboard", "users.json")))
for e in users:
    users[e].update(hash=generate_password_hash("pw-123456789"), must_change=False)
json.dump(users, open(os.path.join(ROOT, "dashboard", "users.json"), "w"))
app = create_app()
app.config["TESTING"] = True


def csrf_of(resp):
    m = re.search(r'name="csrf" value="([^"]+)"', resp.get_data(as_text=True))
    return m.group(1) if m else ""


def login(email):
    cl = app.test_client()
    cl.post("/dashboard/login", data={"email": email, "password": "pw-123456789",
                                      "csrf": csrf_of(cl.get("/dashboard/login"))})
    return cl


a = login("boss@profoundmarketing.com")
clinic_registry.make_id = lambda name, p: "bk100001"
a.post("/dashboard/clinics/new", data={"csrf": csrf_of(a.get("/dashboard/clinics/new")), "name": "Bright Smile",
                                       "pms": "ghl_only"})
CALS = {"calendars": [{"id": "CAL-EM", "name": "Emergencies", "teamMembers": [{"userId": "U-1", "isPrimary": True}]},
                      {"id": "CAL-SV", "name": "Operatory 1", "teamMembers": [{"userId": "U-2"}]}]}
USERS = [{"id": "U-1", "name": "Dr. Amal"}, {"id": "U-2", "name": "Front Desk"}]
appmod._ghl_status = lambda cid: {"connected": True, "location_id": "LOC-B", "ready": True}
appmod._ghl_get = lambda cid, path, params=None, version=None: CALS if path == "/calendars/" else {}
calendars.ghl_users = lambda cid, loc: USERS
made, hours_set = [], []


def fake_create(cid, loc, name, user, description=None):
    made.append((name, user))
    CALS["calendars"].append({"id": "CAL-NEW", "name": name, "teamMembers": [{"userId": user, "isPrimary": True}]})
    return "CAL-NEW"


calendars.create_calendar = fake_create
calendars.set_open_hours = lambda cid, cal, hours: hours_set.append((cal, hours))
clinic_registry.update_settings("bk100001", {"CFG_SCHEDULER_HOURS": json.dumps({"1": [["13:00", "17:00"]]})})
base = "/dashboard/ghl_only/bk100001/booking"


def st():
    return clinic_registry.get("bk100001")["settings"]


def save(path, **data):
    data["csrf"] = csrf_of(a.get(path))
    return a.post(path, data=data)


print("--- Task 4: the Forms section")
page = a.get(base).get_data(as_text=True)
check("booking-only Online booking tab: a Forms section with Add form, and no Visit types",
      ">Forms<" in page and "Add form" in page and "Visit types" not in page and "No forms yet" in page)
od = a.get("/dashboard/opendental/demo/booking").get_data(as_text=True)
check("an Open Dental clinic's tab is unchanged (Visit types, no Forms)", "Visit types" in od and "Add form" not in od)
ed = a.get(base + "/forms/new")
html = ed.get_data(as_text=True)
check("the editor: one title (no separate name, no colour), services with their pictures, calendars, a new "
      "calendar, hours",
      ed.status_code == 200 and all(f'name="{n}"' in html for n in ("title", "calendar", "hours_mode"))
      and 'name="name"' not in html and 'name="color"' not in html
      and all(f'value="{i}"' in html for i in ("tooth", "user-plus", "alert", "clipboard", "checkup", "braces"))
      and html.count("<svg") >= 4 and 'value="CAL-EM"' in html and 'value="__new__"' in html
      and "Front Desk" in html and "The clinic's opening hours" in html and "Its own hours" in html)
check("its own hours: day names never wrap (Dec 1: 'Wednesday' broke under its box)",
      '<td style="white-space:nowrap;padding-right:14px"><label><input type="checkbox" name="open_2"' in html
      and 'style="width:110px"' not in html)
check("the editor offers the clinic's services to tick, each with its minutes and picture to change",
      'name="type_emergency"' in html and 'name="min_emergency" min="5" max="480" step="5" value="30"' in html
      and re.search(r'name="icon_emergency" value="alert" checked', html) is not None)
sel = html[html.index('name="assign"'):html.index("</select>", html.index('name="assign"'))]
check("the editor: 'Assign bookings to' with every GHL user, the calendar's main team member by default",
      "The calendar's main team member" in sel and all(f'value="{u["id"]}"' in sel for u in USERS))
r = save(base + "/forms/new", title="Emergencies", type_emergency="1", min_emergency="45", icon_emergency="checkup",
         calendar="CAL-EM", hours_mode="own", open_1="1", from_1="08:00", to_1="11:00")
forms = json.loads(st().get("CFG_SCHEDULER_FORMS") or "[]")
check("saving a form: saved, back on the Online booking tab", r.status_code == 302 and [f["id"] for f in forms] == ["emergencies"])
check("a standard service's new minutes and picture are saved",
      [t for t in json.loads(st()["CFG_SCHEDULER_TYPES"]) if t["id"] == "emergency"][0]
      == {"id": "emergency", "name": "Dental Emergency", "minutes": 45, "icon": "checkup"})
check("its calendar is in CALENDAR_MAP, assigned to the calendar's team member",
      json.loads(st()["CFG_CALENDAR_MAP"]) == [{"op": "*", "name": "Emergencies", "ghl_calendar_id": "CAL-EM",
                                                 "ghl_user_id": "U-1"}])
check("its own hours are set on its GHL calendar", hours_set[-1] == ("CAL-EM", {"1": [["08:00", "11:00"]]}))
page = a.get(base).get_data(as_text=True)
check("the Forms list: its name, calendar, link and website code, with Copy buttons",
      "Emergencies" in page and "https://pc.example.com/c/bk100001/scheduler?form=emergencies" in page
      and "od-scheduler-emergencies" in page and "widget.js?form=emergencies" in page and page.count("Copy") >= 2)
r = save(base + "/forms/new", title="Our services", calendar="__new__",
         new_cal_name="Online Booking", new_cal_user="U-2", hours_mode="clinic",
         new_name_0="Toothache", new_min_0="45", new_icon_0="alert", type_emergency="1")
forms = json.loads(st()["CFG_SCHEDULER_FORMS"])
check("a second form with a new calendar made in GHL for it, and a typed service",
      made == [("Online Booking", "U-2")] and [f["id"] for f in forms] == ["emergencies", "our-services"]
      and forms[1]["calendar"]["ghl_calendar_id"] == "CAL-NEW" and "toothache" in forms[1]["types"]
      and any(t["id"] == "toothache" for t in json.loads(st()["CFG_SCHEDULER_TYPES"])))
check("the clinic's hours are set on that form's calendar (it uses the clinic's hours)",
      hours_set[-1] == ("CAL-NEW", {"1": [["13:00", "17:00"]]}))
check("CALENDAR_MAP = both forms' calendars",
      [c["ghl_calendar_id"] for c in json.loads(st()["CFG_CALENDAR_MAP"])] == ["CAL-EM", "CAL-NEW"])
r = save(base + "/forms/new", title="Broken", calendar="CAL-EM", hours_mode="clinic")
check("a form with no service: refused, the reason on the page, nothing saved",
      r.status_code == 200 and "service" in r.get_data(as_text=True)
      and len(json.loads(st()["CFG_SCHEDULER_FORMS"])) == 2)
ed = a.get(base + "/forms/emergencies").get_data(as_text=True)
check("editing shows what is saved", 'value="Emergencies"' in ed)
save(base + "/forms/emergencies", title="Urgent care", type_emergency="1",
     calendar="CAL-EM", hours_mode="clinic")
save(base + "/forms/emergencies", title="Urgent care", type_emergency="1",
     calendar="CAL-EM", hours_mode="clinic", assign="U-2")
check("assigning to someone not on the calendar's team: refused, nothing changed",
      json.loads(st()["CFG_SCHEDULER_FORMS"])[0]["calendar"]["ghl_user_id"] == "U-1")
CALS["calendars"][0]["teamMembers"].append({"userId": "U-2"})
save(base + "/forms/emergencies", title="Urgent care", type_emergency="1",
     calendar="CAL-EM", hours_mode="clinic", assign="U-2")
check("assigning to a team member: saved, CALENDAR_MAP books for them, and the editor shows the choice",
      json.loads(st()["CFG_SCHEDULER_FORMS"])[0]["calendar"]["ghl_user_id"] == "U-2"
      and json.loads(st()["CFG_CALENDAR_MAP"])[0]["ghl_user_id"] == "U-2"
      and 'value="U-2" selected' in a.get(base + "/forms/emergencies").get_data(as_text=True))
forms = json.loads(st()["CFG_SCHEDULER_FORMS"])
check("an edit keeps the form's id (the website code still works)",
      forms[0]["id"] == "emergencies" and forms[0]["name"] == "Urgent care" and forms[0]["hours"] is None)
check("an unknown form: 404", a.get(base + "/forms/nope").status_code == 404)
hours_set.clear()
r = a.post(base, data={"csrf": csrf_of(a.get(base)), "c_name": "Bright Smile", "open_1": "1", "from_1": "09:00",
                       "to_1": "12:00", "step": "60", "notice": "4", "window": "60"})
check("saving the clinic's hours (no visit types on the page now): saved, services kept",
      json.loads(st()["CFG_SCHEDULER_HOURS"]) == {"1": [["09:00", "12:00"]]}
      and any(t["id"] == "toothache" for t in json.loads(st()["CFG_SCHEDULER_TYPES"])))
check("the clinic's hours go to the calendars of the forms that use them (both now), not others",
      sorted(c for c, _h in hours_set) == ["CAL-EM", "CAL-NEW"])
a.post(base + "/forms/our-services/delete", data={"csrf": csrf_of(a.get(base))})
forms = json.loads(st()["CFG_SCHEDULER_FORMS"])
check("deleting a form: gone, and its calendar leaves CALENDAR_MAP",
      [f["id"] for f in forms] == ["emergencies"]
      and [c["ghl_calendar_id"] for c in json.loads(st()["CFG_CALENDAR_MAP"])] == ["CAL-EM"])
ca = login("admin@clinic.com")
check("a clinic admin can't open or save the form editor (403)",
      ca.get(base + "/forms/new").status_code == 403
      and ca.post(base + "/forms/emergencies/delete", data={"csrf": "x"}).status_code in (400, 403))
check("not for an Open Dental clinic (404)", a.get("/dashboard/opendental/demo/booking/forms/new").status_code == 404)

print("--- optional lunch break in the editor (Dec 2)")
html = a.get(base + "/forms/new").get_data(as_text=True)
check("the editor has an optional lunch break (off unless ticked)",
      'name="break_on"' in html and 'name="break_from"' in html and 'name="break_to"' in html
      and not re.search(r'name="break_on" value="1" checked', html))
hours_set.clear()
r = save(base + "/forms/new", title="Lunch test", type_emergency="1", calendar="CAL-EM", hours_mode="own",
         open_0="1", from_0="09:00", to_0="17:00", break_on="1", break_from="12:00", break_to="13:00")
fm = [f for f in json.loads(st()["CFG_SCHEDULER_FORMS"]) if f["id"] == "lunch-test"]
check("saved with its lunch break, and GHL's calendar gets 9-12 and 1-5",
      fm and fm[0]["breaks"] == [["12:00", "13:00"]]
      and hours_set == [("CAL-EM", {"0": [["09:00", "12:00"], ["13:00", "17:00"]]})])
ed = a.get(base + "/forms/lunch-test").get_data(as_text=True)
check("editing shows the saved lunch break", re.search(r'name="break_on" value="1" checked', ed) is not None
      and 'name="break_from" value="12:00"' in ed and 'name="break_to" value="13:00"' in ed)

print("--- Task 5: the Bookings tab says which form")
os.makedirs(os.path.join(ROOT, "bk100001"), exist_ok=True)
json.dump([{"when": "2099-01-05T09:00", "type": "Dental Emergency", "name": "Ann Lee", "at": "2026-12-01 09:00",
            "form": "Urgent care"}], open(os.path.join(ROOT, "bk100001", "bookings.json"), "w"))
bk = a.get("/dashboard/ghl_only/bk100001/bookings").get_data(as_text=True)
check("the Bookings tab has a Form column with the form's name", ">Form<" in bk and "Urgent care" in bk)

print("--- the editor's new look (Dec 2, part 5)")
html = a.get(base + "/forms/new").get_data(as_text=True)
check("booking-only editor: '+ Add service' (no empty rows), switches, drag handles, the picture drop-down",
      "+ Add service" in html and 'name="new_name_0"' not in html and 'name="new_name___i__"' in html
      and 'class="grip"' in html and '<details class="icpick">' in html and 'name="order"' in html
      and "form_editor.js" in html and "data-preview" not in html)
ed = a.get(base + "/forms/lunch-test").get_data(as_text=True)
check("a saved form has Preview (its own page, in a new tab)",
      re.search(r'<a [^>]*href="[^"]*/c/bk100001/scheduler\?form=lunch-test"[^>]*target="_blank"[^>]*data-preview', ed) is not None)
cat_before = [t["id"] for t in json.loads(st()["CFG_SCHEDULER_TYPES"])]
r = save(base + "/forms/lunch-test", title="Lunch test", type_emergency="1", calendar="CAL-EM", hours_mode="clinic",
         order="new_4," + ",".join(reversed(cat_before)), new_name_4="Sealants", new_min_4="30", new_icon_4="child")
check("dragged order and an 'Add service' row (row 4): saved in that order",
      r.status_code == 302 and [t["id"] for t in json.loads(st()["CFG_SCHEDULER_TYPES"])]
      == ["sealants"] + list(reversed(cat_before)))

if failed:
    print(f"{failed} failed")
    sys.exit(1)
print("all passed")

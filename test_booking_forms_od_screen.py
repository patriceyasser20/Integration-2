"""Booking forms of an Open Dental clinic run from the dashboard (Part 2): the Forms section and editor. A fake
Open Dental / GHL, a local SQLite vault, nothing real touched.

    python test_booking_forms_od_screen.py

Plan: docs/superpowers/plans/2026-12-02-od-booking-forms.md (Task 3)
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
                  CLINICS="aroma", AROMA__OPENDENTAL_CUSTOMER_KEY="k", PUBLIC_URL="https://pc.example.com",
                  CLINIC_SETTINGS_DIR=os.path.join(ROOT, "none"))
os.environ.pop("DASHBOARD_CLINICS", None)
import vault  # noqa: E402

os.environ["VAULT_KEY"] = vault.make_key()
import launcher  # noqa: E402

launcher.CHILD_CMD = [sys.executable, "-c", "import time; time.sleep(60)"]
import clinic_registry  # noqa: E402

clinic_registry.install(launcher, os.environ)
from werkzeug.security import generate_password_hash  # noqa: E402

from dashboard import app as appmod  # noqa: E402
from dashboard import booking, calendars, clinics, create_app, store  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


CMAP = [{"op": 3, "name": "New Patient", "ghl_calendar_id": "CAL-3", "ghl_user_id": "U"},
        {"op": 2, "name": "Post-OP", "ghl_calendar_id": "CAL-2", "ghl_user_id": "U"},
        {"op": "*", "name": "Full schedule", "online": False, "ghl_calendar_id": "CAL-ALL", "ghl_user_id": "U"}]
TYPES = [{"id": "np-exam", "name": "New Patient Exam", "minutes": 60, "icon": "user-plus", "op": 3, "codes": ["D0150"]},
         {"id": "emergency-exam", "name": "Emergency Exam", "minutes": 60, "icon": "alert", "op": 2}]
clinic_registry.add("od100001", "Welland", "opendental", {"CFG_CALENDAR_MAP": json.dumps(CMAP),
                                                          "CFG_SCHEDULER_TYPES": json.dumps(TYPES)},
                    {"OPENDENTAL_CUSTOMER_KEY": "k"}, "test")


def probe(cid):
    if cid == "aroma":   # a Render clinic (not moved)
        return {"system": "Open Dental", "system_key": "opendental", "settings": {}}
    st = clinic_registry.get(cid)["settings"]
    return {"system": "Open Dental", "system_key": "opendental",
            "settings": {k[4:]: {"value": json.loads(v) if v[:1] in "[{" else v} for k, v in st.items() if k.startswith("CFG_")}}


clinics.PROBE = probe
clinics.PROBE_TTL = 0
booking.CHAIRS = lambda cid: {"chairs": [{"num": "3", "name": "New Patient"}, {"num": "2", "name": "Post-OP"}]}
appmod._calendar_card = lambda *a, **k: None
appmod._ghl_status = lambda cid: {"connected": True, "location_id": "LOC", "ready": True}
ghl_calls = []
calendars.set_open_hours = lambda *a: ghl_calls.append(a)
calendars.create_calendar = lambda *a, **k: ghl_calls.append(a) or "X"
store.add_user("boss@profoundmarketing.com", "profound_admin")
users = json.load(open(os.path.join(ROOT, "dashboard", "users.json")))
for e in users:
    users[e].update(hash=generate_password_hash("pw-123456789"), must_change=False)
json.dump(users, open(os.path.join(ROOT, "dashboard", "users.json"), "w"))
app = create_app()
app.config["TESTING"] = True


def csrf_of(resp):
    m = re.search(r'name="csrf" value="([^"]+)"', resp.get_data(as_text=True))
    return m.group(1) if m else ""


a = app.test_client()
a.post("/dashboard/login", data={"email": "boss@profoundmarketing.com", "password": "pw-123456789",
                                 "csrf": csrf_of(a.get("/dashboard/login"))})
base = "/dashboard/opendental/od100001/booking"


def st():
    return clinic_registry.get("od100001")["settings"]


def save(path, **data):
    data["csrf"] = csrf_of(a.get(path))
    return a.post(path, data=data)


before = {k: st()[k] for k in ("CFG_CALENDAR_MAP", "CFG_SCHEDULER_TYPES")}
page = a.get(base).get_data(as_text=True)
check("its Online booking tab keeps Visit types and adds Forms, with Form 1 (the current form) and its current code",
      "Visit types" in page and ">Forms<" in page and "Add form" in page and "the current form" in page
      and "&lt;div id=&#34;od-scheduler&#34;&gt;&lt;/div&gt;" in page   # (escaped inside the code box)
      and "https://pc.example.com/c/od100001/scheduler/widget.js&#34;" in page)
check("a Render (not moved) Open Dental clinic: no Forms, and no editor (404)",
      ">Forms<" not in a.get("/dashboard/opendental/aroma/booking").get_data(as_text=True)
      and a.get("/dashboard/opendental/aroma/booking/forms/new").status_code == 404)
ed = a.get(base + "/forms/new").get_data(as_text=True)
check("the editor: its chairs to tick (not a GHL calendar), its visit types or 'All visit types', hours and lunch break",
      'name="op_3"' in ed and 'name="op_2"' in ed and "Post-OP" in ed and 'name="calendar"' not in ed
      and 'name="assign"' not in ed and 'name="all_types"' in ed and 'name="type_emergency-exam"' in ed
      and 'name="new_name_0"' not in ed and 'name="min_np-exam"' not in ed and 'name="break_on"' in ed)
r = save(base + "/forms/new", title="Emergencies", **{"type_emergency-exam": "1"}, op_2="1", hours_mode="own",
         open_0="1", from_0="08:00", to_0="11:00")
forms = json.loads(st().get("CFG_SCHEDULER_FORMS") or "[]")
check("the first new form: Form 1 (the current form) is kept first, then the new one",
      r.status_code == 302 and [f["id"] for f in forms] == ["main", "emergencies"]
      and forms[0]["types"] == "*" and forms[0]["ops"] == [] and forms[0]["hours"] is None
      and forms[1]["ops"] == ["2"] and forms[1]["types"] == ["emergency-exam"])
check("its chairs' calendars and its visit types are untouched, and nothing is written to GHL",
      {k: st()[k] for k in before} == before and ghl_calls == [])
page = a.get(base).get_data(as_text=True)
check("the Forms list: both forms, each with its code",
      "widget.js?form=emergencies" in page and "od-scheduler-emergencies" in page and "the current form" in page)
ed = a.get(base + "/forms/main").get_data(as_text=True)
check("Form 1 can be edited ('All visit types' ticked, no chair ticked = every chair)",
      re.search(r'name="all_types" value="1" checked', ed) is not None and not re.search(r'name="op_\d" value="1" checked', ed))
save(base + "/forms/main", title="", all_types="1", hours_mode="clinic", break_on="1", break_from="12:00", break_to="13:00")
forms = json.loads(st()["CFG_SCHEDULER_FORMS"])
check("editing Form 1: still 'main', first, all types; a lunch break added",
      forms[0]["id"] == "main" and forms[0]["types"] == "*" and forms[0]["breaks"] == [["12:00", "13:00"]])
r = a.post(base + "/forms/main/delete", data={"csrf": csrf_of(a.get(base))})
check("Form 1 can't be deleted (the website's current code opens it)",
      [f["id"] for f in json.loads(st()["CFG_SCHEDULER_FORMS"])] == ["main", "emergencies"])
a.post(base + "/forms/emergencies/delete", data={"csrf": csrf_of(a.get(base))})
check("deleting another form: gone, Form 1 kept, chairs and visit types untouched",
      [f["id"] for f in json.loads(st()["CFG_SCHEDULER_FORMS"])] == ["main"]
      and {k: st()[k] for k in before} == before)
r = save(base, c_name="Welland", open_0="1", from_0="09:00", to_0="17:00", step="30", notice="4", window="60",
         t_name_0="New Patient Exam", t_min_0="60", t_op_0="3", t_codes_0="D0150", t_icon_0="user-plus",
         t_name_1="Emergency Exam", t_min_1="45", t_op_1="2", t_icon_1="alert")
check("saving the tab itself (Visit types, hours) still works and keeps the forms",
      json.loads(st()["CFG_SCHEDULER_TYPES"])[1]["minutes"] == 45
      and [f["id"] for f in json.loads(st()["CFG_SCHEDULER_FORMS"])] == ["main"])

if failed:
    print(f"{failed} failed")
    sys.exit(1)
print("all passed")

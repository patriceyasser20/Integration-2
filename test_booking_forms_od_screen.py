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


OX_MAP = [{"op": "provider:13", "name": "Dr. Sam", "ghl_calendar_id": "CAL-P13", "ghl_user_id": "U"},
          {"op": "provider:14", "name": "Dr. Lee", "ghl_calendar_id": "CAL-P14", "ghl_user_id": "U"}]
OX_TYPES = [{"id": "consult", "name": "Consultation", "minutes": 30, "icon": "clipboard", "op": "provider:13",
             "codes": ["D0150"]},
            {"id": "cleaning", "name": "Cleaning", "minutes": 60, "icon": "tooth"}]
clinic_registry.add("ox100001", "Mississauga", "oryx", {"CFG_CALENDAR_MAP": json.dumps(OX_MAP),
                                                         "CFG_SCHEDULER_TYPES": json.dumps(OX_TYPES),
                                                         "ORYX_OFFICE": "OFF"},
                    {"ORYX_USERNAME": "u", "ORYX_PASSWORD": "p"}, "test")


def probe(cid):
    if cid == "aroma":   # a Render clinic (not moved)
        return {"system": "Open Dental", "system_key": "opendental", "settings": {}}
    if cid == "ox100001":
        st = clinic_registry.get(cid)["settings"]
        return {"system": "Oryx", "system_key": "oryx",
                "settings": {k[4:]: {"value": json.loads(v) if v[:1] in "[{" else v} for k, v in st.items() if k.startswith("CFG_")}}
    st = clinic_registry.get(cid)["settings"]
    return {"system": "Open Dental", "system_key": "opendental",
            "settings": {k[4:]: {"value": json.loads(v) if v[:1] in "[{" else v} for k, v in st.items() if k.startswith("CFG_")}}


clinics.PROBE = probe
clinics.PROBE_TTL = 0
od_reads = []
booking.CHAIRS = lambda cid: od_reads.append(cid) or {"chairs": [{"num": "3", "name": "New Patient"}, {"num": "2", "name": "Post-OP"}]}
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
check("its Online booking tab: Forms (no Visit types card: services are on the forms), with Form 1 (the current "
      "form) and its current code",
      "Visit types" not in page and 'name="t_name_0"' not in page and ">Forms<" in page and "Add form" in page and "the current form" in page
      and "&lt;iframe src=&#34;https://pc.example.com/c/od100001/scheduler&#34;" in page)   # (escaped inside the code box)
check("a Render (not moved) Open Dental clinic: no Forms, and no editor (404)",
      ">Forms<" not in a.get("/dashboard/opendental/aroma/booking").get_data(as_text=True)
      and a.get("/dashboard/opendental/aroma/booking/forms/new").status_code == 404)
ed = a.get(base + "/forms/new").get_data(as_text=True)
check("the editor: no chairs list (Dec 2: each service's preferred chair), its visit types (no 'All visit types' box), hours",
      'name="op_3"' not in ed and 'name="op_2"' not in ed and "Post-OP" in ed and 'name="calendar"' not in ed
      and 'name="assign"' not in ed and 'name="all_types"' not in ed and 'name="type_emergency-exam"' in ed
      and 'name="break_on"' not in ed and 'name="ex_from_0"' in ed)
check("the editor looks like a booking-only clinic's: minutes and pictures on each service, 'Add service' rows "
      "(with codes and a chair)",
      'name="min_np-exam"' in ed and 'name="icon_np-exam"' in ed and 'name="new_name___i__"' in ed
      and 'name="new_min___i__"' in ed and 'name="new_icon___i__"' in ed and 'name="new_codes___i__"' in ed
      and 'name="new_op___i__"' in ed and "Any chair" in ed and "+ Add service" in ed)
check("no lunch break hint (each day's Exclude does it)", "left out of its GHL calendar" not in ed and "Lunch break" not in ed)
appmod._ghl_calendar_names = lambda cid: {}   # GHL not reachable: the editor still opens, its chairs to prefer listed
ed = a.get(base + "/forms/new").get_data(as_text=True)
check("GHL not reachable: the editor still opens, the preferred chairs listed",
      ">Post-OP</option>" in ed and "→ GHL calendar" not in ed)
r = save(base + "/forms/new", title="Emergencies", **{"type_emergency-exam": "1"}, op_2="1", hours_mode="own",
         open_0="1", from_0="08:00", to_0="11:00", **{"min_np-exam": "60", "icon_np-exam": "user-plus",
                                                       "min_emergency-exam": "60", "icon_emergency-exam": "alert"},
         new_name_0="", new_min_0="30", new_icon_0="tooth", new_codes_0="", new_op_0="")
forms = json.loads(st().get("CFG_SCHEDULER_FORMS") or "[]")
check("the first new form: Form 1 (the current form) is kept first, then the new one",
      r.status_code == 302 and [f["id"] for f in forms] == ["main", "emergencies"]
      and forms[0]["types"] == "*" and forms[0]["ops"] == [] and forms[0]["hours"] is None
      and forms[1]["ops"] == [] and forms[1]["types"] == ["emergency-exam"])   # (op_2: an old field, ignored)
check("its chairs' calendars and its visit types are untouched, and nothing is written to GHL",
      {k: st()[k] for k in before} == before and ghl_calls == [])
page = a.get(base).get_data(as_text=True)
check("the Forms list: both forms, each with its code",
      "&lt;iframe src=&#34;https://pc.example.com/c/od100001/scheduler?form=emergencies&#34;" in page and "the current form" in page)
ed = a.get(base + "/forms/main").get_data(as_text=True)
check("Form 1 can be edited (every service switched on, no chair switched on = every chair)",
      re.search(r'name="type_np-exam" value="1"[^>]*checked', ed) is not None
      and re.search(r'name="type_emergency-exam" value="1"[^>]*checked', ed) is not None
      and not re.search(r'name="op_\d" value="1" checked', ed))
save(base + "/forms/main", title="", all_types="1", hours_mode="own", open_0="1", from_0="09:00", to_0="17:00",
     ex_from_0="12:00", ex_to_0="13:00")
forms = json.loads(st()["CFG_SCHEDULER_FORMS"])
check("editing Form 1: still 'main', first, all types; an excluded time added to its own hours",
      forms[0]["id"] == "main" and forms[0]["types"] == "*" and forms[0]["breaks"] == {"0": [["12:00", "13:00"]]})
save(base + "/forms/main", title="", all_types="1", hours_mode="clinic")   # back to the clinic's hours, as before
print("--- services changed on an Open Dental clinic's form")


def types_now():
    return json.loads(st()["CFG_SCHEDULER_TYPES"])


r = save(base + "/forms/emergencies", title="Emergencies", **{"type_emergency-exam": "1"}, op_2="1",
         hours_mode="clinic", **{"min_emergency-exam": "45", "icon_emergency-exam": "tooth"})
check("its minutes and picture changed on the form: saved to the visit type, chair and codes kept",
      r.status_code == 302 and types_now()[1] == {"id": "emergency-exam", "name": "Emergency Exam", "minutes": 45,
                                                  "icon": "tooth", "op": 2}
      and types_now()[0] == TYPES[0] and st()["CFG_CALENDAR_MAP"] == before["CFG_CALENDAR_MAP"] and ghl_calls == [])
r = save(base + "/forms/emergencies", title="Emergencies", **{"type_emergency-exam": "1"}, op_2="1",
         hours_mode="clinic", new_name_0="Root Canal Consult", new_min_0="45", new_icon_0="tooth",
         new_codes_0="D0140, D0220", new_op_0="2")
forms = json.loads(st()["CFG_SCHEDULER_FORMS"])
check("a service typed on the form: a new visit type (its codes and chair), and on this form",
      r.status_code == 302 and types_now()[2] == {"id": "root-canal-consult", "name": "Root Canal Consult",
                                                  "minutes": 45, "icon": "tooth", "op": 2, "codes": ["D0140", "D0220"]}
      and forms[1]["types"] == ["emergency-exam", "root-canal-consult"]
      and st()["CFG_CALENDAR_MAP"] == before["CFG_CALENDAR_MAP"])
page = a.get(base + "/forms/main").get_data(as_text=True)
check("it is listed on every form's editor with its codes and chair",
      'value="Root Canal Consult"' in page and 'value="D0140, D0220"' in page)
r = save(base + "/forms/emergencies", title="Emergencies", **{"type_emergency-exam": "1"}, hours_mode="clinic",
         new_name_0="emergency exam", new_min_0="30", new_icon_0="tooth")
check("typing a service the clinic already has uses it (no second one)",
      len(types_now()) == 3 and json.loads(st()["CFG_SCHEDULER_FORMS"])[1]["types"] == ["emergency-exam"])
kept = (st()["CFG_SCHEDULER_TYPES"], st()["CFG_SCHEDULER_FORMS"])
for why, extra, says in [
        ("a code that isn't a procedure code", dict(new_name_0="X-ray", new_min_0="30", new_icon_0="xray",
                                                    new_codes_0="D0140; drop"), "procedure code"),
        ("a chair that isn't bookable online", dict(new_name_0="X-ray", new_min_0="30", new_icon_0="xray",
                                                    new_op_0="9"), "chair"),
        ("minutes not in steps of 5", {"min_emergency-exam": "42"}, "steps of 5"),
        ("minutes out of range", dict(new_name_0="X-ray", new_min_0="2", new_icon_0="xray"), "between 5 and 480")]:
    r = save(base + "/forms/emergencies", title="Emergencies", **{"type_emergency-exam": "1"}, hours_mode="clinic",
             **extra)
    check(f"refused, nothing saved: {why}", r.status_code == 200 and says in r.get_data(as_text=True)
          and (st()["CFG_SCHEDULER_TYPES"], st()["CFG_SCHEDULER_FORMS"]) == kept)
many = {f"new_name_{i}": f"Extra {i}" for i in range(3)} | {f"new_min_{i}": "30" for i in range(3)} \
    | {f"new_icon_{i}": "tooth" for i in range(3)}
for i in range(2):   # 3 now + 6 = 9; then 3 more = 12 > 10 (the most the Visit types list holds)
    save(base + "/forms/emergencies", title="Emergencies", **{"type_emergency-exam": "1"}, hours_mode="clinic",
         **{k: (v + str(i) if k.startswith("new_name") else v) for k, v in many.items()})
check("up to 10 visit types", len(types_now()) == 9)
r = save(base + "/forms/emergencies", title="Emergencies", **{"type_emergency-exam": "1"}, hours_mode="clinic",
         **{k: (v + "9" if k.startswith("new_name") else v) for k, v in many.items()})
check("more than 10 visit types: refused (the Visit types list holds 10)",
      r.status_code == 200 and "10 visit types" in r.get_data(as_text=True) and len(types_now()) == 9)
real_overridden = booking.overridden   # visit types also set on Render (its Secret File): that one wins
booking.overridden = lambda cid, names=booking.NAMES: [n for n in names if n == "SCHEDULER_TYPES"]
r = save(base + "/forms/emergencies", title="Emergencies", **{"type_emergency-exam": "1"}, hours_mode="clinic",
         **{"min_emergency-exam": "50"})
check("visit types also set on Render: a change to them is refused (it wouldn't take effect)",
      r.status_code == 200 and "Render" in r.get_data(as_text=True) and types_now()[1]["minutes"] == 45)
r = save(base + "/forms/emergencies", title="Emergencies 2", **{"type_emergency-exam": "1"}, hours_mode="clinic",
         **{"min_emergency-exam": "45"})
check("... but a form saved without changing them is fine",
      r.status_code == 302 and json.loads(st()["CFG_SCHEDULER_FORMS"])[1]["title"] == "Emergencies 2")
booking.overridden = real_overridden
st_types_before_delete = st()["CFG_SCHEDULER_TYPES"]
r = a.post(base + "/forms/main/delete", data={"csrf": csrf_of(a.get(base))})
check("Form 1 can't be deleted (the website's current code opens it)",
      [f["id"] for f in json.loads(st()["CFG_SCHEDULER_FORMS"])] == ["main", "emergencies"])
a.post(base + "/forms/emergencies/delete", data={"csrf": csrf_of(a.get(base))})
check("deleting another form: gone, Form 1 kept, chairs and visit types untouched",
      [f["id"] for f in json.loads(st()["CFG_SCHEDULER_FORMS"])] == ["main"]
      and st()["CFG_CALENDAR_MAP"] == before["CFG_CALENDAR_MAP"] and st()["CFG_SCHEDULER_TYPES"] == st_types_before_delete)
print("--- every detail of a service on the form (Dec 2: the Visit types card is gone)")
types_kept, forms_kept = st()["CFG_SCHEDULER_TYPES"], st()["CFG_SCHEDULER_FORMS"]
r = save(base, c_name="Welland", open_0="1", from_0="09:00", to_0="17:00", step="30", notice="4", window="60")
check("saving the tab (details, hours, rules) keeps the visit types and the forms",
      r.status_code == 200 and 'class="saved"' in r.get_data(as_text=True) and json.loads(st()["CFG_SCHEDULER_HOURS"]) ==
      {"0": [["09:00", "17:00"]]} and st()["CFG_SCHEDULER_TYPES"] == types_kept and st()["CFG_SCHEDULER_FORMS"] == forms_kept)
ed = a.get(base + "/forms/main").get_data(as_text=True)


def selected(html, name):
    m = re.search(r'name="' + re.escape(name) + r'"[^>]*>(.*?)</select>', html, re.S)
    o = re.search(r'<option value="([^"]*)" selected', m.group(1)) if m else None
    return o.group(1) if o else ("" if m else None)


check("each service on the form: its name, minutes, chair, codes, picture and Remove",
      'name="name_np-exam"' in ed and 'value="New Patient Exam"' in ed and 'name="min_np-exam"' in ed
      and selected(ed, "svc_op_np-exam") == "3" and 'name="codes_np-exam"' in ed and 'value="D0150"' in ed
      and 'name="icon_np-exam"' in ed and 'name="remove_np-exam"' in ed and 'name="confirm_remove"' in ed)
main_post = dict(title="", all_types="1", hours_mode="clinic")
r = save(base + "/forms/main", **main_post, **{"name_emergency-exam": "Urgent  Exam", "svc_op_emergency-exam": "3",
                                                "codes_emergency-exam": "D0140, D9110"})
check("renamed, its chair and codes changed on the form (same id, so every form keeps it)",
      r.status_code == 302 and types_now()[1] == {"id": "emergency-exam", "name": "Urgent Exam", "minutes": 45,
                                                  "icon": "tooth", "op": 3, "codes": ["D0140", "D9110"]}
      and st()["CFG_CALENDAR_MAP"] == before["CFG_CALENDAR_MAP"])
r = save(base + "/forms/main", **main_post, **{"svc_op_emergency-exam": "", "codes_emergency-exam": ""})
check("chair set to 'Any chair' and codes emptied: both gone from the visit type",
      r.status_code == 302 and types_now()[1] == {"id": "emergency-exam", "name": "Urgent Exam", "minutes": 45,
                                                  "icon": "tooth"})
kept = (st()["CFG_SCHEDULER_TYPES"], st()["CFG_SCHEDULER_FORMS"])
for why, extra, says in [("a name emptied", {"name_emergency-exam": ""}, "Remove"),
                         ("two services with one name", {"name_emergency-exam": "new patient exam"}, "already"),
                         ("a chair that isn't bookable", {"svc_op_emergency-exam": "9"}, "chair"),
                         ("a code that isn't a code", {"codes_emergency-exam": "D01; x"}, "procedure code")]:
    r = save(base + "/forms/main", **main_post, **extra)
    check(f"refused, nothing saved: {why}", r.status_code == 200 and says in r.get_data(as_text=True)
          and (st()["CFG_SCHEDULER_TYPES"], st()["CFG_SCHEDULER_FORMS"]) == kept)
t7 = json.loads(st()["CFG_SCHEDULER_TYPES"])
t7[2]["op"] = 7   # its chair is no longer bookable online
clinic_registry.update_settings("od100001", {"CFG_SCHEDULER_TYPES": json.dumps(t7)})
ed = a.get(base + "/forms/main").get_data(as_text=True)
check("a chair no longer bookable online is still shown as the service's chair (not silently dropped)",
      selected(ed, "svc_op_root-canal-consult") == "7" and "not bookable online" in ed)
r = save(base + "/forms/main", **main_post, **{"svc_op_root-canal-consult": "7"})
check("... and saving the form without touching it keeps it", r.status_code == 302 and types_now()[2]["op"] == 7)
print("--- removing a service (from every form)")
r = save(base + "/forms/new", title="Kids", **{"type_root-canal-consult": "1"}, hours_mode="clinic")
check("a form with one service", r.status_code == 302
      and json.loads(st()["CFG_SCHEDULER_FORMS"])[1]["types"] == ["root-canal-consult"])
kept = (st()["CFG_SCHEDULER_TYPES"], st()["CFG_SCHEDULER_FORMS"])
r = save(base + "/forms/main", **main_post, **{"remove_root-canal-consult": "1"}, confirm_remove="1")
check("refused when a form would be left with no service (it names the form)",
      r.status_code == 200 and "Kids" in r.get_data(as_text=True)
      and (st()["CFG_SCHEDULER_TYPES"], st()["CFG_SCHEDULER_FORMS"]) == kept)
save(base + "/forms/kids", title="Kids", **{"type_root-canal-consult": "1", "type_np-exam": "1"}, hours_mode="clinic")
kept = (st()["CFG_SCHEDULER_TYPES"], st()["CFG_SCHEDULER_FORMS"])
r = save(base + "/forms/main", **main_post, **{"remove_root-canal-consult": "1"})
check("Remove needs 'Yes, remove them' ticked too: nothing removed without it",
      r.status_code == 200 and "also switch on" in r.get_data(as_text=True)
      and (st()["CFG_SCHEDULER_TYPES"], st()["CFG_SCHEDULER_FORMS"]) == kept)
r = save(base + "/forms/main", **main_post, **{"remove_root-canal-consult": "1"}, confirm_remove="1")
forms = json.loads(st()["CFG_SCHEDULER_FORMS"])
check("removed: gone from the visit types and from every form; the others kept",
      r.status_code == 302 and "root-canal-consult" not in [t["id"] for t in types_now()]
      and len(types_now()) == 8 and forms[1]["types"] == ["np-exam"] and forms[0]["types"] == "*"
      and st()["CFG_CALENDAR_MAP"] == before["CFG_CALENDAR_MAP"])
r = save(base + "/forms/main", **main_post, confirm_remove="1",
         **{f"remove_{t['id']}": "1" for t in types_now()})
check("removing every service: refused", r.status_code == 200 and "at least one" in r.get_data(as_text=True)
      and len(types_now()) == 8)

clinic_registry.add("od100002", "Plain", "opendental", {"CFG_CALENDAR_MAP": json.dumps(CMAP)},
                    {"OPENDENTAL_CUSTOMER_KEY": "k"}, "test")
r = save("/dashboard/opendental/od100002/booking/forms/new", title="Kids", all_types="1", hours_mode="clinic",
         **{f"min_{t['id']}": str(t["minutes"]) for t in booking.DEFAULT_TYPES},
         **{f"icon_{t['id']}": t["icon"] for t in booking.DEFAULT_TYPES})
check("a clinic on the standard visit types: a form saved without changing them leaves them unsaved (still standard)",
      r.status_code == 302 and "CFG_SCHEDULER_TYPES" not in clinic_registry.get("od100002")["settings"])

print("--- Mississauga: an Oryx clinic run from the dashboard")
ox = "/dashboard/oryx/ox100001/booking"
ox_before = {k: clinic_registry.get("ox100001")["settings"][k] for k in ("CFG_CALENDAR_MAP",)}
od_reads.clear()
page = a.get(ox)
html = page.get_data(as_text=True)
check("its Online booking tab opens: details, hours, rules and Forms (Form 1 = its current form), no Visit types card",
      page.status_code == 200 and "Opening hours" in html and "Visit types" not in html and ">Forms<" in html
      and "the current form" in html and "Add form" in html)
check("nothing is read from Open Dental, no Open Dental schedule option",
      od_reads == [] and "Follows the Open Dental schedule" not in html)
menu = a.get("/dashboard/oryx/ox100001/pipeline").get_data(as_text=True)
check("its tabs lead to Online booking: inside Setup for Profound (Dec 7)", "/dashboard/clinics/ox100001/setup" in menu
      and 'id="hours"' in a.get("/dashboard/clinics/ox100001/setup").get_data(as_text=True))
ed = a.get(ox + "/forms/new").get_data(as_text=True)
check("the editor: Dr. Sam and Dr. Lee as preferred calendars (no calendars list), never another GHL calendar",
      'name="op_provider:13"' not in ed and '<option value="provider:14"' in ed and 'name="calendar"' not in ed and od_reads == [])
r = save(ox + "/forms/new", title="Dr. Lee only", all_types="1", **{"op_provider:14": "1"}, hours_mode="clinic")
oxst = clinic_registry.get("ox100001")["settings"]
forms = json.loads(oxst.get("CFG_SCHEDULER_FORMS") or "[]")
check("a form: Form 1 first, then it (any of its calendars); its calendar list untouched",
      r.status_code == 302 and [f["id"] for f in forms] == ["main", "dr-lee-only"] and forms[1]["ops"] == []
      and {k: oxst[k] for k in ox_before} == ox_before and ghl_calls == [])
ed = a.get(ox + "/forms/dr-lee-only").get_data(as_text=True)
check("the Oryx editor: minutes and pictures, new rows with a preferred calendar and no codes box",
      'name="min_consult"' in ed and 'name="new_op___i__"' in ed and "Any calendar" in ed and "Dr. Lee" in ed
      and 'name="new_codes___i__"' not in ed)
r = save(ox + "/forms/dr-lee-only", title="Dr. Lee only", all_types="1", **{"op_provider:14": "1"},
         hours_mode="clinic", new_name_0="Whitening", new_min_0="60", new_icon_0="sparkle", new_op_0="provider:14")
oxst = clinic_registry.get("ox100001")["settings"]
check("a service typed on an Oryx form: a visit type with its preferred calendar; the others' codes kept",
      r.status_code == 302 and json.loads(oxst["CFG_SCHEDULER_TYPES"]) == OX_TYPES + [
          {"id": "whitening", "name": "Whitening", "minutes": 60, "icon": "sparkle", "op": "provider:14"}]
      and {k: oxst[k] for k in ox_before} == ox_before)
ed = a.get(ox + "/forms/main").get_data(as_text=True)
check("the Oryx editor: each service's preferred calendar (from its calendar list), no codes box",
      selected(ed, "svc_op_consult") == "provider:13" and "Dr. Sam" in ed and 'name="codes_consult"' not in ed
      and 'name="name_consult"' in ed and od_reads == [])
r = save(ox + "/forms/main", title="", all_types="1", hours_mode="clinic", **{"svc_op_consult": "provider:14",
                                                                             "min_consult": "45"})
oxst = clinic_registry.get("ox100001")["settings"]
check("its preferred calendar and minutes changed on the form; its codes kept (never written to Oryx anyway)",
      r.status_code == 302 and json.loads(oxst["CFG_SCHEDULER_TYPES"])[0] == {
          "id": "consult", "name": "Consultation", "minutes": 45, "icon": "clipboard", "op": "provider:14",
          "codes": ["D0150"]} and {k: oxst[k] for k in ox_before} == ox_before)
kept = oxst["CFG_SCHEDULER_TYPES"]
r = save(ox, c_name="Mississauga", open_0="1", from_0="09:00", to_0="17:00", step="30", notice="4", window="60")
oxst = clinic_registry.get("ox100001")["settings"]
check("saving its tab keeps its visit types, forms and calendar list",
      r.status_code == 200 and oxst["CFG_SCHEDULER_TYPES"] == kept
      and [f["id"] for f in json.loads(oxst["CFG_SCHEDULER_FORMS"])] == ["main", "dr-lee-only"]
      and {k: oxst[k] for k in ox_before} == ox_before)

print("--- an Oryx clinic whose bookings go into Oryx: its services have codes")
clinic_registry.update_settings("ox100001", {"CFG_ORYX_WRITES": "test"}); clinics._cache.clear()
ed = a.get(ox + "/forms/main").get_data(as_text=True)
check("the codes box is there, for old and new services, and says what it does in Oryx",
      'name="codes_consult"' in ed and 'name="new_codes___i__"' in ed and "clinic&#39;s treatment buttons in Oryx" in ed.replace("'", "&#39;") and "Open Dental appointment" not in ed)
r = save(ox + "/forms/main", title="", all_types="1", hours_mode="clinic", codes_consult="01103, 02144")
check("saved", r.status_code == 302 and json.loads(clinic_registry.get("ox100001")["settings"]["CFG_SCHEDULER_TYPES"])[0]["codes"] == ["01103", "02144"])

if failed:
    print(f"{failed} failed")
    sys.exit(1)
print("all passed")

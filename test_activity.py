"""Tests for the Activity log:  python test_activity.py"""
import json
import os
import re
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = tempfile.mkdtemp()
os.environ.update(DATA_ROOT=ROOT, DATA_DIR=ROOT, DASHBOARD_DIR=os.path.join(ROOT, "dashboard"), DASHBOARD_SECRET_KEY="x" * 40,
                  DASHBOARD_INSECURE_COOKIES="1", DASHBOARD_CLINIC_ACCESS="1", DASHBOARD_CLINICS="welland,aroma",
                  DASHBOARD_NIGHTLY_SCAN="0")
from werkzeug.security import generate_password_hash  # noqa: E402

from dashboard import activity, clinics, create_app, store  # noqa: E402

# 1. the program's own words, from a pretend project folder
proj = os.path.join(ROOT, "proj")
os.makedirs(os.path.join(proj, "deploy"))
open(os.path.join(proj, "handlers.py"), "w").write(
    'print(f"Scheduler: {name} booked {kind} for {when}")\n'
    'print("Created contact for patient", n)\nprint("Appointment status Scheduled -> already linked")\n'
    'log.error("GHL response body: %s", b)\n')
open(os.path.join(proj, "deploy", "handlers.py"), "w").write('print("Zebedee")\n')        # deploy copies skipped
open(os.path.join(proj, "test_x.py"), "w").write('print("Smithers")\n')                    # tests skipped
w = activity.vocab(proj)
assert "scheduler" in w and "booked" in w and "zebedee" not in w and "smithers" not in w

# 2. redaction
r = activity.redact("Scheduler: Johnathan Smithers booked 'Cosmetic Consultation' for 2026-11-18 09:00 (abc123XYZ456)", w)
assert "Johnathan" not in r and "Smithers" not in r and "Cosmetic" not in r
assert r.startswith("Scheduler: … booked") and "2026-11-18 09:00" in r and "abc123XYZ456" in r, r
r = activity.redact("Created contact first_name='Mary' phone=+1 416 555 0123 jane.doe@gmail.com for patient 1234", w)
assert "Mary" not in r and "416" not in r and "jane" not in r and "[phone]" in r and "[email]" in r and "1234" in r, r
r = activity.redact('GHL response body: {"firstName":"Jane","email":"x@y.ca"}', w)
assert "Jane" not in r and r.endswith("[hidden]"), r
assert activity.redact("Appointment 40497: status Scheduled -> already linked", w) == \
    "Appointment 40497: status Scheduled -> already linked"

# 2b. times shown in the clinics' zone (the server's clock is read as the server's own zone)
from datetime import datetime, timezone  # noqa: E402
from zoneinfo import ZoneInfo  # noqa: E402
utc = datetime(2026, 11, 19, 2, 48, 44, tzinfo=timezone.utc)
server = utc.astimezone().strftime("%Y-%m-%d %H:%M:%S")
assert activity.local(f"[{server}] Appointment 99", ZoneInfo("America/Toronto")) == "[2026-11-18 21:48:44] Appointment 99"
assert activity.local("no time here") == "no time here"

# 3. record, newest first, search, trim
for i in range(5):
    activity.record("welland", f"line {i} Secret Name\n")
assert activity.lines("welland", 3) == ["line 4 Secret Name", "line 3 Secret Name", "line 2 Secret Name"]
assert activity.lines("welland", 10, "LINE 1") == ["line 1 Secret Name"]
old = activity.MAX_BYTES
activity.MAX_BYTES = 2000
for i in range(200):
    activity.record("aroma", f"row {i:04d} " + "x" * 40)
size = os.path.getsize(os.path.join(ROOT, "dashboard", "activity", "aroma.log"))
assert size <= 2000 and activity.lines("aroma", 1) == ["row 0199 " + "x" * 40]
assert all(l.startswith("row ") for l in activity.lines("aroma", 500))                   # no half line kept
activity.MAX_BYTES = old
activity.record("bad/../id", "x")                                                       # never raises

# 4. the launcher tap
import clinic_registry  # noqa: E402


class FakeClinic:
    id = "welland"


class FakeLauncher:
    Clinic = FakeClinic


clinic_registry._tap_output(FakeLauncher)
FakeClinic()._pump(type("P", (), {"stdout": iter(["tapped line\n"])})())
assert activity.lines("welland", 1) == ["tapped line"]

# 5. the screen
activity._VOCAB = w | {"tapped", "line"}
clinics.PROBE = lambda cid: {"system": "Open Dental", "system_key": "opendental", "settings": {}}
store.add_user("boss@profound.ca", "profound_admin", "")
store.add_user("staff@profound.ca", "profound_staff", "")
store.add_user("admin@welland.ca", "clinic_admin", "welland")
f = os.path.join(ROOT, "dashboard", "users.json")
users = json.load(open(f))
for e in users:
    users[e].update(hash=generate_password_hash("pw-123456789"), must_change=False)
json.dump(users, open(f, "w"))
app = create_app()


def raws(d):
    return [e["raw"] for e in d["events"]]


def login(email):
    c = app.test_client()
    tok = re.search(r'name="csrf" value="([^"]+)"', c.get("/dashboard/login").get_data(as_text=True)).group(1)
    c.post("/dashboard/login", data={"email": email, "password": "pw-123456789", "csrf": tok})
    return c


url = "/dashboard/opendental/welland/activity"
c = login("staff@profound.ca")
page = c.get(url).get_data(as_text=True)
assert "tapped line" in page and "Secret Name" not in page and "Show full lines" not in page
assert "Secret Name" not in c.get(url + "?full=1").get_data(as_text=True)               # staff: never full
assert "opened activity log (full lines)" not in [e["action"] for e in store.read_audit()]
c = login("boss@profound.ca")
assert "Show full lines" in c.get(url).get_data(as_text=True)
page = c.get(url + "?full=1&q=line+3").get_data(as_text=True)
assert "line 3 Secret Name" in page and "line 4" not in page
assert "opened activity log (full lines)" in [e["action"] for e in store.read_audit()]
tabs_ = c.get("/dashboard/opendental/welland/pipeline").get_data(as_text=True).split('class="tabs"')[1].split("</nav>")[0]
assert "Activity log</a>" not in tabs_ and c.get(url).status_code == 200   # Dec 2: hidden from the tabs, the page still opens
# 6. live lines: only what's new, hidden the same way, search, full only for Profound admin, trimmed log → reset
page = c.get(url).get_data(as_text=True)
after = int(re.search(r'data-after="(\d+)"', page).group(1))
assert "activity.js" in page and "/activity/new" in page
js = c.get("/dashboard/static/activity.js")
assert js.status_code == 200 and "textContent" in js.get_data(as_text=True)
activity.record("welland", "line 9 Secret Name")
activity.record("welland", "tapped line 10")
d = c.get(f"{url}/new?after={after}").get_json()
assert raws(d) == ["tapped line 10", "line 9 …"] and not d["reset"] and d["after"] > after, d   # newest first, hidden
assert c.get(f"{url}/new?after={d['after']}").get_json()["events"] == []                    # nothing new
assert raws(c.get(f"{url}/new?after={after}&full=1").get_json())[1] == "line 9 Secret Name"
assert raws(c.get(f"{url}/new?after={after}&q=secret").get_json()) == ["line 9 …"]
r = c.get(f"{url}/new?after=99999999").get_json()                                          # log trimmed since
assert r["reset"] and raws(r)[0] == "tapped line 10"
audits = [e["action"] for e in store.read_audit()].count("opened activity log (full lines)")
with c.session_transaction() as sess:
    sess["last"] = 1000.0 + __import__("time").time() - 1000.0 - 60
    before = sess["last"]
c.get(f"{url}/new?after=0")
with c.session_transaction() as sess:
    assert sess["last"] == before                      # the live log doesn't keep a session awake
assert [e["action"] for e in store.read_audit()].count("opened activity log (full lines)") == audits
staff = login("staff@profound.ca")
assert raws(staff.get(f"{url}/new?after={after}&full=1").get_json())[1] == "line 9 …"     # staff: never full
c = login("admin@welland.ca")
assert c.get(f"{url}/new?after=0").status_code == 403
assert c.get(url).status_code == 403
assert "Activity log</a>" not in c.get("/dashboard/opendental/welland/pipeline").get_data(as_text=True)
# friendly events: an error line becomes a "⚠" card, a synced change a "✓" card; the chips filter them
activity.record("welland", "[2026-11-19 09:22:50] Appointment 100 added to Sample's opportunity X -> moved to Appointment Booked.")
activity.record("welland", "ERROR: 400 Client Error: Bad Request for url: https://services.leadconnectorhq.com/x")
b2 = login("boss@profound.ca")
page = b2.get(url).get_data(as_text=True)
assert "Card moved to Appointment Booked" in page and "Couldn&#39;t complete a change in GHL" in page and "Show details" in page
assert "⚠ Errors · 1" in page
err = b2.get(url + "?show=errors").get_data(as_text=True)
assert "Couldn&#39;t complete a change in GHL" in err and "Card moved to Appointment Booked" not in err
syn = b2.get(url + "?show=synced").get_data(as_text=True)
assert "Card moved to Appointment Booked" in syn and "Couldn&#39;t complete" not in syn
d = b2.get(url + "/new?after=0&show=errors").get_json()
assert [e["kind"] for e in d["events"]] == ["error"] and d["events"][0]["icon"] == "⚠"
assert activity.event("[2026-11-19 09:22:46] x is on lead 'Mike' (C) -> the same person (marketing win)")["title"] \
    == "Lead matched to a patient (marketing win)"
# GHL's raw answer ("error":"Not Found" inside) is a technical detail, not an error card; real failures still are
ev = activity.event('[2026-11-20 00:01:02]   DEBUG - GHL response body: {"statusCode":404,"error":"Not Found",'
                    '"message":"Opportunity not found","code":"OPPORTUNITY_NOT_FOUND"}')
assert (ev["kind"], ev["title"]) == ("info", "Technical detail") and not activity.keep(ev, "errors")
assert activity.event("[2026-11-20 00:01:03] ERROR: 400 Client Error: Bad Request for url: x")["kind"] == "error"
assert activity.event("[2026-11-20 00:01:04] Oryx: couldn't add patient X to GHL: 400")["kind"] == "error"
assert activity.event("[2026-11-20 00:01:05] Checked the error log: nothing new")["kind"] == "info"
shutil.rmtree(ROOT, ignore_errors=True)
print("ok  Activity log: recorded per clinic, newest first, search, trimmed, patient details hidden, Profound only")
ev = activity.event("[2026-11-24 01:39:18] WARNING: Open Dental isn't answering (400 Client Error: Bad Request). "
                    "The office computer that runs the eConnector may be asleep or turned off.")
assert (ev["kind"], ev["title"]) == ("error", "Open Dental not answering"), ev
ev = activity.event("[2026-11-24 02:05:00] Open Dental answers again (it didn't for 26 min) -> checking what was missed.")
assert (ev["kind"], ev["title"]) == ("synced", "Open Dental is back, catching up"), ev
# a check that changed nothing is not "Appointment cancelled", even if its sentence says "cancelled"
ev = activity.event("[2026-11-24 09:56:21] Arrived check: appointment 38392 isn't linked to a card (or is cancelled); nothing to move.")
assert (ev["kind"], ev["title"]) == ("info", "Checked whether the patient arrived"), ev
ev = activity.event("[2026-11-24 09:56:22] Opportunity X: 2026-11-20 10:00:00 was already booked and cancelled; set a new date to rebook.")
assert (ev["kind"], ev["title"]) == ("info", "Card checked"), ev
ev = activity.event("[2026-11-24 09:56:23] Opportunity X is lost -> appointment 5 cancelled.")
assert (ev["kind"], ev["title"]) == ("synced", "Appointment cancelled"), ev     # a real cancellation still is
# Nov 30 (Patrice): two appointments in one chair is allowed, and a clinic may not want a Procedures field in GHL:
# neither is an error -- old log lines (WARNING ...) and new ones are notes.
for line in ("[2026-11-30 11:04:36] WARNING: appointments 38221 and 38222 overlap at 2027-01-28 15:30:00 (same chair). "
             "Delete or move one of them in Open Dental.",
             "[2026-11-30 11:04:49] WARNING: no 'Procedures' custom field found on opportunities -- skipping it "
             "(the card's Value is still set).",
             "[2026-11-30 11:04:50] WARNING: no 'Existing Patient' custom field found on opportunities; can't tick it.",
             "[2026-11-30 11:05:00] Note: appointments 38221 and 38222 share the time 2027-01-28 15:30:00 (same chair).",
             "[2026-11-30 11:05:01] Note: no 'Procedures' field on this clinic's GHL cards, so procedures aren't written "
             "(the card's Value is still set)."):
    ev = activity.event(line)
    assert ev["kind"] == "info" and ev["title"] == "Note (nothing wrong)", (line, ev)
ev = activity.event("[2026-11-30 11:06:00] WARNING: couldn't set Procedures for appointment 5: 400")
assert ev["kind"] == "error", ev                                   # a real failure to write still is one
import calendar_sync, handlers  # noqa: E402
src = open(calendar_sync.__file__).read() + open(handlers.__file__).read()
assert "WARNING: appointments" not in src and "WARNING: no 'Procedures'" not in src \
    and "WARNING: no 'Existing Patient'" not in src, "the sync still writes these as WARNING"
print("\nALL ACTIVITY TESTS PASSED")

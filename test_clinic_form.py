"""Tests for the connection form (phase 3): add a clinic from the dashboard, connect its GHL, pick its pipeline,
start it. Uses the real launcher.py from this folder, a stand-in for the clinic's program, a local SQLite file for
the database and a fake GHL. Nothing real is touched.

    python test_clinic_form.py
"""
import html
import json
import os
import re
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = tempfile.mkdtemp()
os.environ.update(VAULT_SQLITE=os.path.join(ROOT, "vault.db"), DATABASE_URL="", DATA_ROOT=ROOT, DATA_DIR=ROOT,
                  DASHBOARD_DIR=os.path.join(ROOT, "dashboard"), DASHBOARD_SECRET_KEY="x" * 40,
                  DASHBOARD_INSECURE_COOKIES="1", GHL_APP_CLIENT_ID="app1-x", GHL_APP_CLIENT_SECRET="s",
                  CLINICS="demo", DEMO__GHL_PRIVATE_TOKEN="pt", DEMO__GHL_LOCATION_ID="LOC-DEMO",
                  DEMO__GHL_PIPELINE_ID="P", DEMO__GHL_STAGE_ID_NEW_APPOINTMENT="S", DEMO__WEBHOOK_SECRET="w",
                  DEMO__OPENDENTAL_CUSTOMER_KEY="k",
                  NEWSMILE__CFG_INTEGRATION_START="2026-12-01")      # typed on Render: must win over the form
os.environ.pop("DASHBOARD_CLINICS", None)

import vault  # noqa: E402

os.environ["VAULT_KEY"] = vault.make_key()
import launcher  # noqa: E402

launcher.CHILD_CMD = [sys.executable, "-c", "import time; time.sleep(60)"]   # stands in for one clinic's program
import clinic_registry  # noqa: E402
import ghl_oauth  # noqa: E402

clinic_registry.install(launcher, os.environ)
assert launcher.missing_settings({"CFG_PMS": "opendental", "OPENDENTAL_CUSTOMER_KEY": "k"}) and \
    "GHL_PRIVATE_TOKEN" in launcher.missing_settings({"CFG_PMS": "opendental"})
assert "GHL_PRIVATE_TOKEN" not in launcher.missing_settings({"CFG_PMS": "opendental", "CFG_GHL_AUTH": "app"})


class Resp:
    def __init__(self, code, body):
        self.status_code, self.body = code, body

    def json(self):
        return self.body


PIPES = {"pipelines": [
    {"id": "PIPE-MAIN", "name": "General Dentistry", "stages": [
        {"id": "ST-NEW", "name": "New Lead", "position": 0}, {"id": "ST-BOOKED", "name": "Appointment Booked", "position": 1},
        {"id": "ST-TREAT", "name": "Treatment Started", "position": 2}, {"id": "ST-EXIST", "name": "Existing Patient", "position": 3}]},
    {"id": "PIPE-OTHER", "name": "Invisalign", "stages": [{"id": "ST-INV", "name": "Consult", "position": 0}]}]}


class FakeGHL:
    location = "LOC-NEW"

    def post(self, url, data=None, headers=None, timeout=None, **kw):
        return Resp(200, {"access_token": "A1", "refresh_token": "R1", "expires_in": 86399,
                          "locationId": self.location, "companyId": "co"})

    def get(self, url, headers=None, params=None, timeout=None, **kw):
        if url.endswith("/opportunities/pipelines"):
            assert headers["Authorization"] == "Bearer A1" and params["locationId"] == self.location
            return Resp(200, PIPES)
        return Resp(200, {"location": {"name": "New Smile GHL"}})


import requests  # noqa: E402

g = FakeGHL()
requests.post, requests.get = g.post, g.get

from werkzeug.security import generate_password_hash  # noqa: E402

from dashboard import clinics, create_app, store  # noqa: E402

def probe(cid):
    """Stands in for dashboard/probe.py (which needs the real config.py): reads the clinic's settings the same way."""
    pre = launcher.env_prefix(cid)
    key = os.environ.get(pre + "CFG_PMS", "opendental")
    loc = os.environ.get(pre + "CFG_GHL_LOCATION_ID") or os.environ.get(pre + "GHL_LOCATION_ID")
    return {"system": "Oryx" if key == "oryx" else "Open Dental", "system_key": key,
            "settings": {"GHL_LOCATION_ID": {"secret": False, "value": loc}}}


clinics.PROBE = probe
clinics.PROBE_TTL = 0
store.add_user("boss@profoundmarketing.com", "profound_admin")
store.add_user("staff@profoundmarketing.com", "profound_staff")
users = json.load(open(os.path.join(ROOT, "dashboard", "users.json")))
for e in users:
    users[e].update(hash=generate_password_hash("pw-123456789"), must_change=False)
json.dump(users, open(os.path.join(ROOT, "dashboard", "users.json"), "w"))
app = create_app()
app.config["TESTING"] = True


def csrf_of(resp):
    m = re.search(r'name="csrf" value="([^"]+)"', resp.get_data(as_text=True))
    return m.group(1) if m else ""


def login(c, email):
    c.post("/dashboard/login", data={"email": email, "password": "pw-123456789", "csrf": csrf_of(c.get("/dashboard/login"))})


s = app.test_client()
login(s, "staff@profoundmarketing.com")
assert s.get("/dashboard/clinics/new").status_code == 403                  # Profound admin only
a = app.test_client()
login(a, "boss@profoundmarketing.com")
assert "Add a clinic" in a.get("/dashboard/overview").get_data(as_text=True)
# the id is made for it: OD / OX + 6 random digits, never one in use
real_make_id = clinic_registry.make_id
for pms, tag in [("opendental", "od"), ("oryx", "ox")]:
    got = real_make_id("Any Name", pms)
    assert re.fullmatch(tag + r"[1-9]\d{5}", got) and launcher.ID_RE.match(got), got
assert len({real_make_id("x", "opendental") for _ in range(30)}) > 25               # random part differs
page = a.get("/dashboard/clinics/new").get_data(as_text=True)
assert "Clinics set up here" not in page and 'name="cid"' not in page and page.index('name="name"') < page.index('name="pms"')
try:
    clinic_registry.add("demo", "X", "opendental", {}, {"OPENDENTAL_CUSTOMER_KEY": "k"}, "t")
    raise AssertionError("an id in use was accepted")
except ValueError as e:
    assert "already a clinic" in str(e)
# the rest of this test uses fixed ids instead of random ones
clinic_registry.make_id = lambda name, pms: {"New Smile Dentistry": "newsmile", "Trial": "trial", "New Smile": "newsmile"}[name]
tok = csrf_of(a.get("/dashboard/clinics/new"))
form = {"csrf": tok, "cid": "IGNORED", "name": "New Smile Dentistry", "pms": "opendental"}
r = a.post("/dashboard/clinics/new", data=dict(form, OPENDENTAL_CUSTOMER_KEY=""))
assert r.status_code == 200 and "OPENDENTAL_CUSTOMER_KEY is needed" in r.get_data(as_text=True)
assert "type the clinic" in html.unescape(a.post("/dashboard/clinics/new", data=dict(form, name=" ", OPENDENTAL_CUSTOMER_KEY="K")).get_data(as_text=True))
r = a.post("/dashboard/clinics/new", data=dict(form, OPENDENTAL_CUSTOMER_KEY="K-SECRET-1"))
assert r.status_code == 302 and r.headers["Location"].endswith("/dashboard/clinics/newsmile/setup"), r.status_code
assert b"K-SECRET-1" not in open(os.environ["VAULT_SQLITE"], "rb").read()        # encrypted
assert clinic_registry.settings_of("newsmile")["OPENDENTAL_CUSTOMER_KEY"] == "K-SECRET-1"
assert len(clinic_registry.settings_of("newsmile")["WEBHOOK_SECRET"]) > 30
assert "newsmile" in os.environ["CLINICS"].split(",") and os.environ["NEWSMILE__CFG_GHL_AUTH"] == "app"
assert os.environ["NEWSMILE__CFG_INTEGRATION_START"] == "2026-12-01"           # the Render variable won
page = a.get("/dashboard/clinics/newsmile/setup").get_data(as_text=True)
assert "Set up New Smile Dentistry" in page and "K-SECRET-1" not in page and "Connect GHL" in page
assert "New Smile Dentistry" in a.get("/dashboard/overview").get_data(as_text=True)     # in the side menu
tok = csrf_of(a.get("/dashboard/clinics/newsmile/setup"))
r = a.post("/dashboard/clinics/newsmile/start", data={"csrf": tok})
assert "Not started" in r.get_data(as_text=True) and "newsmile" not in launcher.CLINICS

# step 2: Connect GHL. Another clinic's sub-account (here Demo's) is refused, nothing saved
assert "Sign in to GHL as an <b>agency</b> user" in a.get("/dashboard/clinics/newsmile/setup").get_data(as_text=True)
g.location = "LOC-DEMO"
r = a.post("/dashboard/opendental/newsmile/connect/ghl", data={"csrf": tok, "action": "connect"})
state = re.search(r"state=([^&]+)", r.headers["Location"]).group(1)
r = a.get(f"/dashboard/connect/crm/callback?code=c&state={state}")
assert r.status_code == 400 and "already belongs to the clinic 'demo'" in html.unescape(r.get_data(as_text=True))
assert vault.get("newsmile", "ghl_oauth") is None and "CFG_GHL_LOCATION_ID" not in clinic_registry.get("newsmile")["settings"]
g.location = "LOC-NEW"
# its own sub-account -> its location is saved, back to the setup page
r = a.post("/dashboard/opendental/newsmile/connect/ghl", data={"csrf": tok, "action": "connect"})
state = re.search(r"state=([^&]+)", r.headers["Location"]).group(1)
r = a.get(f"/dashboard/connect/crm/callback?code=c&state={state}")
assert r.status_code == 302 and r.headers["Location"].endswith("/dashboard/clinics/newsmile/setup")
assert clinic_registry.get("newsmile")["settings"]["CFG_GHL_LOCATION_ID"] == "LOC-NEW"
assert os.environ["NEWSMILE__CFG_GHL_LOCATION_ID"] == "LOC-NEW"

# step 3: pipeline and columns, read from GHL
page = a.get("/dashboard/clinics/newsmile/setup").get_data(as_text=True)
assert "General Dentistry" in page and "Appointment Booked" in page
assert re.search(r'<option value="ST-BOOKED"\s+selected', page)                   # guessed by name
tok = csrf_of(a.get("/dashboard/clinics/newsmile/setup"))
bad = {"csrf": tok, "pipeline": "PIPE-MAIN", "GHL_STAGE_ID_NEW_APPOINTMENT": "ST-INV"}
assert "must be a column of the pipeline" in a.post("/dashboard/clinics/newsmile/pipeline", data=bad).get_data(as_text=True)
ok = {"csrf": tok, "pipeline": "PIPE-MAIN", "GHL_STAGE_ID_NEW_APPOINTMENT": "ST-BOOKED",
      "GHL_STAGE_ID_TREATMENT_STARTED": "ST-TREAT", "GHL_STAGE_ID_EXISTING_PATIENT": "ST-EXIST",
      "GHL_STAGE_ID_NO_SHOW": "", "INTEGRATION_START": "2026-11-20"}
assert 'class="saved"' in a.post("/dashboard/clinics/newsmile/pipeline", data=ok).get_data(as_text=True)
# a clinic moved from Render may keep its Render spelling (GHL_PIPELINE_ID, no CFG_): the page shows what it really
# uses (not a guess), and step 3 is green -- a Save then can't switch it to a guessed pipeline / column
saved = dict(clinic_registry.get("newsmile")["settings"])


def _plain(reg):
    reg = dict(reg)
    st = {k: v for k, v in reg["newsmile"]["settings"].items() if not k.startswith("CFG_GHL_PIPELINE")
          and not k.startswith("CFG_GHL_STAGE")}
    st.update(GHL_PIPELINE_ID="PIPE-OTHER", GHL_STAGE_ID_NEW_APPOINTMENT="ST-INV")
    reg["newsmile"] = dict(reg["newsmile"], settings=st)
    return reg


vault.update(*clinic_registry.REG, _plain)
page = a.get("/dashboard/clinics/newsmile/setup").get_data(as_text=True)
step3 = page.split("3. Pipeline and columns")[0][-60:]
assert re.search(r'<option value="PIPE-OTHER"\s+selected', page), "the pipeline it really uses"
assert re.search(r'<option value="ST-INV"\s+selected', page) and not re.search(r'<option value="ST-BOOKED"\s+selected', page)
assert "dot green" in step3, step3


def _back(reg):
    reg = dict(reg)
    reg["newsmile"] = dict(reg["newsmile"], settings=saved)
    return reg


vault.update(*clinic_registry.REG, _back)
# rename ("demo dental" -> "Demo Dental"): only the display name changes
nm = clinic_registry.get("newsmile")["name"]
page = a.post("/dashboard/clinics/newsmile/rename", data={"csrf": tok, "name": "  New  Smile Dental "}).get_data(as_text=True)
assert "Renamed" in page and clinic_registry.get("newsmile")["name"] == "New Smile Dental"
assert "Not renamed" in a.post("/dashboard/clinics/newsmile/rename", data={"csrf": tok, "name": "  "}).get_data(as_text=True)
assert clinic_registry.get("newsmile")["name"] == "New Smile Dental"
clinic_registry.rename("newsmile", nm)
st = clinic_registry.get("newsmile")["settings"]
assert st["CFG_GHL_PIPELINE_ID"] == "PIPE-MAIN" and st["CFG_GHL_STAGE_ID_NEW_APPOINTMENT"] == "ST-BOOKED"
assert "CFG_GHL_STAGE_ID_NO_SHOW" not in st

# step 4: the connection check (read-only) -- Start stays blocked until it's green and the preview has run
from dashboard import golive  # noqa: E402
r = a.post("/dashboard/clinics/newsmile/start", data={"csrf": tok}).get_data(as_text=True)
assert "run the connection check first" in r and "newsmile" not in launcher.CLINICS
assert "disabled" in r.split("Approve and start")[0][-40:]                          # the button is greyed out
golive.CHECK = lambda cid: [{"what": "Open Dental: read appointments", "ok": True, "detail": "1 appointment"},
                            {"what": "GHL: pipeline", "ok": False, "detail": "these columns aren't in the pipeline any more: no show"}]
r = a.post("/dashboard/clinics/newsmile/check", data={"csrf": tok}).get_data(as_text=True)
assert "something needs fixing" in r and "no show" in r
assert "must be all green" in a.post("/dashboard/clinics/newsmile/preview", data={"csrf": tok}).get_data(as_text=True)
golive.CHECK = lambda cid: [{"what": "Open Dental: read appointments", "ok": True, "detail": "1 appointment"},
                            {"what": "GHL: pipeline", "ok": True, "detail": "General Dentistry, 4 columns"}]
assert "all green" in a.post("/dashboard/clinics/newsmile/check", data={"csrf": tok}).get_data(as_text=True)
assert "preview the first start first" in a.post("/dashboard/clinics/newsmile/start", data={"csrf": tok}).get_data(as_text=True)
# step 5: the first-start preview runs in the background (stand-in scripts here), its output shown
golive.SCRIPT_DIR = ROOT
with open(os.path.join(ROOT, "first_run_preview.py"), "w") as f:
    f.write("import sys, time\nprint('First-run preview for', sys.argv[1]); time.sleep(8)\nprint('  12  contacts created')\n")   # (Dec 7: long enough for a slower Setup page)
with open(os.path.join(ROOT, "import_appointments.py"), "w") as f:
    f.write("import sys\nprint('import', ' '.join(sys.argv[1:]))\nprint('Would act on 40 patient(s).' if '--apply' not in sys.argv else 'done')\n")
r = a.post("/dashboard/clinics/newsmile/preview", data={"csrf": tok}).get_data(as_text=True)
assert "Preview running" in r and 'http-equiv="refresh"' in r
assert "still running" in a.post("/dashboard/clinics/newsmile/preview", data={"csrf": tok}).get_data(as_text=True)
for _ in range(200):
    if golive.preview_done("newsmile"):
        break
    time.sleep(0.1)
page = a.get("/dashboard/clinics/newsmile/setup").get_data(as_text=True)
assert "12  contacts created" in page and 'http-equiv="refresh"' not in page and golive.can_start("newsmile") == ""
# past appointments: applying needs a finished dry run for the SAME dates
imp = {"csrf": tok, "from": "2026-01-01", "to": "2026-10-31"}
assert "Run the dry run" in a.post("/dashboard/clinics/newsmile/import", data=dict(imp, mode="all")).get_data(as_text=True)
assert "From date before" in a.post("/dashboard/clinics/newsmile/import", data=dict(imp, mode="dry", **{"from": "2026-12-01"})).get_data(as_text=True)
a.post("/dashboard/clinics/newsmile/import", data=dict(imp, mode="dry"))
for _ in range(60):
    if golive.dry_run_matches("newsmile", "2026-01-01", "2026-10-31"):
        break
    time.sleep(0.1)
assert "Would act on 40" in golive.output("newsmile")
assert "Run the dry run" in a.post("/dashboard/clinics/newsmile/import", data=dict(imp, mode="three", to="2026-11-30")).get_data(as_text=True)
a.post("/dashboard/clinics/newsmile/import", data=dict(imp, mode="three"))
for _ in range(60):
    if (golive.job("newsmile") or {}).get("state") == "done":
        break
    time.sleep(0.1)
assert "--apply --limit 3" in golive.output("newsmile")
acts = [e["action"] for e in store.read_audit()]
assert "checked clinic connection" in acts and "previewed first start" in acts and "import applied to 3 patients" in acts
print("ok  check, preview and past-appointments import: Start blocked until the check is green and the preview ran")

# step 6: approve and start (no deploy): Open Dental's events are pointed at the clinic automatically
OD_SUBS = []


def fake_odsubs(cid, action, base):
    want = [("Appointment", f"{base}/c/{cid}/opendental/appointments/"), ("AppointmentDeleted", f"{base}/c/{cid}/opendental/deleted/")]
    live = golive.live_clinics() or set()
    of = lambda u: u.split("/c/", 1)[1].split("/", 1)[0] if "/c/" in u else ""
    ODSUBS_CALLS.append(action)
    if action == "add":
        OD_SUBS[:] = [x for x in OD_SUBS if x not in want] + want
    if action == "clean":
        OD_SUBS[:] = [x for x in OD_SUBS if not (of(x[1]) and of(x[1]) not in live | {cid})]
    if action == "drop":
        OD_SUBS[:] = [x for x in OD_SUBS if x not in want]
    rows = [{"num": i, "table": t, "every": 10, "url": u, "kind": "this clinic" if (t, u) in want else "other"}
            for i, (t, u) in enumerate(OD_SUBS)]
    return {"rows": rows, "ok": all(w in OD_SUBS for w in want), "done": [], "failed": []}


ODSUBS_CALLS = []
golive.ODSUBS = fake_odsubs
B = "https://profound-connector.onrender.com"
OD_SUBS.append(("Appointment", f"{B}/c/od111111/opendental/appointments/"))      # a clinic removed long ago
OD_SUBS.append(("Appointment", f"{B}/c/demo/opendental/appointments/"))          # a clinic that still runs here
OD_SUBS.append(("Appointment", "https://someone-else.example/hook/"))            # another server
os.environ["RENDER_EXTERNAL_URL"] = B
r = a.post("/dashboard/clinics/newsmile/start", data={"csrf": tok})
assert "Open Dental now sends its appointment changes here" in r.get_data(as_text=True)
# its eConnector computer isn't known yet (a brand-new clinic): said, and fixed by itself at the nightly check
assert "every computer with Open Dental open sends a copy of each change" in r.get_data(as_text=True)
assert ("Appointment", f"{B}/c/newsmile/opendental/appointments/") in OD_SUBS
assert ODSUBS_CALLS == ["add", "clean"]                                          # automatic: nothing to click
assert not any("/c/od111111/" in u for _, u in OD_SUBS)                          # the removed clinic's address: gone
assert ("Appointment", f"{B}/c/demo/opendental/appointments/") in OD_SUBS        # a running clinic's: kept
assert ("Appointment", "https://someone-else.example/hook/") in OD_SUBS
page = a.get("/dashboard/clinics/newsmile/setup").get_data(as_text=True)
assert "Open Dental events" not in page and "Remove the old addresses" not in page   # no card for the admin
assert a.post("/dashboard/clinics/newsmile/od-events", data={"csrf": tok, "action": "clean"}).status_code == 404
r_start = r
assert "Started" in r_start.get_data(as_text=True), r_start.get_data(as_text=True)[-800:]
time.sleep(1)
assert "newsmile" in launcher.CLINICS and launcher.CLINICS["newsmile"].running()
env = launcher.CLINICS["newsmile"].env
assert env["CLINIC_ID"] == "newsmile" and env["OPENDENTAL_CUSTOMER_KEY"] == "K-SECRET-1" and env["CFG_GHL_AUTH"] == "app"
assert "GHL_PRIVATE_TOKEN" not in env                                              # never another clinic's token
assert "already running" in a.post("/dashboard/clinics/newsmile/start", data={"csrf": tok}).get_data(as_text=True)
secret = clinic_registry.settings_of("newsmile")["WEBHOOK_SECRET"]
assert secret not in a.get("/dashboard/clinics/newsmile/setup").get_data(as_text=True)
assert "Show the addresses" not in a.get("/dashboard/clinics/newsmile/setup").get_data(as_text=True)   # nothing to copy by hand
assert a.post("/dashboard/clinics/newsmile/addresses", data={"csrf": tok}).status_code == 404
old = secret
r = a.post("/dashboard/clinics/newsmile/new-secret", data={"csrf": tok}).get_data(as_text=True)
assert clinic_registry.settings_of("newsmile")["WEBHOOK_SECRET"] != old
assert "Applied" in r and launcher.CLINICS["newsmile"].running()      # running again when the page comes back
# a Secret File (clinic_<id>.json) wins over the dashboard, like a Render variable
os.environ["CLINIC_SETTINGS_DIR"] = ROOT
json.dump({"WEBHOOK_SECRET": "FROM-THE-FILE"}, open(os.path.join(ROOT, "clinic_newsmile.json"), "w"))
clinic_registry.merge_into(os.environ)
assert "NEWSMILE__WEBHOOK_SECRET" not in os.environ and clinic_registry.effective("newsmile", "WEBHOOK_SECRET") == "FROM-THE-FILE"
os.remove(os.path.join(ROOT, "clinic_newsmile.json"))
clinic_registry.merge_into(os.environ)
assert os.environ["NEWSMILE__WEBHOOK_SECRET"] == clinic_registry.settings_of("newsmile")["WEBHOOK_SECRET"]
acts = [e["action"] for e in store.read_audit()]
for want in ("added clinic", "connected GHL", "set clinic pipeline", "approved and started clinic", "new webhook secret"):
    assert want in acts, want

assert "Remove this clinic" not in a.get("/dashboard/clinics/newsmile/setup").get_data(as_text=True)   # running
# Dec 6: the "Make a new webhook secret" button is hidden (its route stays: the secret above was renewed through it)
_pg = a.get("/dashboard/clinics/newsmile/setup").get_data(as_text=True)
assert "Running." in _pg and "Make a new webhook secret" not in _pg and "/new-secret" not in _pg
# Dec 6: "Stop this clinic" moved from the Setup page to the clinic's tab row: there on every tab, while it runs
STOP_FORM = 'action="/dashboard/clinics/newsmile/stop"'
_pg = a.get("/dashboard/clinics/newsmile/setup").get_data(as_text=True)
assert "Stop this clinic" in _pg and _pg.count(STOP_FORM) == 1 and '<div class="card"><h3 style="margin:0 0 6px">Stop this clinic' not in _pg
page = a.get("/dashboard/opendental/newsmile/pipeline").get_data(as_text=True)          # its Setup tab
assert page.count(STOP_FORM) == 1 and 'name="confirm"' in page and "Stop this clinic" in page   # another tab: there too
_running = clinic_registry.running
clinic_registry.running = lambda cid: True                   # a Render clinic runs too, but can't be stopped from here
assert STOP_FORM.replace("newsmile", "demo") not in a.get("/dashboard/opendental/demo/pipeline").get_data(as_text=True)
clinic_registry.running = _running
assert 'data-tab="setup"' in page and 'href="/dashboard/clinics/newsmile/setup"' in page   # (a menu, Dec 8)
assert 'data-tab="setup"' not in a.get("/dashboard/opendental/demo/pipeline").get_data(as_text=True)   # Render clinic
# a second clinic, added and removed again (a test, or a mistake)
tok = csrf_of(a.get("/dashboard/clinics/new"))
a.post("/dashboard/clinics/new", data={"csrf": tok, "cid": "trial", "name": "Trial", "pms": "opendental",
                                       "OPENDENTAL_CUSTOMER_KEY": "K2"})
assert clinic_registry.get("trial") and "trial" in os.environ["CLINICS"].split(",")
assert "type its id" in a.post("/dashboard/clinics/trial/remove", data={"csrf": tok, "confirm": "x"}).get_data(as_text=True)
r = a.post("/dashboard/clinics/trial/remove", data={"csrf": tok, "confirm": "trial"})
assert "Clinic removed" in r.get_data(as_text=True)
assert clinic_registry.get("trial") is None and vault.get("trial", "settings_secret") is None
assert "trial" not in os.environ["CLINICS"].split(",") and "TRIAL__CFG_PMS" not in os.environ
assert "Not removed" in a.post("/dashboard/clinics/newsmile/remove", data={"csrf": tok, "confirm": "newsmile"}).get_data(as_text=True)
assert "removed clinic" in [e["action"] for e in store.read_audit()]
# a fresh start of the server (deploy): the registered clinic comes back by itself
fresh = {"CLINICS": "demo"}
assert clinic_registry.merge_into(fresh) == ["newsmile"] and fresh["CLINICS"] == "demo,newsmile"
assert fresh["NEWSMILE__CFG_GHL_PIPELINE_ID"] == "PIPE-MAIN"
launcher.stop_all()
# a save while it runs restarts ONLY that clinic, with the new settings
before = launcher.CLINICS["newsmile"].proc
r = a.post("/dashboard/clinics/newsmile/new-secret", data={"csrf": tok}).get_data(as_text=True)
assert "Applied: the clinic restarted" in r
time.sleep(0.5)
assert before.poll() is not None and launcher.CLINICS["newsmile"].running()
assert launcher.CLINICS["newsmile"].env["WEBHOOK_SECRET"] == clinic_registry.effective("newsmile", "WEBHOOK_SECRET")
assert "restarted clinic for new settings" in [e["action"] for e in store.read_audit()]
# a running dashboard clinic: stopped (type its id), removed, added again and started, all without a deploy
proc = launcher.CLINICS["newsmile"].proc
assert "type its id" in a.post("/dashboard/clinics/newsmile/stop", data={"csrf": tok, "confirm": "x"}).get_data(as_text=True)
assert "newsmile" in launcher.CLINICS
r = a.post("/dashboard/clinics/newsmile/stop", data={"csrf": tok, "confirm": "newsmile"}).get_data(as_text=True)
assert "Stopped" in r and "newsmile" not in launcher.CLINICS and proc.poll() is not None and "Remove this clinic" in r
assert STOP_FORM not in r and STOP_FORM not in a.get("/dashboard/opendental/newsmile/pipeline").get_data(as_text=True)  # stopped: no Stop
assert "Stopped from the dashboard. It stays stopped, also after a deploy, until you press Start." in a.get(
    "/dashboard/clinics/newsmile/setup").get_data(as_text=True)   # (Dec 17) a deploy leaves it stopped
assert "Clinic removed" in a.post("/dashboard/clinics/newsmile/remove", data={"csrf": tok, "confirm": "newsmile"}).get_data(as_text=True)
assert ODSUBS_CALLS[-1] == "drop" and not any("/c/newsmile/" in u for _, u in OD_SUBS)   # its own addresses: gone
assert ("Appointment", f"{B}/c/demo/opendental/appointments/") in OD_SUBS
assert golive.load("newsmile") == {}                                             # a re-added clinic is checked again
assert not clinic_registry.get("newsmile") and "newsmile" not in os.environ["CLINICS"].split(",")
r = a.post("/dashboard/clinics/new", data={"csrf": tok, "cid": "newsmile", "name": "New Smile", "pms": "opendental",
                                           "OPENDENTAL_CUSTOMER_KEY": "K-SECRET-2"})
assert r.status_code == 302 and clinic_registry.settings_of("newsmile")["OPENDENTAL_CUSTOMER_KEY"] == "K-SECRET-2"
assert "stopped clinic" in [e["action"] for e in store.read_audit()]
print("ok  a running dashboard clinic can be stopped, removed and added again without a deploy")
shutil.rmtree(ROOT, ignore_errors=True)
print("ok  the connection form: add -> Connect GHL -> pipeline -> start, secrets encrypted, Render settings win")
print("\nALL CONNECTION FORM TESTS PASSED")

"""Tests for the Import tab of the clinics set up on Render:  python test_import_tab.py"""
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
os.environ.update(DATA_ROOT=ROOT, DATA_DIR=ROOT, DASHBOARD_DIR=os.path.join(ROOT, "dashboard"), DASHBOARD_SECRET_KEY="x" * 40,
                  DASHBOARD_INSECURE_COOKIES="1", DASHBOARD_CLINIC_ACCESS="1", DASHBOARD_CLINICS="welland,mississauga",
                  DASHBOARD_NIGHTLY_SCAN="0")
from werkzeug.security import generate_password_hash  # noqa: E402

from dashboard import clinics, create_app, golive, store  # noqa: E402

SCRIPTS = tempfile.mkdtemp()
open(os.path.join(SCRIPTS, "import_appointments.py"), "w").write(
    'import sys\nprint("import_appointments", " ".join(sys.argv[1:]))\nprint("Would link 12 appointment(s).")\n')
golive.SCRIPT_DIR = SCRIPTS
clinics.PROBE = lambda cid: ({"system": "Oryx", "system_key": "oryx", "settings": {}} if cid == "mississauga"
                             else {"system": "Open Dental", "system_key": "opendental", "settings": {}})
for email, role, cl in [("boss@profound.ca", "profound_admin", None), ("staff@profound.ca", "profound_staff", None),
                        ("admin@welland.ca", "clinic_admin", "welland")]:
    store.add_user(email, role, cl)
f = os.path.join(ROOT, "dashboard", "users.json")
users = json.load(open(f))
for e in users:
    users[e].update(hash=generate_password_hash("pw-123456789"), must_change=False)
json.dump(users, open(f, "w"))
app = create_app()


def login(email):
    c = app.test_client()
    tok = re.search(r'name="csrf" value="([^"]+)"', c.get("/dashboard/login").get_data(as_text=True)).group(1)
    c.post("/dashboard/login", data={"email": email, "password": "pw-123456789", "csrf": tok})
    return c


def wait(cid):
    for _ in range(100):
        if (golive.job(cid) or {}).get("state") != "running":
            return
        time.sleep(0.1)


U = "/dashboard/opendental/welland/import"
b = login("boss@profound.ca")
tabs_ = b.get("/dashboard/opendental/welland/pipeline").get_data(as_text=True).split('class="tabs"')[1].split("</nav>")[0]
assert "Import past appointments</a>" not in tabs_ and b.get(U).status_code == 200   # Dec 2: hidden from the tabs, the page still opens
page = b.get(U).get_data(as_text=True)
assert "Import past appointments" in page and "① Dry run" in page and "③ Apply to everyone…" in page
assert "Yes, apply to everyone" not in page                                         # step 3 locked until 1 and 2
tok = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
form = {"csrf": tok, "from": "2025-11-18", "to": "2026-11-18"}
# applying before a dry run of the same dates is refused
assert "Run the dry run for these exact dates first" in b.post(U, data=dict(form, mode="all")).get_data(as_text=True)
assert "Pick a From date" in b.post(U, data=dict(form, mode="dry", **{"from": "2027-01-01"})).get_data(as_text=True)
r = b.post(U, data=dict(form, mode="dry"))
assert r.status_code == 302
wait("welland")
page = b.get(U).get_data(as_text=True)
assert "welland --from 2025-11-18 --to 2026-11-18" in page and "Would link 12" in page and "Dry run for 2025-11-18" in page
assert "Apply to 3 patients first" in b.post(U, data=dict(form, mode="all")).get_data(as_text=True)   # step 2 first
b.post(U, data=dict(form, mode="three"))
wait("welland")
page = b.get(U).get_data(as_text=True)
assert "--apply --limit 3" in page and "Yes, apply to everyone" in page            # step 3 unlocked, with a confirmation
b.post(U, data=dict(form, mode="all"))
wait("welland")
assert "import_appointments welland --from 2025-11-18 --to 2026-11-18 --apply" in b.get(U).get_data(as_text=True)
log = [e["action"] for e in store.read_audit()]
assert "import dry run" in log and "import applied to 3 patients" in log
# not for Oryx clinics, not for staff or clinic accounts
assert b.get("/dashboard/oryx/mississauga/import").status_code == 404
assert "Import past appointments</a>" not in b.get("/dashboard/oryx/mississauga/pipeline").get_data(as_text=True)
assert login("staff@profound.ca").get(U).status_code == 403
assert login("admin@welland.ca").get(U).status_code in (403, 404)
shutil.rmtree(ROOT, ignore_errors=True)
shutil.rmtree(SCRIPTS, ignore_errors=True)
print("ok  Import tab: Render clinics (Open Dental) get the dry run / 3 patients / everyone steps, Profound admin only")
print("\nALL IMPORT TAB TESTS PASSED")

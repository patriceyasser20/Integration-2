"""The "Move to the dashboard" page for a Render clinic. A temp vault and settings folder; nothing real touched.

    python test_clinic_move_page.py

Spec: docs/superpowers/specs/2026-12-02-move-render-clinics-design.md (Plan Task 2)
"""
import json
import os
import re
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = tempfile.mkdtemp()
SECRETS = os.path.join(ROOT, "secrets")
os.makedirs(SECRETS)
os.environ.update(VAULT_SQLITE=os.path.join(ROOT, "vault.db"), DATABASE_URL="", DATA_ROOT=ROOT, DATA_DIR=ROOT,
                  DASHBOARD_DIR=os.path.join(ROOT, "dashboard"), DASHBOARD_SECRET_KEY="x" * 40,
                  DASHBOARD_INSECURE_COOKIES="1", GHL_APP_CLIENT_ID="app1-x", GHL_APP_CLIENT_SECRET="s",
                  CLINIC_SETTINGS_DIR=SECRETS, CLINICS="welland",
                  WELLAND__GHL_PRIVATE_TOKEN="pt-welland-SECRET", WELLAND__OPENDENTAL_CUSTOMER_KEY="ck-SECRET")
os.environ.pop("DASHBOARD_CLINICS", None)
json.dump({"GHL_LOCATION_ID": "LOC-W", "CFG_GHL_PIPELINE_ID": "PIPE-W", "WEBHOOK_SECRET": "wh-SECRET",
           "CFG_SCHEDULER_CLINIC": {"name": "Welland Dental"}}, open(os.path.join(SECRETS, "clinic_welland.json"), "w"))
import vault  # noqa: E402

os.environ["VAULT_KEY"] = vault.make_key()
import launcher  # noqa: E402

launcher.CHILD_CMD = [sys.executable, "-c", "import time; time.sleep(60)"]
import clinic_registry  # noqa: E402

clinic_registry.install(launcher, os.environ)
from werkzeug.security import generate_password_hash  # noqa: E402

from dashboard import clinics, create_app, store  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


clinics.PROBE = lambda cid: {"system": "Open Dental", "system_key": "opendental", "settings": {}}
clinics.PROBE_TTL = 0
for email, role in (("boss@profoundmarketing.com", "profound_admin"), ("admin@clinic.com", "clinic_admin")):
    store.add_user(email, role, clinic="welland" if role == "clinic_admin" else None)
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
VALUES = ["pt-welland-SECRET", "ck-SECRET", "wh-SECRET", "LOC-W", "PIPE-W"]
URL = "/dashboard/clinics/welland/move"

menu = a.get("/dashboard/opendental/welland/pipeline").get_data(as_text=True)
check("a Render clinic's ⚙ menu offers 'Move to the dashboard' (Profound admin)", 'href="' + URL + '"' in menu)
page = a.get(URL)
html = page.get_data(as_text=True)
check("the page lists its settings, where each comes from and how it's kept",
      page.status_code == 200 and "GHL_PRIVATE_TOKEN" in html and "OPENDENTAL_CUSTOMER_KEY" in html
      and "Secret File" in html and "Render variable" in html and "encrypted" in html.lower())
check("never a value on the page", not any(v in html for v in VALUES))
ca = login("admin@clinic.com")
check("a clinic admin can't open it (403)", ca.get(URL).status_code == 403)
r = a.post(URL, data={"csrf": csrf_of(a.get(URL)), "action": "move", "confirm": "nope"})
check("moving without typing the clinic id: nothing changes", clinic_registry.get("welland") is None
      and "type" in r.get_data(as_text=True).lower())
name_before = clinics.info("welland")["name"]
r = a.post(URL, data={"csrf": csrf_of(a.get(URL)), "action": "move", "confirm": "WELLAND"})
html = a.get(URL).get_data(as_text=True)
check("the clinic keeps the name the dashboard showed before the move",
      clinic_registry.get("welland") is not None and clinic_registry.get("welland")["name"] == name_before)
check("typing it (any case): moved", clinic_registry.get("welland") is not None
      and (clinic_registry.get("welland").get("moved_from_render") or {}).get("by") == "boss@profoundmarketing.com")
check("then: what to delete on Render (its Secret File and variables), and nothing differs",
      "clinic_welland.json" in html and "WELLAND__GHL_PRIVATE_TOKEN" in html and "WELLAND__OPENDENTAL_CUSTOMER_KEY" in html
      and "Nothing differs" in html and not any(v in html for v in VALUES))
check("the audit log has it (names only, no values)",
      any(x["action"] == "moved clinic to the dashboard" and "welland" in x["detail"] for x in store.read_audit(50))
      and not any(v in json.dumps(store.read_audit(50)) for v in VALUES))
menu = a.get("/dashboard/opendental/welland/pipeline").get_data(as_text=True)
check("after the move: Setup in the menu; the 'Moved from Render' button hidden (Dec 6), the page still opens",
      "/dashboard/clinics/welland/setup" in menu and 'href="' + URL + '"' not in menu and "Moved from Render" not in menu
      and "Moved from Render" in a.get(URL).get_data(as_text=True) and 'value="undo"' in a.get(URL).get_data(as_text=True))
r = a.post(URL, data={"csrf": csrf_of(a.get(URL)), "action": "undo"})
check("undo (Render lines still there): back to a Render clinic", clinic_registry.get("welland") is None)
a.post(URL, data={"csrf": csrf_of(a.get(URL)), "action": "move", "confirm": "welland"})
os.remove(os.path.join(SECRETS, "clinic_welland.json"))
for k in ("WELLAND__GHL_PRIVATE_TOKEN", "WELLAND__OPENDENTAL_CUSTOMER_KEY"):
    os.environ.pop(k, None)
clinic_registry.merge_into(os.environ)
html = a.get(URL).get_data(as_text=True)
check("Render lines deleted: 'Ready', and no undo button", "Ready" in html and 'value="undo"' not in html)
menu = a.get("/dashboard/opendental/welland/pipeline").get_data(as_text=True)
check("and the menu no longer offers the move page", 'href="' + URL + '"' not in menu)

if failed:
    print(f"{failed} failed")
    sys.exit(1)
print("all passed")

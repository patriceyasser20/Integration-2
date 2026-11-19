"""Tests for moving a Render clinic's keys into the encrypted store:  python test_keys.py   (needs launcher.py)"""
import json
import os
import re
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
if not os.path.exists(os.path.join(HERE, "launcher.py")):
    sys.path.insert(1, os.path.join(os.path.dirname(HERE), "la_fix"))
ROOT = tempfile.mkdtemp()
os.environ.update(VAULT_SQLITE=os.path.join(ROOT, "vault.db"), DATABASE_URL="", DATA_ROOT=ROOT, DATA_DIR=ROOT,
                  DASHBOARD_DIR=os.path.join(ROOT, "dashboard"), DASHBOARD_SECRET_KEY="x" * 40, DASHBOARD_INSECURE_COOKIES="1",
                  CLINICS="welland,mississauga", CLINIC_SETTINGS_DIR=ROOT, DASHBOARD_NIGHTLY_SCAN="0",
                  MISSISSAUGA__ORYX_PASSWORD="ON-RENDER")
os.environ.pop("DASHBOARD_CLINICS", None)
import vault  # noqa: E402

os.environ["VAULT_KEY"] = vault.make_key()
import launcher  # noqa: E402
import clinic_registry as reg  # noqa: E402

json.dump({"OPENDENTAL_CUSTOMER_KEY": "OD-KEY-W", "WEBHOOK_SECRET": "W-SECRET", "GHL_LOCATION_ID": "LOC-W"},
          open(os.path.join(ROOT, "clinic_welland.json"), "w"))
json.dump({"CFG_PMS": "oryx", "CFG_ORYX_OFFICE": "https://x.myoryx.ca/", "CFG_ORYX_USERNAME": "api-user"},
          open(os.path.join(ROOT, "clinic_mississauga.json"), "w"))
reg.install(launcher, os.environ)

assert reg.key_sources("welland") == [("OPENDENTAL_CUSTOMER_KEY", "Secret File"), ("WEBHOOK_SECRET", "Secret File")]
assert reg.key_sources("mississauga") == [("ORYX_OFFICE", "Secret File"), ("ORYX_USERNAME", "Secret File"),
                                          ("ORYX_PASSWORD", "Render variable"), ("WEBHOOK_SECRET", "missing")]
assert reg.move_keys("welland", "test") == ["OPENDENTAL_CUSTOMER_KEY", "WEBHOOK_SECRET"]
assert reg.move_keys("mississauga", "test") == ["CFG_ORYX_OFFICE", "CFG_ORYX_USERNAME", "ORYX_PASSWORD"]
assert vault.get("welland", reg.KEYS) == {"OPENDENTAL_CUSTOMER_KEY": "OD-KEY-W", "WEBHOOK_SECRET": "W-SECRET"}
raw = open(os.path.join(ROOT, "vault.db"), "rb").read()
assert b"OD-KEY-W" not in raw and b"api-user" not in raw                      # encrypted at rest
assert reg.key_sources("welland")[0][1] == "Secret File"                      # the file still wins while it's there

# the lines are deleted from the Secret File and the Render variable: at the next start the store supplies them
json.dump({"GHL_LOCATION_ID": "LOC-W"}, open(os.path.join(ROOT, "clinic_welland.json"), "w"))
json.dump({"CFG_PMS": "oryx"}, open(os.path.join(ROOT, "clinic_mississauga.json"), "w"))
os.environ.pop("MISSISSAUGA__ORYX_PASSWORD")
reg.merge_into(os.environ)
_s, own = launcher.split_environment("welland", launcher.clinic_ids(os.environ), os.environ)
assert own["OPENDENTAL_CUSTOMER_KEY"] == "OD-KEY-W" and own["WEBHOOK_SECRET"] == "W-SECRET" and own["GHL_LOCATION_ID"] == "LOC-W"
_s, own = launcher.split_environment("mississauga", launcher.clinic_ids(os.environ), os.environ)
assert own["ORYX_PASSWORD"] == "ON-RENDER" and own["ORYX_OFFICE"] == "https://x.myoryx.ca/"
# the Oryx login is read by the program only as CFG_<NAME>: it must arrive under that spelling too
assert own["CFG_ORYX_OFFICE"] == "https://x.myoryx.ca/" and own["CFG_ORYX_USERNAME"] == "api-user"
assert own["CFG_ORYX_PASSWORD"] == "ON-RENDER"
assert set(vault.get("mississauga", reg.KEYS)) == {"CFG_ORYX_OFFICE", "CFG_ORYX_USERNAME", "ORYX_PASSWORD"}
assert launcher.missing_settings(own) == [] or "ORYX" not in " ".join(launcher.missing_settings(own))
assert reg.key_sources("welland") == [("OPENDENTAL_CUSTOMER_KEY", "encrypted store"), ("WEBHOOK_SECRET", "encrypted store")]
assert reg.key_sources("mississauga")[:2] == [("ORYX_OFFICE", "encrypted store"), ("ORYX_USERNAME", "encrypted store")]
# what was already stored WITHOUT CFG_ (the first version) still reaches the program under both spellings
vault.put("mississauga", reg.KEYS, {"ORYX_OFFICE": "https://y.myoryx.ca/", "ORYX_USERNAME": "u2", "ORYX_PASSWORD": "p2"})
reg.merge_into(os.environ)
_s, own = launcher.split_environment("mississauga", launcher.clinic_ids(os.environ), os.environ)
assert own["CFG_ORYX_OFFICE"] == "https://y.myoryx.ca/" and own["CFG_ORYX_USERNAME"] == "u2" and own["CFG_ORYX_PASSWORD"] == "p2"
env = launcher.child_environment("welland", launcher.clinic_ids(os.environ), os.environ, 0, ROOT)
assert env["OPENDENTAL_CUSTOMER_KEY"] == "OD-KEY-W" and "ORYX_PASSWORD" not in env      # never another clinic's
# a Render variable put back wins over the store
os.environ["WELLAND__WEBHOOK_SECRET"] = "RENDER-WINS"          # as if it was on Render when the server started
reg._FROM_REGISTRY.discard("WELLAND__WEBHOOK_SECRET")
reg.merge_into(os.environ)
assert os.environ["WELLAND__WEBHOOK_SECRET"] == "RENDER-WINS"
os.environ.pop("WELLAND__WEBHOOK_SECRET")                      # removed from Render (next start)
reg.merge_into(os.environ)
assert os.environ["WELLAND__WEBHOOK_SECRET"] == "W-SECRET"

# the dashboard: Profound admin sees sources (never values) and can copy
from werkzeug.security import generate_password_hash  # noqa: E402

from dashboard import clinics, create_app, store  # noqa: E402

clinics.PROBE = lambda cid: {"system": "Open Dental", "system_key": "opendental", "settings": {}}
store.add_user("boss@profoundmarketing.com", "profound_admin")
store.add_user("staff@profoundmarketing.com", "profound_staff")
f = os.path.join(ROOT, "dashboard", "users.json")
users = json.load(open(f))
for e in users:
    users[e].update(hash=generate_password_hash("pw-123456789"), must_change=False)
json.dump(users, open(f, "w"))
app = create_app()


def csrf_of(resp):
    m = re.search(r'name="csrf" value="([^"]+)"', resp.get_data(as_text=True))
    return m.group(1) if m else ""


def client(email):
    c = app.test_client()
    c.post("/dashboard/login", data={"email": email, "password": "pw-123456789", "csrf": csrf_of(c.get("/dashboard/login"))})
    return c


b = client("boss@profoundmarketing.com")
page = b.get("/dashboard/opendental/welland/config").get_data(as_text=True)
assert "Keys" in page and "encrypted store" in page and "OD-KEY-W" not in page and "W-SECRET" not in page
json.dump({"OPENDENTAL_CUSTOMER_KEY": "OD-KEY-NEW"}, open(os.path.join(ROOT, "clinic_welland.json"), "w"))
page = b.get("/dashboard/opendental/welland/config").get_data(as_text=True)
assert "Copy them into the encrypted store" in page
r = b.post("/dashboard/opendental/welland/keys/move", data={"csrf": csrf_of(b.get("/dashboard/opendental/welland/config"))})
assert r.status_code == 302 and vault.get("welland", reg.KEYS)["OPENDENTAL_CUSTOMER_KEY"] == "OD-KEY-NEW"
assert "Now delete those lines from clinic_welland.json" in b.get("/dashboard/opendental/welland/config").get_data(as_text=True)
assert client("staff@profoundmarketing.com").post("/dashboard/opendental/welland/keys/move").status_code in (400, 403)
assert "copied keys into the encrypted store" in [e["action"] for e in store.read_audit()]
shutil.rmtree(ROOT, ignore_errors=True)
print("ok  keys: copied into the encrypted store (never shown), used once removed from the Secret File, Render still wins")
print("\nALL KEYS TESTS PASSED")

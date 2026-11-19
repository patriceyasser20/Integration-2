"""Tests for "Patients with no phone and no email" (Problems screen) and dashboard/missing.py:  python test_missing.py"""
import io
import json
import os
import re
import shutil
import sys
import tempfile
import time
import types
from contextlib import redirect_stdout
from datetime import date, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = tempfile.mkdtemp()
os.environ.update(DATA_ROOT=ROOT, DATA_DIR=ROOT, DASHBOARD_DIR=os.path.join(ROOT, "dashboard"), DASHBOARD_SECRET_KEY="x" * 40,
                  DASHBOARD_INSECURE_COOKIES="1", DASHBOARD_CLINIC_ACCESS="1", DASHBOARD_CLINICS="welland,aroma",
                  DASHBOARD_NIGHTLY_SCAN="0")

# ── missing.py itself, with a stand-in practice system ──
today = date.today()
APPTS = [{"PatNum": 1, "AptStatus": "Scheduled", "AptDateTime": (today + timedelta(days=5)).isoformat() + " 09:00:00"},
         {"PatNum": 1, "AptStatus": "Complete", "AptDateTime": (today - timedelta(days=40)).isoformat() + " 09:00:00"},
         {"PatNum": 2, "AptStatus": "Complete", "AptDateTime": (today - timedelta(days=10)).isoformat() + " 10:00:00"},
         {"PatNum": 3, "AptStatus": "Scheduled", "AptDateTime": (today + timedelta(days=2)).isoformat() + " 11:00:00"},
         {"PatNum": 4, "AptStatus": "Planned", "AptDateTime": ""}]
PATS = {"1": {"FName": "Ann", "LName": "Nophone", "WirelessPhone": "", "Email": "not-an-email"},
        "2": {"FName": "Bob", "LName": "Hasphone", "HmPhone": "(905) 555-0100"},
        "3": {"FName": "Cy", "LName": "Hasemail", "Email": "cy@example.com"},
        "4": {"FName": "Dee", "LName": "Planonly"}}
fake = types.SimpleNamespace(get_patient=lambda p: PATS[str(p)])
sys.modules["envconfig"] = types.SimpleNamespace(apply=lambda: None)
sys.modules["config"] = types.SimpleNamespace()
sys.modules["pms"] = types.SimpleNamespace(make_client=lambda: fake)
sys.modules["calendar_sync"] = types.SimpleNamespace(_all_appointments=lambda od, s, e: APPTS)
from dashboard import missing  # noqa: E402

buf = io.StringIO()
with redirect_stdout(buf):
    missing.main()
res = json.loads(buf.getvalue().strip().splitlines()[-1])
assert res["looked_at"] == 3                                        # the treatment plan isn't a visit
assert [p["pat"] for p in res["patients"]] == ["1"]
assert res["patients"][0]["next_visit"] == (today + timedelta(days=5)).isoformat()
assert res["patients"][0]["last_visit"] == (today - timedelta(days=40)).isoformat()
for m in ("envconfig", "config", "pms", "calendar_sync"):
    sys.modules.pop(m)
print("ok  missing.py: only active patients with neither a usable phone nor a usable email")

# ── the Problems screen ──
from werkzeug.security import generate_password_hash  # noqa: E402

from dashboard import clinics, contacts_scan, create_app, store  # noqa: E402

clinics.PROBE = lambda cid: {"system": "Open Dental", "system_key": "opendental", "settings": {}}
for email, role, cl in [("boss@profoundmarketing.com", "profound_admin", None), ("desk@welland.ca", "clinic_viewer", "welland"),
                        ("desk@aroma.ca", "clinic_viewer", "aroma")]:
    store.add_user(email, role, cl)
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


calls = []


def fake_run(cid, frm=None, to=None):
    calls.append((cid, frm, to))
    time.sleep(0.5)
    return {"patients": [{"pat": "77", "first": "Ann", "last": "Nophone", "last_visit": "2026-10-01", "next_visit": ""}],
            "looked_at": 120, "from": frm, "to": to}


contacts_scan.RUN = fake_run
d = client("desk@welland.ca")                                       # the front desk can scan and sees names
P = "/dashboard/opendental/welland/problems"
page = d.get(P).get_data(as_text=True)
assert "Patients with no phone and no email" in page and "Scan now" in page
frm, to = contacts_scan.default_window()
assert f'name="from" value="{frm}"' in page and f'name="to" value="{to}"' in page      # the default time frame
d.post(P + "/scan", data={"csrf": csrf_of(d.get(P)), "from": "2026-12-01", "to": "2026-01-01"})
assert "From date before" in d.get(P).get_data(as_text=True) and calls == []
d.post(P + "/scan", data={"csrf": csrf_of(d.get(P)), "from": "2010-01-01", "to": "2026-01-01"})
assert "at most 10 years" in d.get(P).get_data(as_text=True) and calls == []
r = d.post(P + "/scan", data={"csrf": csrf_of(d.get(P)), "from": "2024-01-01", "to": "2026-12-31"})
assert r.status_code == 302
page = d.get(P).get_data(as_text=True)
assert "Scanning since" in page and 'http-equiv="refresh"' in page
for _ in range(50):
    if contacts_scan.load("welland").get("state") == "done":
        break
    time.sleep(0.1)
page = d.get(P).get_data(as_text=True)
assert "Ann Nophone" in page and "1 of 120 patient(s) with an appointment from 2024-01-01 to 2026-12-31" in page
assert calls == [("welland", "2024-01-01", "2026-12-31")]
assert d.post("/dashboard/opendental/aroma/problems/scan", data={"csrf": csrf_of(d.get(P))}).status_code in (403, 404)
assert "Ann Nophone" not in client("desk@aroma.ca").get("/dashboard/opendental/aroma/problems").get_data(as_text=True)
assert "scanned for patients without phone or email" in [e["action"] for e in store.read_audit()]
shutil.rmtree(ROOT, ignore_errors=True)
print("ok  Problems screen: scan in the background, list with names for the clinic's own accounts only")
print("\nALL MISSING-CONTACT TESTS PASSED")

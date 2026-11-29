"""Tests for the clinic's "Numbers" page and the clinic's own sign-in page (no network, no real clinic).

    python test_numbers.py
"""
import json
import os
import re
import tempfile
from datetime import date

ROOT = tempfile.mkdtemp()
os.environ.update(DATA_ROOT=ROOT, DASHBOARD_DIR=os.path.join(ROOT, "dashboard"),
                  DASHBOARD_SECRET_KEY="n" * 40, DASHBOARD_INSECURE_COOKIES="1",
                  DASHBOARD_CLINICS="mississauga,welland")
os.environ.pop("DASHBOARD_CLINIC_ACCESS", None)

from dashboard import clinics, create_app, store  # noqa: E402
from dashboard import app as dapp  # noqa: E402

PROBES = {
    "mississauga": {"system": "Oryx", "system_key": "oryx", "value_mode": "fees",
                    "settings": {"INTEGRATION_START": {"secret": False, "value": "2026-09-01"},
                                 "CLINIC_NAME": {"secret": False, "value": "Mississauga Smiles Dentistry"}}},
    "welland": {"system": "Open Dental", "system_key": "opendental", "value_mode": "fees", "settings": {}},
}
clinics.PROBE = lambda cid: json.loads(json.dumps(PROBES[cid]))
failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


def write(cid, name, data):
    os.makedirs(os.path.join(ROOT, cid), exist_ok=True)
    with open(os.path.join(ROOT, cid, name), "w") as f:
        json.dump(data, f)


write("mississauga", "contact_map.json", {
    "C1": {"status": "new", "pat_num": 1, "since": "2026-09-03"},
    "C2": {"status": "new", "pat_num": 2, "since": "2026-10-20"},
    "C3": {"status": "existing", "pat_num": 3}})
write("mississauga", "apt_map.json", {
    "10": {"contact_id": "C1", "datetime": "2026-09-10 09:00:00", "arrived": True, "fee": 200.0},
    "12": {"contact_id": "C2", "datetime": "2026-10-25 09:00:00", "arrived": True, "fee": 1000.0}})
write("mississauga", "production.json", {"updated": "2026-11-28T19:55:00", "since": "2026-09-01", "source": "x",
                                         "months": {"2026-09": {"count": 2126, "total": 366368.48},
                                                    "2026-10": {"count": 2140, "total": 345783.82},
                                                    "2026-11": {"count": 2125, "total": 311479.02}}})

print("--- 1. the numbers: production from production.json, marketing from the sync's files, ROI not yet")
n = clinics.numbers("mississauga", "fees", start="2026-09-01", today=date(2026, 11, 28))
rows = {r["month"]: r for r in n["months"]}
check("one row per month from the start", list(rows) == ["2026-09", "2026-10", "2026-11"])
check("production per month as saved", rows["2026-10"]["production"] == 345783.82 and rows["2026-10"]["procedures"] == 2140)
check("marketing per month from the results", rows["2026-09"]["marketing"] == 200.0 and rows["2026-10"]["marketing"] == 1000.0
      and rows["2026-10"]["wins"] == 1)
check("totals", n["production_total"] == round(366368.48 + 345783.82 + 311479.02, 2) and n["marketing_total"] == 1200.0
      and n["wins_total"] == 2)
check("this month is the latest month", n["this_month"]["month"] == "2026-11")
check("ROI and investment are not known yet (None everywhere)", n["roi"] is None and n["investment"] is None
      and all(r["roi"] is None and r["investment"] is None for r in n["months"]))
check("when production was last updated", n["production_updated"] == "2026-11-28T19:55:00")
w = clinics.numbers("welland", "fees", today=date(2026, 11, 28))
check("no production.json (Open Dental for now): production is None, not $0",
      w["production_total"] is None and all(r["production"] is None for r in w["months"]))
write("welland", "production.json", {"months": "broken"})
check("a broken production.json is treated as none", clinics.numbers("welland", "fees", today=date(2026, 11, 28))
      ["production_total"] is None)

check("the clinic's name comes from its CLINIC_NAME setting", clinics.info("mississauga")["name"] == "Mississauga Smiles Dentistry"
      and clinics.info("welland")["name"] == "Welland")

print("--- 2. who may open it")
check("every role may open Numbers (each clinic only its own)", dapp.SCREENS["numbers"] == set(store.ROLES))
check("Results stays Profound-only", dapp.SCREENS["results"] == store.PROFOUND)

app = create_app()


def csrf_of(resp):
    m = re.search(r'name="csrf" value="([^"]+)"', resp.get_data(as_text=True))
    return m.group(1) if m else ""


def sign_in(client, email, pw, path="/dashboard/login"):
    return client.post(path, data={"email": email, "password": pw, "csrf": csrf_of(client.get(path))})


def first_password(client, old, new, path="/dashboard/login"):
    tok = csrf_of(client.get("/dashboard/password"))
    return client.post("/dashboard/password", data={"old": old, "new": new, "again": new, "csrf": tok})


admin_pw = store.add_user("admin@profoundmarketing.com", "profound_admin")
office_pw = store.add_user("office@msd.ca", "clinic_viewer", clinic="mississauga")
a = app.test_client()
sign_in(a, "admin@profoundmarketing.com", admin_pw)
first_password(a, admin_pw, "admin-password-123")
page = a.get("/dashboard/oryx/mississauga/numbers")
text = page.get_data(as_text=True)
check("Profound opens a clinic's Numbers", page.status_code == 200)
check("shows total production and this month", "1.0M" in text and "311.5K" in text)
check("shows marketing value and new patients", "1,200" in text)
check("ROI shows as –", re.search(r'id="roi"[^>]*>\s*–\s*<', text) is not None)
check("no patient details or ids on the page", "pat_num" not in text and "C1" not in re.sub(r'value="[^"]*"', "", text))
check("Numbers is a tab", 'href="/dashboard/oryx/mississauga/numbers"' in text)
check("the wrong system for the clinic is 404", a.get("/dashboard/opendental/mississauga/numbers").status_code == 404)
wp = a.get("/dashboard/opendental/welland/numbers").get_data(as_text=True)
check("a clinic without production says so", "isn't available yet" in wp)
check("opening it is in the audit log", any(e["action"] == "opened numbers" for e in store.read_audit()))

print("--- 3. the clinic's own sign-in page")
fd = app.test_client()
lp = fd.get("/dashboard/login/mississauga")
check("shows the clinic's name", lp.status_code == 200 and "Mississauga Smiles Dentistry" in lp.get_data(as_text=True))
check("an unknown clinic is 404", fd.get("/dashboard/login/nope").status_code == 404)
wl = fd.get("/dashboard/login/welland").get_data(as_text=True)
check("every clinic has its page (no CLINIC_NAME: its id as the name)", "<h1>Welland</h1>" in wl)
os.environ["DASHBOARD_CLINIC_ACCESS"] = "1"
try:
    r = sign_in(fd, "office@msd.ca", office_pw, "/dashboard/login/mississauga")
    check("first sign-in still asks for a new password", r.status_code == 302 and "/password" in r.headers["Location"])
    first_password(fd, office_pw, "front-desk-password-9")
    mine = fd.get("/dashboard/oryx/mississauga/numbers")
    check("clinic access open: their own Numbers", mine.status_code == 200)
    check("never another clinic's", fd.get("/dashboard/opendental/welland/numbers").status_code == 404)
    check("still no Results for a clinic", fd.get("/dashboard/oryx/mississauga").status_code == 403)
    home = fd.get("/dashboard/")
    check("a clinic account's home is the Overview", home.status_code == 302
          and home.headers["Location"].endswith("/dashboard/overview"))
    ov = fd.get("/dashboard/overview").get_data(as_text=True)
    check("their Overview shows only their own clinic", "Mississauga Smiles Dentistry" in ov and "Welland" not in ov)
    fd.post("/dashboard/logout", data={"csrf": csrf_of(fd.get("/dashboard/oryx/mississauga/numbers"))})
    again = sign_in(fd, "office@msd.ca", "front-desk-password-9", "/dashboard/login/mississauga")
    hop = fd.get(again.headers["Location"]) if again.status_code == 302 else None
    check("signing in on the clinic's page goes to the Overview (through the home page, like every sign-in)",
          hop is not None and hop.status_code == 302 and hop.headers["Location"].endswith("/dashboard/overview"))
    wrong = sign_in(app.test_client(), "office@msd.ca", "nope", "/dashboard/login/mississauga")
    check("a wrong password stays on the clinic's page", wrong.status_code == 401
          and "Mississauga Smiles Dentistry" in wrong.get_data(as_text=True))
finally:
    os.environ.pop("DASHBOARD_CLINIC_ACCESS", None)
closed = app.test_client()
sign_in(closed, "office@msd.ca", "front-desk-password-9", "/dashboard/login/mississauga")
check("clinic access closed: kept out", closed.get("/dashboard/oryx/mississauga/numbers").status_code == 403)
pa = app.test_client()
sign_in(pa, "admin@profoundmarketing.com", "admin-password-123", "/dashboard/login/mississauga")
check("a Profound account signed in on a clinic's page can open that clinic's Numbers",
      pa.get("/dashboard/oryx/mississauga/numbers").status_code == 200)

if failed:
    print(f"{failed} failed")
    raise SystemExit(1)
print("all passed")

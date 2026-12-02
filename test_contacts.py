"""Tests for the Contacts tab and the families part of dashboard/missing.py:  python test_contacts.py"""
import io
import json
import os
import re
import shutil
import sys
import tempfile
import types
from contextlib import redirect_stdout
from datetime import date, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = tempfile.mkdtemp()
os.environ.update(DATA_ROOT=ROOT, DATA_DIR=ROOT, DASHBOARD_DIR=os.path.join(ROOT, "dashboard"), DASHBOARD_SECRET_KEY="x" * 40,
                  DASHBOARD_INSECURE_COOKIES="1", DASHBOARD_CLINIC_ACCESS="1", DASHBOARD_CLINICS="welland,aroma",
                  DASHBOARD_NIGHTLY_SCAN="0")

# ── missing.py: families, masked, GHL asked which contact holds each ──
today = date.today()
day = (today + timedelta(days=3)).isoformat() + " 09:00:00"
APPTS = [{"PatNum": n, "AptStatus": "Scheduled", "AptDateTime": day} for n in (1, 2, 3, 4, 5, 6, 7)]
PATS = {"1": {"FName": "Mary", "LName": "Parent", "WirelessPhone": "(416) 555-0123", "Email": "Mom@Gmail.com"},
        "2": {"FName": "John", "LName": "Parent", "HmPhone": "1-416-555-0123"},             # same phone (home)
        "3": {"FName": "Lily", "LName": "Parent", "Email": "mom@gmail.com "},               # same email
        "4": {"FName": "Solo", "LName": "Person", "WirelessPhone": "905 555 0199"},
        "5": {"FName": "Ann", "LName": "Nophone"},
        "6": {"FName": "Kid", "LName": "Parent", "WirelessPhone": "4165550123"},
        "7": {"FName": "Mary", "LName": "Parent_dup2", "WirelessPhone": "4165550123"}}            # a marked duplicate
GHL = [{"id": "CMARY", "firstName": "Mary", "lastName": "Parent", "phone": "+14165550123"},   # holds the phone
       {"id": "CLEAD", "firstName": "Someone", "lastName": "Else", "email": "mom@gmail.com"},  # holds the email
       {"id": "CJOHN2", "firstName": "John", "lastName": "Parent"},                           # family: no phone
       {"id": "CSOLO", "firstName": "Solo", "lastName": "P", "phone": "9055550199"},           # same first name
       {"id": "CK1", "firstName": "Kid", "lastName": "Parent"}, {"id": "CK2", "firstName": "Kid", "lastName": "Parent"},
       {"id": "CDUP", "firstName": "Omar", "lastName": "Sample_dup2", "dateAdded": "2026-11-10T21:38:00Z"},
       {"id": "CDUPONT", "firstName": "Marie", "lastName": "Dupont"}]                          # a real name


class FakeGHL:
    @staticmethod
    def same_person(c, first, last):
        return str(c.get("firstName") or "").lower() == first.lower()


fake = types.SimpleNamespace(get_patient=lambda p: PATS[str(p)])
sys.modules["envconfig"] = types.SimpleNamespace(apply=lambda: None)
sys.modules["config"] = types.SimpleNamespace()
sys.modules["pms"] = types.SimpleNamespace(make_client=lambda: fake)
sys.modules["calendar_sync"] = types.SimpleNamespace(_all_appointments=lambda od, s, e: APPTS)
sys.modules["ghl_client"] = types.SimpleNamespace(GHLClient=FakeGHL)
from dashboard import missing  # noqa: E402

missing.ghl_contacts = lambda: GHL
buf = io.StringIO()
with redirect_stdout(buf):
    missing.main()
out = buf.getvalue()
res = json.loads(out.strip().splitlines()[-1])
assert res["active"] == ["1", "2", "3", "4", "5", "6"] and [p["pat"] for p in res["patients"]] == ["5"]
assert res["dup_records"] == 1 and res["ghl_total"] == len(GHL)                                       # #7 "_dup2": not counted, not in a family
assert res["dups"] == [{"id": "CDUP", "first": "Omar", "last": "Sample_dup2", "created": "2026-11-10"}]
# Mary by her phone, John by his name (family contact without the phone), Solo by phone; Kid: two contacts -> not sure
assert res["ghl"] == {"1": "CMARY", "2": "CJOHN2", "4": "CSOLO"}, res["ghl"]
fams = res["families"]
assert [(f["kind"], f["mask"], [m["pat"] for m in f["members"]], f["holder"]) for f in fams] == [
    ("phone", "phone ending 0123", ["1", "2", "6"], "CMARY"), ("email", "m•••@gmail.com", ["1", "3"], "CLEAD")], fams
assert "555-0123" not in out and "4165550123" not in out and "mom@gmail.com" not in out.lower()   # never in full
missing.ghl_contacts = lambda: None                                  # GHL can't be read: still listed, holders unknown
with redirect_stdout(io.StringIO()) as b2:
    missing.main()
r2 = json.loads(b2.getvalue().strip().splitlines()[-1])
assert r2["ghl"] == {} and all(f["holder"] is None for f in r2["families"])
for m in ("envconfig", "config", "pms", "calendar_sync", "ghl_client"):
    sys.modules.pop(m)
print("ok  missing.py: active patients found in GHL (phone, email, name), families with the contact holding each")

# ── Open Dental: patients read in pages instead of one call each ──
import requests as _rq  # noqa: E402

OD = types.ModuleType("pms.opendental.client")


class ODClient:
    base_url, headers = "https://od.example/api/v1", {}
    calls = []

    def get_patient(self, p):
        ODClient.calls.append(p)
        return {"PatNum": int(p), "FName": "One", "LName": "ByOne"}


ODClient.__module__ = "pms.opendental.client"
pages = {0: [{"PatNum": n, "FName": f"P{n}"} for n in range(1, 101)], 100: [{"PatNum": n} for n in range(101, 151)], 150: []}
seen = []


def fake_get(url, headers=None, params=None, timeout=None):
    seen.append(params["Offset"])
    assert url.endswith("/patients/Simple")
    return types.SimpleNamespace(status_code=200, raise_for_status=lambda: None, json=lambda: pages[params["Offset"]])


real_get, _rq.get = _rq.get, fake_get
with redirect_stdout(io.StringIO()):
    got = missing.bulk_patients(ODClient(), {"5", "120", "999"})
assert set(got) == {"5", "120"} and got["5"]["FName"] == "P5" and seen == [0, 100, 150]     # 999 isn't there
seen.clear()
with redirect_stdout(io.StringIO()):
    assert set(missing.bulk_patients(ODClient(), {"5"})) == {"5"} and seen == [0]           # stops once all found
assert missing.bulk_patients(types.SimpleNamespace(base_url="x"), {"5"}) == {}               # Oryx: one by one
_rq.get = real_get
print("ok  missing.py: Open Dental patients read in pages")

# ── the Contacts screen ──
from werkzeug.security import generate_password_hash  # noqa: E402

from dashboard import clinics, contacts_scan, create_app, store  # noqa: E402

os.makedirs(os.path.join(ROOT, "welland"))
json.dump({"CMARY": {"status": "existing", "pat_num": 1}, "CJOHN": {"status": "existing", "pat_num": 2},
           "CLEAD": {"status": "lead", "pat_num": None}, "CNEW": {"status": "new", "pat_num": 4}, "bad": "x"},
          open(os.path.join(ROOT, "welland", "contact_map.json"), "w"))
res.update(state="done", at="2026-11-19 08:31", **{"from": "2025-11-19", "to": "2027-02-17"})
res["families"] = fams
res.pop("ghl")                                                      # first: a scan from before the GHL read
contacts_scan._write("welland", res)
k = clinics.contacts("welland", contacts_scan.load("welland"), names=True)
assert (k["total"], k["leads"], k["new"], k["existing"]) == (4, 1, 1, 2)
assert (k["active"], k["in_ghl"], k["not_in_ghl"], k["no_details"]) == (6, 3, 3, 1)
assert len(k["families"]) == 1                                   # phone + email family: ONE card
fam = k["families"][0]
assert fam["label"] == "phone ending 0123 · m•••@gmail.com" and [m["pat"] for m in fam["members"]] == ["1", "2", "3", "6"]
assert [m["state"] for m in fam["members"]] == ["holds the phone",
                                                "in GHL, on a contact of their own", "not in GHL yet", "not in GHL yet"]
assert fam["members"][0]["name"] == "Mary P." and fam["in_ghl"] == 2
assert fam["notes"] == ["The GHL contact with m•••@gmail.com isn't linked to any of these patients "
                        "(a lead, or someone the sync hasn't matched yet)."]
assert clinics.contacts("welland", contacts_scan.load("welland"))["families"][0]["members"][0]["name"] == ""
# the one-time contacts import (Oryx) counts as in GHL, and its contacts can hold a phone / email
json.dump({"3": "CLEAD", "6": "created"}, open(os.path.join(ROOT, "welland", "oryx_contacts_done.json"), "w"))
k = clinics.contacts("welland", contacts_scan.load("welland"), names=True)
assert (k["in_ghl"], k["not_in_ghl"], k["imported"]) == (5, 1, 2)
fam = k["families"][0]
assert [m["state"] for m in fam["members"]] == ["holds the phone",
                                                "holds the email",
                                                "in GHL, on a contact of their own", "in GHL, on a contact of their own"]
assert fam["notes"] == [] and k["family_all_in"] == 1
os.remove(os.path.join(ROOT, "welland", "oryx_contacts_done.json"))
# a shared email that no GHL contact has: said so
k = clinics.contacts("welland", dict(res, families=[{"kind": "email", "mask": "o•••@live.ca", "holder": "",
    "members": [{"pat": "1", "first": "Mary", "last": "Parent"}, {"pat": "2", "first": "John", "last": "Parent"}]}]))
assert k["families"][0]["notes"] == ["No GHL contact has o•••@live.ca yet: it's in the practice system but on none "
                                     "of these patients' GHL contacts."]
# duplicates listed with a link to GHL; names only for the allowed roles
k = clinics.contacts("welland", dict(res, location="LOC1"), names=True)
assert k["dups"] == [{"name": "Omar Sample_dup2", "created": "2026-11-10",
                      "url": "https://app.gohighlevel.com/v2/location/LOC1/contacts/detail/CDUP"}] and k["dup_records"] == 1
assert clinics.contacts("welland", dict(res, location="LOC1"))["dups"][0]["name"] == ""
# the scan's own look in GHL counts too
contacts_scan._write("welland", dict(res, ghl={"3": "CLILY", "6": "CKID"}))
k = clinics.contacts("welland", contacts_scan.load("welland"), names=True)
assert (k["in_ghl"], k["not_in_ghl"]) == (5, 1) and k["family_all_in"] == 1
contacts_scan._write("welland", res)
assert clinics.contacts("aroma", {}) == {"total": 0, "leads": 0, "new": 0, "existing": 0, "scanned": False, "imported": 0,
                                        "ghl_total": None, "open_leads": None, "patients_in_ghl": 0}

clinics.PROBE = lambda cid: {"system": "Open Dental", "system_key": "opendental", "settings": {}}
clinics._cache.clear()                                   # the numbers above were read before the clinics were set up
for email, role, cl in [("staff@profound.ca", "profound_staff", None), ("desk@welland.ca", "clinic_viewer", "welland")]:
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


url = "/dashboard/opendental/welland/contacts"
c = login("desk@welland.ca")
page = c.get(url).get_data(as_text=True)
assert "Families sharing a phone or email" in page and "phone ending 0123" in page and "Mary P." in page
assert "555" not in page and "mom@gmail" not in page.lower()
assert "Duplicate records in GHL" in page and "Omar Sample_dup2" in page
assert "Total contacts in GHL" in page and f">{len(GHL)}<" in page and "New patients from marketing" in page and "Direct patients" in page
assert "opened contacts (names shown)" in [e["action"] for e in store.read_audit()]
tabs_ = c.get("/dashboard/opendental/welland/pipeline").get_data(as_text=True).split('class="tabs"')[1].split("</nav>")[0]
assert "Contacts</a>" not in tabs_ and c.get(url).status_code == 200   # Dec 2: hidden from the tabs, the page still opens
assert c.get("/dashboard/opendental/aroma/contacts").status_code in (403, 404)               # not their clinic
started = []
contacts_scan.start = lambda cid, who, frm=None, to=None: started.append((cid, frm, to)) or ""
tok = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
r = c.post("/dashboard/opendental/welland/problems/scan", data={"csrf": tok, "from": "2026-01-01", "to": "2026-12-31",
                                                                 "back": "contacts"})
assert r.status_code == 302 and r.headers["Location"].endswith("/contacts") and started == [("welland", "2026-01-01", "2026-12-31")]
assert "1 with someone not in GHL yet" in page and "Show the" not in page
contacts_scan._write("welland", dict(res, ghl={"3": "CLILY", "6": "CKID"}))              # now everyone is in GHL
page = c.get(url).get_data(as_text=True)
assert "Everyone in every family is in GHL." in page and "Show the 1 family that is all in GHL" in page
assert "<details" in page and "holds the phone" in page
contacts_scan._write("welland", res)
s = login("staff@profound.ca")
page = s.get(url).get_data(as_text=True)
assert "phone ending 0123" in page and "Mary" not in page and "Patient names are hidden" in page
# progress on the page: count lines only
contacts_scan._write("welland", dict(res, state="running", started="2026-11-19 04:08"))
contacts_scan._RUNNING["welland"] = True
contacts_scan._progress("welland", "  ... 300 patient records read, 120/400 active found\n")
contacts_scan._progress("welland", "  DEBUG - Open Dental response body: {\"FName\": \"Mary\"}\n")
page = c.get(url).get_data(as_text=True)
assert "300 patient records read, 120/400 active found" in page and "DEBUG" not in page
contacts_scan._RUNNING.pop("welland")
shutil.rmtree(ROOT, ignore_errors=True)
print("ok  Contacts screen: counts, active patients in GHL or not, families (names only for the allowed roles)")
print("\nALL CONTACTS TESTS PASSED")

"""Tests: the overview's "Open leads in GHL" = open cards in the columns before Appointment Booked.
   python test_open_leads.py"""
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
                  DASHBOARD_INSECURE_COOKIES="1", DASHBOARD_CLINICS="welland,aroma", DASHBOARD_NIGHTLY_SCAN="0")
from werkzeug.security import generate_password_hash  # noqa: E402

from dashboard import clinics, create_app, store  # noqa: E402

SET = {"welland": {"GHL_STAGE_ID_NEW_APPOINTMENT": {"value": "BOOK"}}, "aroma": {}}
clinics.PROBE = lambda cid: {"system": "Open Dental", "system_key": "opendental", "settings": SET[cid]}
stages = [{"id": "CALLS", "name": "All Marketing Calls"}, {"id": "META", "name": "Urgent - Meta Leads"},
          {"id": "BOOK", "name": "Appointment Booked"}, {"id": "TREAT", "name": "Treatment Started"}]
snap = {"CALLS": {"cards": 208, "open": 150, "lost": 58}, "META": {"cards": 5, "open": 5},
        "BOOK": {"cards": 30, "open": 30}, "TREAT": {"cards": 22, "open": 22}}
for cid in ("welland", "aroma"):
    os.makedirs(os.path.join(ROOT, cid))
    json.dump({"stages": stages, "days": {"2026-11-18": {"CALLS": {"open": 1}}, "2026-11-19": snap}},
              open(os.path.join(ROOT, cid, "pipeline_daily.json"), "w"))
    json.dump({"C1": {"status": "new"}}, open(os.path.join(ROOT, cid, "contact_map.json"), "w"))
assert clinics.open_leads("welland") == 155                 # 150 open calls + 5 meta; lost / booked / treatment not
SET["aroma"] = {}
assert clinics.open_leads("aroma") == 155                   # no setting: the column named "Appointment Booked"
os.remove(os.path.join(ROOT, "aroma", "pipeline_daily.json"))
assert clinics.open_leads("aroma") is None                  # no count yet
assert clinics.overview("welland")["leads"] == 155 and clinics.overview("aroma")["leads"] is None

store.add_user("boss@profound.ca", "profound_admin", "")
f = os.path.join(ROOT, "dashboard", "users.json")
u = json.load(open(f))
u["boss@profound.ca"].update(hash=generate_password_hash("pw-123456789"), must_change=False)
json.dump(u, open(f, "w"))
c = create_app().test_client()
tok = re.search(r'name="csrf" value="([^"]+)"', c.get("/dashboard/login").get_data(as_text=True)).group(1)
c.post("/dashboard/login", data={"email": "boss@profound.ca", "password": "pw-123456789", "csrf": tok})
page = c.get("/dashboard/overview").get_data(as_text=True)
assert "Open leads in GHL" in page and ">155<" in page and ">–<" in page
shutil.rmtree(ROOT, ignore_errors=True)
print("ok  overview: open leads = open cards in the columns before Appointment Booked; '–' until a count exists")
print("\nALL OPEN-LEADS TESTS PASSED")

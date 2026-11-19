"""Tests: a lead under another name is the patient (phone / email decide), closed lead cards are found, _dup records
are skipped.   python test_lead_match.py"""
import json
import os
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
DATA = tempfile.mkdtemp()
sys.modules["config"] = config = types.SimpleNamespace(
    GHL_LOCATION_ID="LOC", GHL_BASE_URL="https://x", GHL_API_VERSION="v", GHL_PRIVATE_TOKEN="t", GHL_PIPELINE_ID="P",
    GHL_STAGE_ID_NEW_APPOINTMENT="S_BOOKED", GHL_STAGE_ID_EXISTING_PATIENT="S_EXIST", DATA_DIR=DATA)
sys.modules["ghl_auth"] = types.SimpleNamespace(has_credentials=lambda: True, attach=lambda h: None)
import ghl_client  # noqa: E402
from ghl_client import GHLClient  # noqa: E402

# ── ghl_client: who holds the phone ──
HOLDERS = {}


class G(GHLClient):
    def __init__(self):
        self.base_url, self.headers = "https://x", {}

    def find_contact_by_phone_or_email(self, phone=None, email=None):
        c = HOLDERS.get(phone or email)
        return {"contact": c} if c else None


g = G()
HOLDERS.update({"+14165550001": {"id": "LEAD", "firstName": "Mike", "lastName": "", "tags": ["facebook lead"]}})
assert g.lead_holding("+14165550001", None, "Michael", "Smith")["id"] == "LEAD"          # nickname on the form
assert g.same_person(HOLDERS["+14165550001"], "Michael", "Smith") is False                 # (today's rule said no)
assert g.lead_holding("+14165550001", None, "Michael", "Smith", taken=lambda c: c == "LEAD") is None   # family's
HOLDERS["+14165550002"] = {"id": "MOM", "firstName": "Mary", "lastName": "Smith", "tags": ["oryx import"]}
assert g.lead_holding("+14165550002", None, "Kid", "Smith") is None                         # a patient's contact
HOLDERS["+14165550003"] = {"id": "SAME", "firstName": "Michael", "lastName": "Smith", "tags": []}
assert g.lead_holding("+14165550003", None, "Michael", "Smith") is None                      # usual matching does it
HOLDERS["m@x.ca"] = {"id": "EMAIL_LEAD", "firstName": "Mikey", "tags": []}
assert g.lead_holding("+14165550002", "m@x.ca", "Michael", "Smith")["id"] == "EMAIL_LEAD"    # phone is family's: email
assert g.lead_holding(None, None, "A", "B") is None
# the name has to be CLOSE: a nickname or a short form, not a whole different name
L = lambda first, last="": {"firstName": first, "lastName": last}
for lead, patient, ok in [
        (L("Mike"), ("Michael", "Smith"), True), (L("Joo"), ("John", "Smith"), True),
        (L("Bob", "Smith"), ("Robert", "Smith"), True), (L("Michael"), ("Mike", "Smith"), True),
        (L("Alex"), ("Alexandra", "Lee"), True), (L("Liz"), ("Elizabeth", "Brown"), True),
        (L("Mary", "Smith"), ("Mark", "Smith"), False),          # a couple sharing a phone: same length, different
        (L("Kevin"), ("Michael", "Smith"), False),               # a whole different name
        (L("Mike", "Jones"), ("Michael", "Smith"), False),       # another last name
        (L("M"), ("Michael", "Smith"), False), (L(""), ("Michael", "Smith"), False)]:
    assert GHLClient.close_names(lead, *patient) is ok, (lead, patient)
HOLDERS["+14165550004"] = {"id": "KEVIN", "firstName": "Kevin", "lastName": "", "tags": []}
assert g.lead_holding("+14165550004", None, "Michael", "Smith") is None                     # not close: not taken
HOLDERS["+14165550005"] = {"id": "JOO", "firstName": "Joo", "lastName": "", "tags": []}
assert g.lead_holding("+14165550005", None, "John", "Kim")["id"] == "JOO"
HOLDERS["+14165550006"] = {"id": "MARY", "firstName": "Mary", "lastName": "Smith", "tags": []}
assert g.lead_holding("+14165550006", None, "Mark", "Smith") is None

for name, dup in [("Omar Al-Rawi_dup2", True), ("Dup", True), ("Jane Duplicate", True), ("Marie Dupont", False),
                  ("Al Duprey", False)]:
    assert GHLClient.is_dup_record(*(name.split(" ", 1) + [""])[:2]) is dup, name
print("ok  ghl_client: a lead holding the phone under a nickname is the patient; a family member's contact never")

# ── handlers: the closed (lost) lead card is found; another patient's contact is never taken ──
sys.modules["problems"] = types.SimpleNamespace(record=lambda *a, **k: None, resolve=lambda *a, **k: None)
sys.modules["reverse_sync"] = types.SimpleNamespace(mark_apt_as_synced=lambda *a: None, synced_apt_nums=lambda: set())
import handlers  # noqa: E402

asked = []


class GH:
    def search_opportunities_by_contact(self, contact_id, pipeline_id=None, status=None):
        asked.append(status)
        return [{"id": "OLD_WON", "status": "won", "updatedAt": "2025-01-01"},
                {"id": "LOST", "status": "lost", "updatedAt": "2026-10-01"}]

    def get_opportunity(self, oid):
        return {"id": oid}


assert handlers._opportunity_for_contact(GH(), {}, "C1")["id"] == "LOST" and asked == ["all"]


class GH2(GH):
    def search_opportunities_by_contact(self, contact_id, pipeline_id=None, status=None):
        return [{"id": "LOST", "status": "lost", "updatedAt": "2026-10-01"}, {"id": "OPEN", "status": "open"}]


assert handlers._opportunity_for_contact(GH2(), {}, "C1")["id"] == "OPEN"                     # an open card first

cmap = os.path.join(DATA, handlers.CONTACTS_FILE)
handlers._load = handlers._load if hasattr(handlers, "_load") else None
orig_load_contacts = handlers.load_contacts
handlers.load_contacts = lambda: {"MOMS": {"pat_num": 7}, "MINE": {"pat_num": 9}}
orig_load = handlers._load
handlers._load = lambda name: {"7": "IMPORTED_MOM", "9": "IMPORTED_ME"} if name == handlers.IMPORTED_CONTACTS_FILE else orig_load(name)
assert handlers._belongs_to_other("MOMS", 9) is True and handlers._belongs_to_other("MINE", 9) is False
assert handlers._belongs_to_other("IMPORTED_MOM", 9) is True and handlers._belongs_to_other("IMPORTED_ME", 9) is False
assert handlers._belongs_to_other("A_LEAD", 9) is False
handlers.load_contacts, handlers._load = orig_load_contacts, orig_load
print("ok  handlers: a lost lead card is found (status all), an open one first; another patient's contact never taken")
print("\nALL LEAD-MATCH TESTS PASSED")

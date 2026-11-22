"""Tests: an Oryx patient never gets a second GHL contact from the two parts of the sync (Gule Ishtiaq, Nov 19).
    python test_oryx_patient_link.py
A patient whose phone and email belong to another contact (a family member) has a contact WITHOUT them. The patient
sync (sync_new_patients) and the appointment code (_pipeline_event) in pms/oryx/sync.py now find each other's contact instead of making
a new one; a lead holding the phone stays the marketing win. No GHL, no Oryx: stand-ins only."""
import json
import os
import sys
import tempfile
import types
from datetime import timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
DATA = tempfile.mkdtemp()
os.chdir(DATA)                                   # the sync keeps its files in the current folder
sys.modules["config"] = types.SimpleNamespace(
    GHL_LOCATION_ID="LOC", GHL_BASE_URL="https://x", GHL_API_VERSION="v", GHL_PRIVATE_TOKEN="t", GHL_PIPELINE_ID="P",
    GHL_STAGE_ID_NEW_APPOINTMENT="S_BOOKED", GHL_STAGE_ID_EXISTING_PATIENT="S_EXIST", DATA_DIR=DATA,
    STATE_FILE=os.path.join(DATA, "sync_state.json"))
sys.modules["ghl_auth"] = types.SimpleNamespace(has_credentials=lambda: True, attach=lambda h: None)
sys.modules["problems"] = types.SimpleNamespace(record=lambda *a, **k: None, resolve=lambda *a, **k: None)
sys.modules["reverse_sync"] = types.SimpleNamespace(mark_apt_as_synced=lambda *a: None, synced_apt_nums=lambda: set())
sys.modules["calendar_sync"] = types.SimpleNamespace(_tz=lambda: timezone.utc, calendar_for_op=lambda op: {},
                                                    provider_calendars=lambda: [], ANY_CHAIR="*", PROVIDER_PREFIX="provider:")
import requests  # noqa: E402

import importlib.util  # noqa: E402

import handlers  # noqa: E402
from ghl_client import GHLClient  # noqa: E402

# pms/oryx/sync.py itself, loaded from its file (the pms package needs the clinic's real settings to start)
_spec = importlib.util.spec_from_file_location("oryx_sync_under_test", os.path.join(HERE, "pms", "oryx", "sync.py"))
oryx_sync = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(oryx_sync)

CONTACTS, HOLDERS, MADE = {}, {}, []


class Resp:
    def __init__(self, code, text=""):
        self.status_code, self.text = code, text


class G(GHLClient):
    """GHL stand-in: the real matching rules (lead_holding, names), stand-in contacts."""
    def __init__(self):
        self.base_url, self.headers = "https://x", {}

    def find_contact_by_phone_or_email(self, phone=None, email=None):
        c = HOLDERS.get(phone or email)
        return {"contact": c} if c else None

    def get_contact(self, cid):
        if cid not in CONTACTS:
            raise requests.HTTPError("404", response=Resp(404, "not found"))
        return CONTACTS[cid]

    def upsert_contact(self, first_name, last_name, phone, email, tags=None, extra=None):
        cid = f"NEW{len(MADE) + 1}"
        MADE.append((first_name, last_name, phone, email))
        CONTACTS[cid] = {"id": cid, "firstName": first_name, "lastName": last_name, "tags": tags or []}
        return {"contact": {"id": cid}}


PATIENTS = {"18310": {"FName": "Gule", "LName": "Ishtiaq", "WirelessPhone": "3655550100", "Email": "fam@x.ca"},
            "200": {"FName": "Michael", "LName": "Smith", "WirelessPhone": "4165550001", "Email": ""},
            "300": {"FName": "Ana", "LName": "Lee", "WirelessPhone": "4165550003", "Email": "ana@x.ca"}}


class Oryx:
    def get_patient(self, pid):
        return PATIENTS.get(str(pid))

    def new_patients(self, since, today):
        return [{"id": pid, "first": p["FName"], "last": p["LName"], "phone": p["WirelessPhone"], "email": p["Email"]}
                for pid, p in PATIENTS.items()]


def reset():
    for f in os.listdir(DATA):
        os.remove(os.path.join(DATA, f))
    CONTACTS.clear(); HOLDERS.clear(); MADE.clear()


g, ox = G(), Oryx()
FAMILY = {"id": "FAMILY", "firstName": "Bisha", "lastName": "Ishtiaq", "tags": ["oryx patient"]}

# 1. the appointment came first (Nov 19, 12:54): its contact (no phone / email: they're the family's) is linked
reset()
HOLDERS.update({"+13655550100": FAMILY, "fam@x.ca": FAMILY})
CONTACTS.update(FAMILY=FAMILY, C1={"id": "C1", "firstName": "Gule", "lastName": "Ishtiaq", "tags": ["oryx patient"]})
handlers.save_contacts({"C1": {"status": "existing", "pat_num": "18310", "name": ["Gule", "Ishtiaq"]},
                        "FAMILY": {"status": "existing", "pat_num": "999"}})
PATIENTS_ALL = dict(PATIENTS)
PATIENTS.clear(); PATIENTS["18310"] = PATIENTS_ALL["18310"]
oryx_sync.sync_new_patients(ox, g)                                   # then the patient sync (1:02)
assert MADE == [] and oryx_sync._state()["patients"] == {"18310": "C1"}, (MADE, oryx_sync._state())
print("ok  patient sync after the appointment: uses the linked contact, no second contact")

# 2. the patient sync came first: the appointment code is handed that contact (no second one)
reset()
HOLDERS.update({"+13655550100": FAMILY, "fam@x.ca": FAMILY})
CONTACTS.update(FAMILY=FAMILY)
handlers.save_contacts({"FAMILY": {"status": "existing", "pat_num": "999"}})
oryx_sync.sync_new_patients(ox, g)                                   # nothing linked yet: one contact is made
assert len(MADE) == 1 and oryx_sync._state()["patients"] == {"18310": "NEW1"}
given = []
handlers.od_appointment_event = lambda key, oryx, ghl, contact_id=None: given.append((key, contact_id))
assert oryx_sync._pipeline_event({"AptNum": 5001, "PatNum": "18310"}, ox, g, set()) == "done"
assert given == [("5001", "NEW1")], given
# ... but once the appointment code linked a contact, the usual way decides (nothing is handed over)
handlers.save_contacts({"NEW1": {"pat_num": "18310", "name": ["Gule", "Ishtiaq"]}, "FAMILY": {"pat_num": "999"}})
oryx_sync._pipeline_event({"AptNum": 5002, "PatNum": "18310"}, ox, g, set())
assert given[-1] == ("5002", None)
# gone from GHL, or now someone else's name: not handed over
handlers.save_contacts({"FAMILY": {"pat_num": "999"}})
CONTACTS["NEW1"] = dict(CONTACTS["NEW1"], firstName="Someone", lastName="Else")
oryx_sync._pipeline_event({"AptNum": 5003, "PatNum": "18310"}, ox, g, set())
CONTACTS.pop("NEW1")
oryx_sync._pipeline_event({"AptNum": 5004, "PatNum": "18310"}, ox, g, set())
assert given[-2:] == [("5003", None), ("5004", None)]
print("ok  appointment after the patient sync: handed the patient sync's contact; not when linked, gone or renamed")

# 3. a lead holds the phone under a close name: the same person (marketing win), never a new contact
reset()
PATIENTS.clear(); PATIENTS["200"] = PATIENTS_ALL["200"]
LEAD = {"id": "LEAD", "firstName": "Mike", "lastName": "", "tags": ["facebook lead"]}
HOLDERS["+14165550001"] = LEAD
CONTACTS["LEAD"] = LEAD
oryx_sync.sync_new_patients(ox, g)
assert MADE == [] and oryx_sync._state()["patients"] == {"200": "LEAD"}
oryx_sync._pipeline_event({"AptNum": 6001, "PatNum": "200"}, ox, g, set())
assert given[-1] == ("6001", None)          # the appointment code itself takes the lead (marketing win)
print("ok  a lead holding the phone: no new contact; the appointment code keeps the marketing win")

# 4. an ordinary new patient: made once, as before
reset()
PATIENTS.clear(); PATIENTS["300"] = PATIENTS_ALL["300"]
oryx_sync.sync_new_patients(ox, g)
assert MADE == [("Ana", "Lee", "+14165550003", "ana@x.ca")]
oryx_sync.sync_new_patients(ox, g)
assert len(MADE) == 1                       # never twice
print("ok  an ordinary new patient: one contact, as before")

# 5. GHL doesn't answer: the appointment is tried again later (no guess, no second contact)
reset()
PATIENTS.clear(); PATIENTS["18310"] = PATIENTS_ALL["18310"]
oryx_sync._save(oryx_sync.STATE_FILE, {"patients": {"18310": "X"}})
CONTACTS["X"] = {"id": "X", "firstName": "Gule", "lastName": "Ishtiaq"}
G.get_contact = lambda self, cid: (_ for _ in ()).throw(requests.HTTPError("503", response=Resp(503, "busy")))
try:
    oryx_sync._pipeline_event({"AptNum": 7001, "PatNum": "18310"}, ox, g, set())
    raise AssertionError("should have raised")
except requests.HTTPError:
    pass
print("ok  GHL busy: the appointment waits for the next look")
print("\nALL ORYX PATIENT-LINK TESTS PASSED")

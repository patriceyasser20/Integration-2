"""Test: updating a contact whose phone belongs to another contact (Malik Brady / Roxon Brady) no longer fails.
    python test_update_shared_phone.py"""
import os
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.modules["config"] = types.SimpleNamespace(
    GHL_LOCATION_ID="LOC", GHL_BASE_URL="https://x", GHL_API_VERSION="v", GHL_PRIVATE_TOKEN="t", GHL_PIPELINE_ID="P",
    DATA_DIR=tempfile.mkdtemp())
sys.modules["ghl_auth"] = types.SimpleNamespace(has_credentials=lambda: True, attach=lambda h: None)
import ghl_client  # noqa: E402
from ghl_client import GHLClient  # noqa: E402

MALIK = {"id": "M1", "firstName": "Malik", "lastName": "Brady", "email": "malik@example.com", "tags": []}
ROXON = {"id": "R1", "firstName": "Roxon", "lastName": "Brady", "phone": "+15550001111"}


class Resp:
    def __init__(self, code, body):
        self.status_code, self.text, self._b = code, body, body

    def json(self):
        return {"contact": {"id": "M1"}}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"{self.status_code} Client Error")


calls = []


def put(url, headers=None, json=None, timeout=None):
    calls.append(("PUT", url, dict(json)))
    if "phone" in json:
        return Resp(400, '{"message":"This location does not allow duplicated contacts."}')
    return Resp(200, "{}")


ghl_client.requests.put = put


class G(GHLClient):
    def __init__(self):
        self.base_url, self.headers = "https://x", {}
        self.notes, self.tags = [], []

    def _same_person_contact(self, *a):
        return {"contact": MALIK}

    def find_contact_by_phone_or_email(self, phone=None, email=None):
        return {"contact": ROXON if phone else MALIK}

    def add_contact_note(self, cid, text):
        self.notes.append((cid, text))

    def add_contact_tags(self, cid, tags):
        self.tags.append((cid, tags))


g = G()
g.upsert_contact("Malik", "Brady", "+15550001111", "malik@example.com", tags=["oryx import"])
assert [c[2].get("phone") for c in calls] == ["+15550001111", None], calls       # tried with it, then without
assert calls[1][2]["email"] == "malik@example.com" and calls[1][2]["firstName"] == "Malik"
assert g.tags == [("M1", [GHLClient.SHARED_DETAILS_TAG])] and "Roxon Brady" in g.notes[0][1]
print("ok  phone taken by another contact: the update goes through without it, tagged and noted once")

calls.clear()
MALIK["tags"] = [GHLClient.SHARED_DETAILS_TAG]
g = G()
g.upsert_contact("Malik", "Brady", "+15550001111", "malik@example.com")
assert len(calls) == 2 and g.notes == [] and g.tags == []
print("ok  already tagged: no second note or tag")

ghl_client.requests.put = lambda *a, **k: Resp(400, '{"message":"bad email"}')
try:
    G().upsert_contact("Malik", "Brady", "+15550001111", "bad@")
    raise AssertionError("other errors must still fail")
except RuntimeError:
    print("ok  other GHL errors still fail and are reported as before")
print("\nALL PASSED")

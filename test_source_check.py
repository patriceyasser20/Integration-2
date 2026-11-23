"""Test for source_check.py (read-only):  python test_source_check.py"""
import io
import json
import os
import sys
import tempfile
from contextlib import redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = tempfile.mkdtemp()
os.environ.update(DATA_ROOT=ROOT, DATA_DIR=ROOT, DASHBOARD_DIR=os.path.join(ROOT, "dashboard"))
os.makedirs(os.path.join(ROOT, "mississauga"))
json.dump({"A1": {"contact_id": "C9", "datetime": "2026-11-24 10:00:00", "arrived": False},
           "A2": {"contact_id": "OTHER", "datetime": "2026-11-24 11:00:00"}},
          open(os.path.join(ROOT, "mississauga", "apt_map.json"), "w"))
json.dump({"C9": {"status": "new", "pat_num": "18400"}}, open(os.path.join(ROOT, "mississauga", "contact_map.json"), "w"))

import source_check  # noqa: E402

CONTACT = {"id": "C9", "firstName": "", "lastName": "", "phone": "+16476711618", "source": "",
           "attributionSource": {"sessionSource": "Paid Search", "medium": "call"}, "lastAttributionSource": {}}
asked = []


def ghl(cid, path, params=None):
    asked.append((path, params))
    if path == "/contacts/search/duplicate":
        return {"contact": {"id": "C9"}} if params.get("number") == "+16476711618" else {}
    if path == "/contacts/C9":
        return {"contact": CONTACT}
    raise AssertionError(path)


source_check.GHL_GET = ghl
source_check.LOCATION = lambda cid: "LOC1"
out = io.StringIO()
with redirect_stdout(out):
    assert source_check.main(["mississauga", "+1 (647) 671-1618"]) == 0
text = out.getvalue()
assert "Contact source: (empty)" in text and "First attribution: Paid Search" in text
assert "Counted as: Google ads" in text and "rule:" in text
assert "1 appointment(s) linked" in text and "2026-11-24" in text and "A2" not in text
assert asked[0] == ("/contacts/search/duplicate", {"locationId": "LOC1", "number": "+16476711618"})
out = io.StringIO()
with redirect_stdout(out):
    assert source_check.main(["mississauga", "+19999999999"]) == 1
assert "No GHL contact" in out.getvalue()
out = io.StringIO()
with redirect_stdout(out):
    assert source_check.main(["mississauga", "+16476711618", "--raw"]) == 0
assert '"attributionSource"' in out.getvalue() and '"Paid Search"' in out.getvalue() and "+16476711618" not in out.getvalue()
CONTACT.update(attributionSource={"sessionSource": "Other", "medium": "other"}, tags=["website call: gmb marketing"])
out = io.StringIO()
with redirect_stdout(out):
    source_check.main(["mississauga", "+16476711618"])
assert "Counted as: Google Business Profile / reviews" in out.getvalue() and "call tag" in out.getvalue(), out.getvalue()
# --call: always reads the first incoming call, and says what it found (or why it couldn't)
CALLS = {"/phone-system/numbers/location/LOC1": {"numbers": [{"phoneNumber": "+12892102382", "friendlyName": "Pool Line"}]},
         "/phone-system/number-pools": {"data": []},
         "/conversations/search": {"conversations": [{"id": "CV1"}]},
         "/conversations/CV1/messages": {"messages": {"messages": [
             {"messageType": "TYPE_CALL", "direction": "inbound", "to": "+12892102382", "dateAdded": "2026-11-21T17:09:00Z"}]}}}
base = source_check.GHL_GET
source_check.GHL_GET = lambda cid, path, params=None: CALLS[path] if path in CALLS else base(cid, path, params)
out = io.StringIO()
with redirect_stdout(out):
    source_check.main(["mississauga", "+16476711618", "--call"])
t = out.getvalue()
assert "First incoming call: 2026-11-21" in t and "+12892102382" in t and "Pool Line" in t, t
source_check.GHL_GET = lambda cid, path, params=None: (_ for _ in ()).throw(RuntimeError("GHL answered HTTP 401")) \
    if path.startswith(("/conversations", "/phone-system")) else base(cid, path, params)
out = io.StringIO()
with redirect_stdout(out):
    source_check.main(["mississauga", "+16476711618", "--call"])
assert "HTTP 401" in out.getvalue() and "Connect GHL again" in out.getvalue(), out.getvalue()
source_check.GRANTED = lambda cid: ("contacts.readonly phonenumbers.read numberpools.read", "2026-11-23 16:05")
out = io.StringIO()
with redirect_stdout(out):
    source_check.main(["mississauga", "+16476711618", "--call"])
t = out.getvalue()
assert "connected 2026-11-23 16:05" in t and "missing: conversations.readonly, conversations/message.readonly" in t, t
# when GHL refuses the calls, its own answer is shown for each API version (to find out why)
probes = []
source_check.PROBE = lambda cid, path, params, version: probes.append(version) or (401, '{"message":"not authorized"}') \
    if version == "2021-07-28" else (200, '{"conversations":[]}')
source_check.GHL_GET = lambda cid, path, params=None: (_ for _ in ()).throw(RuntimeError("GHL answered HTTP 401")) \
    if path.startswith("/conversations") else CALLS.get(path) or base(cid, path, params)
out = io.StringIO()
with redirect_stdout(out):
    source_check.main(["mississauga", "+16476711618", "--call"])
t = out.getvalue()
assert "Version 2021-07-28: HTTP 401" in t and "not authorized" in t and "Version 2021-04-15: HTTP 200" in t, t

# the search answers, so the messages of the contact's first conversation are probed too (with and without the call filter)
def probe2(cid, path, params, version):
    if path == "/conversations/search":
        return 200, '{"conversations":[{"id":"conv1"}]}'
    assert path == "/conversations/conv1/messages", path
    return (401, '{"message":"The token is not authorized for this scope."}') if params.get("type") else (200, "{}")
source_check.PROBE = probe2
out = io.StringIO()
with redirect_stdout(out):
    source_check.main(["mississauga", "+16476711618", "--call"])
t = out.getvalue()
assert "Messages, calls only, Version 2021-07-28: HTTP 401" in t and "not authorized for this scope" in t, t
assert "Messages, all types, Version 2021-04-15: HTTP 200" in t, t
source_check.GHL_GET = base
print("ok  source_check: finds the contact, shows each source step, the group, and its appointments")
print("\nALL SOURCE CHECK TESTS PASSED")

"""Tests: a contact with no real source gets it from the number they called (Nov 23).
    python test_sources_calls.py
1. its call tag ("call source: google ads extension", "website call: gmb marketing"), written by the clinic's GHL;
2. else its first incoming call: the number it called, by that number's name in GHL (needs the app's call and phone
   permissions; without them nothing breaks, the step is skipped)."""
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = tempfile.mkdtemp()
os.environ.update(DATA_ROOT=ROOT, DATA_DIR=ROOT, DASHBOARD_DIR=os.path.join(ROOT, "dashboard"))
from dashboard import sources as s  # noqa: E402

# ── the rule ──
real = {"source": "facebook paid", "tags": ["call source: google ads extension"]}
assert s.explain(real)[:2] == ("Facebook / Instagram / social", "its Contact source")       # a real source wins
att = {"source": "", "attributionSource": {"sessionSource": "Paid Social"}, "tags": ["website call: gmb marketing"]}
assert s.explain(att)[0] == "Facebook / Instagram / social"                                   # a real attribution too
for tags, group in [(["call source: google ads extension"], "Google ads"),
                    (["website call: gmb marketing"], "Google Business Profile / reviews"),
                    (["call source: website none"], "Website"),
                    (["Call Source: Facebook Ads"], "Facebook / Instagram / social"),
                    (["call source: meta number"], "Facebook / Instagram / social"),
                    (["call source: email phone"], "email phone (tag)"),          # a tag no group knows: its own group
                    (["call source: Something New"], "something new (tag)")]:
    c = {"source": "", "attributionSource": {"sessionSource": "Other", "medium": "other"}, "tags": ["oryx patient"] + tags}
    grp, rule, raw = s.explain(c)
    assert grp == group and "tag" in rule and raw.endswith(" (tag)") and ":" not in raw, (tags, grp, rule, raw)
    assert s.category(s.raw_source(c)) == group                                                # what's stored and counted
assert s.explain({"tags": ["recall due"]})[0] == "Not recorded"                               # "recall": not a call tag
assert s.raw_source({"tags": ["website call: gmb marketing"]}) == "gmb marketing (tag)"        # shown as written
assert s.category("Called: website none") == "Website"                    # last night's stored form still counts
assert s.is_group("email phone (tag)") and s.is_group("Website") and not s.is_group("nonsense")
assert s.color("email phone (tag)").startswith("#") and s.color("email phone (tag)") == s.color("email phone (tag)")
assert s.rank("Clinic (walk-in / existing)") < s.rank("email phone (tag)") < s.rank("Other") < s.rank("Not recorded")
# the number called, when there's no tag
c = {"source": "", "tags": []}
assert s.explain(c, number_name="GMB Marketing")[:2] == ("Google Business Profile / reviews", "the number it called")
assert s.explain(c, number_name="Mississauga Smiles (New Local Number Pool)")[0] == "Website"
assert s.explain(c, number_name="Google Ads Extension (New)")[0] == "Google ads"
assert s.explain(c)[0] == "Not recorded"
print("ok  rule: real source > real attribution > call tag > number called; names grouped like the clinic means them")

# ── reading the number called from GHL ──
calls = {"/phone-system/numbers/location/LOC1": {"numbers": [
            {"phoneNumber": "+13433218949", "friendlyName": "GMB Marketing"},
            {"phoneNumber": "+12892050115", "friendlyName": "Google Ads Extension (New)"}]},
         "/phone-system/number-pools": {"data": [{"name": "Mississauga Smiles (New Local Number Pool)",
                                                  "numbers": [{"phoneNumber": "+12892102382"}]}]},
         "/conversations/search": {"conversations": [{"id": "CV1"}]},
         "/conversations/CV1/messages": {"messages": {"messages": [
             {"messageType": "TYPE_SMS", "direction": "inbound", "to": "+13433218949", "dateAdded": "2026-11-20T10:00:00Z"},
             {"messageType": "TYPE_CALL", "direction": "outbound", "to": "+16475550000", "dateAdded": "2026-11-20T11:00:00Z"},
             {"messageType": "TYPE_CALL", "direction": "inbound", "to": "+1 (289) 205-0115", "dateAdded": "2026-11-21T09:00:00Z"},
             {"messageType": "TYPE_CALL", "direction": "inbound", "to": "+13433218949", "dateAdded": "2026-11-20T16:00:00Z"}]}}}
asked = []


def get(cid, path, params=None):
    asked.append(path)
    if path in calls:
        return calls[path]
    raise RuntimeError("GHL answered HTTP 404")


names = s.number_names("miss", "LOC1", get)
assert names["2892050115"] == "Google Ads Extension (New)" and names["2892102382"].endswith("Number Pool)")
assert s.called_number_name("miss", "LOC1", "C1", names, get) == "GMB Marketing"            # the FIRST inbound call
denied = lambda cid, path, params=None: (_ for _ in ()).throw(RuntimeError("GHL answered HTTP 401"))
assert s.number_names("miss", "LOC1", denied) == {} and s.called_number_name("miss", "LOC1", "C1", names, denied) is None

# fetch: only contacts with nothing to go on, and an appointment, are looked up (few calls)
os.makedirs(os.path.join(ROOT, "miss"))
json.dump({"A1": {"contact_id": "C1"}, "A2": {"contact_id": "C2"}}, open(os.path.join(ROOT, "miss", "apt_map.json"), "w"))
page = {"contacts": [{"id": "C1", "source": "", "tags": []},                                   # unknown, booked: looked up
                     {"id": "C2", "source": "facebook paid", "tags": []},                      # known: not looked up
                     {"id": "C3", "source": "", "tags": []}], "meta": {}}                       # unknown, never booked: not
calls["/contacts/"] = page
asked.clear()
out = s.fetch("miss", ghl_get=get, location="LOC1")
assert out == {"C1": "Called: GMB Marketing", "C2": "facebook paid", "C3": ""}, out
assert asked.count("/conversations/search") == 1
print("ok  number called: first incoming call, its number's name (pools too); skipped without the permissions")

# ── a GHL account with HIPAA mode on: GHL never gives apps the messages, so the read stops asking after the first no ──
HIPAA_NO = "GHL answered HTTP 401 (CONVERSATIONS_HIPAA_RESTRICTED)"


def hipaa(cid, path, params=None):
    asked.append(path)
    if path.endswith("/messages"):
        raise RuntimeError(HIPAA_NO)
    return calls[path] if path in calls else get(cid, path, params)


json.dump({"A1": {"contact_id": "C1"}, "A3": {"contact_id": "C3"}}, open(os.path.join(ROOT, "miss", "apt_map.json"), "w"))
asked.clear()
out = s.fetch("miss", ghl_get=hipaa, location="LOC1")
assert out == {"C1": "", "C2": "facebook paid", "C3": ""}, out
assert sum(p.endswith("/messages") for p in asked) == 1, asked          # 2 booked unknowns, GHL asked once
print("ok  HIPAA mode: the call lookup stops after GHL's first no (no wasted calls)")

# ── _ghl_get puts GHL's reason code in its error (that is how the HIPAA no is told apart) ──
import types  # noqa: E402
from dashboard import app as dash_app  # noqa: E402
import requests  # noqa: E402
fake = types.SimpleNamespace(API="https://x", access_token=lambda cid: "T")
dash_app._program = lambda: (fake, None)
real_get = requests.get
requests.get = lambda *a, **k: types.SimpleNamespace(
    status_code=401, text='{"canonicalCode":"CONVERSATIONS_HIPAA_RESTRICTED","message":"Can not fetch messages"}',
    json=lambda: {"canonicalCode": "CONVERSATIONS_HIPAA_RESTRICTED"})
try:
    dash_app._ghl_get("miss", "/conversations/CV1/messages")
    raise AssertionError("no error")
except RuntimeError as e:
    assert str(e) == HIPAA_NO, e
requests.get = lambda *a, **k: types.SimpleNamespace(status_code=404, text="Not Found", json=lambda: 1 / 0)
try:
    dash_app._ghl_get("miss", "/x")
    raise AssertionError("no error")
except RuntimeError as e:
    assert str(e) == "GHL answered HTTP 404", e
requests.get = real_get
print("ok  GHL's errors carry its reason code when it gives one")
print("\nALL SOURCE-FROM-CALL TESTS PASSED")

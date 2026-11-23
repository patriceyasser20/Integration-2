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
                    (["call source: something new"], "Phone call")]:
    c = {"source": "", "attributionSource": {"sessionSource": "Other", "medium": "other"}, "tags": ["oryx patient"] + tags}
    grp, rule, raw = s.explain(c)
    assert grp == group and "tag" in rule and raw.startswith("Called: "), (tags, grp, rule, raw)
    assert s.category(s.raw_source(c)) == group                                                # what's stored and counted
assert s.explain({"tags": ["recall due"]})[0] == "Not recorded"                               # "recall": not a call tag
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
print("\nALL SOURCE-FROM-CALL TESTS PASSED")

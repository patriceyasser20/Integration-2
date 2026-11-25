"""Offline check of OpenDentalClient.set_confirmed with a fake Open Dental (no network)."""
import os, sys
os.environ["OPENTENTAL"] = "x"
sys.path.insert(0, ".")
import config
config.OPENDENTAL_DEVELOPER_KEY = "d"; config.OPENDENTAL_CUSTOMER_KEY = "c"
import opendental_client as oc

class R:
    def __init__(self, data, code=200): self._d, self.status_code, self.text, self.content, self.headers = data, code, "", b"x", {}
    def json(self): return self._d
    def raise_for_status(self): pass

apts = {1: {"AptNum": 1, "Confirmed": 22, "confirmed": "Arrived", "AptDateTime": "2026-10-16 08:00:00"},
        2: {"AptNum": 2, "Confirmed": 7, "confirmed": "Unconfirmed", "AptDateTime": "2026-10-16 17:30:00"}}
puts = []
def fake_get(url, headers=None, params=None, timeout=None):
    if url.endswith("/appointments"): return R(list(apts.values()))
    return R(apts[int(url.rsplit("/", 1)[1])])
def make_put(honours):
    def fake_put(url, headers=None, json=None, timeout=None):
        puts.append(json)
        if honours(json):
            n = int(url.rsplit("/", 1)[1]); v = json.get("Confirmed", json.get("confirmed"))
            name = {22: "Arrived", 7: "Unconfirmed"}[v]
            apts[n].update(Confirmed=v, confirmed=name)
        return R({})
    return fake_put
oc.requests.get = fake_get

c = oc.OpenDentalClient()
assert c.confirmation_defnum("Arrived") == 22 and c.confirmation_defnum("unconfirmed") == 7 and c.confirmation_defnum("Nope") is None

oc.requests.put = make_put(lambda j: "Confirmed" in j)      # Open Dental listens to "Confirmed"
c.set_confirmed(2, "Arrived"); assert apts[2]["confirmed"] == "Arrived", apts[2]
oc.requests.put = make_put(lambda j: False)                 # Open Dental ignores it: must NOT claim success
apts[2].update(Confirmed=7, confirmed="Unconfirmed")
try:
    c.set_confirmed(2, "Arrived"); raise SystemExit("should have raised")
except RuntimeError as e:
    assert "still shows" in str(e), e
try:
    c.set_confirmed(2, "Nope"); raise SystemExit("should have raised")
except RuntimeError as e:
    assert "don't know" in str(e)

# Open Dental's list of confirmation statuses gives the number even when no appointment has that status yet
def dget(url, headers=None, params=None, timeout=None):
    if url.endswith("/definitions"):
        assert params == {"Category": 2}
        return R([{"DefNum": 19, "Category": 2, "ItemName": "Unconfirmed"}, {"DefNum": 23, "Category": 2, "ItemName": "Arrived"},
                  {"DefNum": 31, "Category": 2, "ItemName": "Ready to go Back"}])
    return R([])   # no appointments at all
oc.requests.get = dget
c2 = oc.OpenDentalClient()
assert c2.confirmation_defnum("Arrived") == 23 and c2.confirmation_defnum("ready to go back") == 31, c2.__dict__
config.OPENDENTAL_CONFIRMED_DEFNUMS = {"Arrived": 99}
assert oc.OpenDentalClient().confirmation_defnum("Arrived") == 99, "the setting still wins when it is given"
config.OPENDENTAL_CONFIRMED_DEFNUMS = {}

# the "existing patient" rule: same first AND last name, plus the same email OR the same phone
pats = [{"PatNum": 1, "FName": "Allan", "LName": "Lewis", "Email": "fam@x.com", "WirelessPhone": "2266412000"}]
def pget(url, headers=None, params=None, timeout=None):
    params = params or {}
    return R([p for p in pats if ("Email" in params and p["Email"] == params["Email"]) or ("Phone" in params and params["Phone"] in p["WirelessPhone"])])
oc.requests.get = pget
cl = oc.OpenDentalClient()
find = lambda **k: cl.find_patient_by_phone_or_email(**k)
assert find(phone="+12266412000", email="other@x.com", first_name="allan", last_name="LEWIS")["PatNum"] == 1, "same name + same phone, different email"
assert find(phone="+14165550000", email="fam@x.com", first_name="Allan", last_name="Lewis")["PatNum"] == 1, "same name + same email, different phone"
assert find(phone="+12266412000", email="fam@x.com", first_name="Janat", last_name="Lewis") is None, "a family member sharing both is NOT the patient"
assert find(phone="+12266412000", email="fam@x.com", first_name="Allan", last_name="") is None and find(phone="+12266412000") is None, "no full name, no match"

# GHL contacts: a family member sharing an email or phone is never taken (or renamed) as this patient
import ghl_client as gc
config.GHL_PRIVATE_TOKEN = "t"; config.GHL_LOCATION_ID = "L"
book = {"A": {"id": "A", "firstName": "pawlo", "lastName": "ricko", "email": "pawlo@gmail.com", "phone": "+12266396699", "tags": []},
        "B": {"id": "B", "firstName": "justin", "lastName": "pawlo", "email": "justin@gmail.com", "phone": "+12266378617", "tags": []}}
class GR:
    def __init__(self, code, data): self.status_code, self._d, self.text, self.content = code, data, json.dumps(data), b"x"
    def json(self): return self._d
    def raise_for_status(self):
        if self.status_code >= 400: raise gc.requests.HTTPError(response=self)
import json
def g_get(url, headers=None, params=None, timeout=None):
    params = params or {}
    for c in book.values():
        if ("email" in params and c["email"] == params["email"]) or ("number" in params and c["phone"] == params["number"]):
            return GR(200, {"contact": dict(c)})
    return GR(400, {"message": "not found"})
def g_post(url, headers=None, json=None, timeout=None):
    for c in book.values():
        if (json.get("email") and c["email"] == json["email"]) or (json.get("phone") and c["phone"] == json["phone"]):
            return GR(400, {"message": "This location does not allow duplicated contacts.", "meta": {"contactId": c["id"]}})
    nid = f"N{len(book)}"; book[nid] = {"id": nid, "firstName": json["firstName"], "lastName": json["lastName"],
                                       "email": json.get("email", ""), "phone": json.get("phone", ""), "tags": json.get("tags", [])}
    return GR(201, {"contact": {"id": nid}})
def g_put(url, headers=None, json=None, timeout=None):
    cid = url.rsplit("/", 1)[1]; book[cid].update(json); return GR(200, {"contact": {"id": cid}})
gc.requests.get, gc.requests.post, gc.requests.put = g_get, g_post, g_put
g = gc.GHLClient()
flags = []   # the tag / note the front desk would get (recorded here, never sent)
g.add_contact_note = lambda cid, text: flags.append(("note", cid, text))
g.add_contact_tags = lambda cid, tags: flags.append(("tag", cid, tags))
# Justin's Open Dental record: pawlo ricko's email, his own phone -> HIS contact (B), pawlo ricko untouched
r = g.upsert_contact("Justin", "Pawlo", "+12266378617", "pawlo@gmail.com", tags=["Open Dental Patient"])
assert r["contact"]["id"] == "B", r
assert (book["A"]["firstName"], book["A"]["lastName"]) == ("pawlo", "ricko"), "the family member is never renamed"
# someone new who shares only an email with pawlo ricko -> their own contact, without the taken email
r = g.upsert_contact("Mia", "Ricko", "+14165550000", "pawlo@gmail.com")
nid = r["contact"]["id"]; assert nid not in ("A", "B") and book[nid]["firstName"] == "Mia" and book[nid]["phone"] == "+14165550000"
assert (book["A"]["firstName"], book["A"]["email"]) == ("pawlo", "pawlo@gmail.com")
# the same person (name matches, case ignored) is still found and updated, as before
r = g.upsert_contact("PAWLO", "Ricko", "+12266396699", "pawlo@gmail.com")
assert r["contact"]["id"] == "A"
# FAMILY_CHECK_TAG: a new contact sharing a phone / email with someone else is tagged and noted for the front desk
flags.clear()
assert not getattr(config, "FAMILY_CHECK_TAG", ""), "not set: the standard tag is used"
r = g.upsert_contact("Leo", "Ricko", "+14165550001", "pawlo@gmail.com")
assert ("tag", r["contact"]["id"], [gc.GHLClient.SHARED_DETAILS_TAG]) in flags, "on by default"
flags.clear()
config.FAMILY_CHECK_TAG = "off"
r = g.upsert_contact("Lia", "Ricko", "+14165550003", "pawlo@gmail.com")
assert flags == [], "switched off: nothing tagged"
flags.clear()
config.FAMILY_CHECK_TAG = "sync check family"
r = g.upsert_contact("Ava", "Ricko", "+14165550002", "pawlo@gmail.com")
nid = r["contact"]["id"]
notes = [f for f in flags if f[0] == "note"]; tags = [f for f in flags if f[0] == "tag"]
assert tags == [("tag", nid, ["sync check family"])], flags
assert len(notes) == 1 and notes[0][1] == nid and "pawlo ricko" in notes[0][2].lower() and "this email: pawlo@gmail.com" in notes[0][2] \
    and "WITHOUT it" in notes[0][2] and "(contact A)" in notes[0][2], notes
assert "email" not in book[nid] or not book[nid]["email"], "still created without the taken email"
print("    ... a location that ALLOWS duplicates: still flagged, the note says both have it")
flags.clear()
_strict = gc.requests.post
def g_post_allow(url, headers=None, json=None, timeout=None):
    nid = f"N{len(book)}"; book[nid] = {"id": nid, "firstName": json["firstName"], "lastName": json["lastName"],
                                       "email": json.get("email", ""), "phone": json.get("phone", ""), "tags": []}
    return GR(201, {"contact": {"id": nid}})
gc.requests.post = g_post_allow
r = g.upsert_contact("Zoe", "Pawlo", "+12266378617", "zoe@x.com")
assert [f[0] for f in flags] == ["note", "tag"] and "justin pawlo" in flags[0][2].lower() \
    and "already has this phone: +12266378617" in flags[0][2] and "WITHOUT it" not in flags[0][2], flags
gc.requests.post = _strict
print("    ... the same person (name matches) is never flagged")
flags.clear()
r = g.upsert_contact("Pawlo", "Ricko", "+12266396699", "pawlo@gmail.com")
assert r["contact"]["id"] == "A" and flags == []
print("    ... a failing tag/note never fails the contact")
def boom(*a): raise RuntimeError("GHL down")
g.add_contact_note = boom
r = g.upsert_contact("Eli", "Ricko", "+14165550003", "pawlo@gmail.com")
assert r["contact"]["id"] in book
config.FAMILY_CHECK_TAG = ""
print("CLIENT TESTS PASSED")
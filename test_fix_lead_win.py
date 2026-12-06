"""tools/fix_lead_win.py, the "lead's card only" case (Dec 6):  python test_fix_lead_win.py
An existing patient who came to GHL as a LEAD first (a form, Facebook) but whose lead card the sync put in the
Existing Patient column, with no sync card of its own (Aroma: patient 6747, a form on Oct 30 then a visit on Nov 3;
patient 10150, Facebook on Dec 2, the appointment broken). The tool now makes them a marketing win: the lead's card
leaves the Existing Patient column for the column its visits put it in (Treatment Started with the value of the visits
completed since the lead, else Appointment Booked, else No Show), the box is cleared, the sync's notes say "new
since the lead" and the tags are swapped. Dry run first; nothing written without --apply. Fake GHL and Open Dental."""
import json
import os
import runpy
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.chdir(HERE)
import requests  # noqa: E402
import config  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


os.environ.update(GHL_PRIVATE_TOKEN="t", GHL_LOCATION_ID="LOC", LEADWIN_CHILD="1")
config.GHL_PRIVATE_TOKEN, config.GHL_LOCATION_ID, config.GHL_PIPELINE_ID = "t", "LOC", "PIPE"
config.GHL_STAGE_ID_EXISTING_PATIENT, config.GHL_STAGE_ID_NEW_APPOINTMENT = "S_EX", "S_BOOKED"
config.GHL_STAGE_ID_TREATMENT_STARTED, config.GHL_STAGE_ID_NO_SHOW = "S_TREAT", "S_NOSHOW"


class R:
    def __init__(self, d, code=200):
        self._d, self.status_code, self.text = d, code, json.dumps(d)

    def json(self):
        return self._d


class FakeOD:
    def __init__(self, apts, fees):
        self.apts, self.fees = apts, fees

    def get_appointments(self, date_start=None, date_end=None, offset=0, pat_num=None, **k):
        return [a for a in self.apts if date_start <= a["AptDateTime"][:10] <= date_end][offset:offset + 100]

    def get_procedures_for_appointment(self, apt):
        return [{"ProcFee": self.fees.get(apt, 0)}]


def run(contact, card, apts, fees, apply, pat="6747"):
    data = tempfile.mkdtemp()
    json.dump({contact: {"status": "existing", "pat_num": pat}, "OTHER": {"status": "existing", "pat_num": "1"}},
              open(os.path.join(data, "contact_map.json"), "w"))
    json.dump({"9": {"opp_id": "OTHER_CARD", "contact_id": "OTHER"}}, open(os.path.join(data, "apt_map.json"), "w"))
    os.environ["LEADWIN_DATA"] = data
    writes = []

    def fake(method, url, headers=None, timeout=None, params=None, json=None, **k):
        if method != "GET":
            writes.append((method, url, json))
            return R({})
        if url.endswith("/customFields"):
            return R({"customFields": [{"id": "F_BOX", "name": "Existing Patient"}]})
        if url.endswith(f"/contacts/{contact}"):
            return R({"contact": {"id": contact}})
        if url.endswith("/opportunities/search"):
            return R({"opportunities": [card]})
        if url.endswith(f"/opportunities/{card['id']}"):
            return R({"opportunity": card})
        return R({}, 404)

    real = requests.request
    requests.request = fake
    import pms
    real_make = pms.make_client
    pms.make_client = lambda: FakeOD(apts, fees)
    sys.argv = ["tools/fix_lead_win.py", "aroma", contact] + (["--apply"] if apply else [])
    code = None
    try:
        runpy.run_path(os.path.join(HERE, "tools/fix_lead_win.py"), run_name="__main__")
    except SystemExit as e:
        code = e.code
    finally:
        requests.request, pms.make_client = real, real_make
    cm = json.load(open(os.path.join(data, "contact_map.json")))
    am = json.load(open(os.path.join(data, "apt_map.json")))
    return code, writes, cm, am


FORM = {"id": "CARD_6747", "name": "Form lead", "status": "open", "pipelineId": "PIPE", "pipelineStageId": "S_EX",
        "createdAt": "2026-10-30T15:00:00Z", "source": "Appointment Form - General Form", "monetaryValue": 0,
        "customFields": [{"id": "F_BOX", "fieldValueArray": ["Yes"]}]}
APTS_6747 = [{"AptNum": "30000", "PatNum": "6747", "AptDateTime": "2025-05-01 09:00:00", "AptStatus": "Complete"},
             {"AptNum": "40167", "PatNum": "6747", "AptDateTime": "2026-11-03 10:00:00", "AptStatus": "Complete"},
             {"AptNum": "38799", "PatNum": "6747", "AptDateTime": "2027-03-05 09:00:00", "AptStatus": "Scheduled"}]
FEES = {"30000": 500.0, "40167": 39.0, "38799": 358.0}

print("--- dry run: says what it would do, writes nothing")
code, writes, cm, am = run("C6747", FORM, APTS_6747, FEES, apply=False)
check("dry run: exit 0, nothing written (GHL or the sync's notes)",
      code == 0 and not writes and cm["C6747"]["status"] == "existing")

print("--- --apply, a completed visit since the lead (6747)")
code, writes, cm, am = run("C6747", FORM, APTS_6747, FEES, apply=True)
put = [w for w in writes if w[0] == "PUT" and w[1].endswith("/opportunities/CARD_6747")]
body = put[-1][2] if put else {}
check("the lead's card: Treatment Started, value = visits completed SINCE the lead (39, not the 2025 visit)",
      body.get("pipelineStageId") == "S_TREAT" and float(body.get("monetaryValue")) == 39.0)
check("... the 'Existing Patient' box cleared", {"id": "F_BOX", "field_value": []} in (body.get("customFields") or []))
check("the sync's notes: a marketing win since the lead's day (lead_first), the patient kept",
      cm["C6747"] == {"status": "new", "pat_num": "6747", "lead_first": True, "since": "2026-10-30"}
      and cm["OTHER"]["status"] == "existing")
check("tags: + new patient, - existing patient",
      any(w[0] == "POST" and w[1].endswith("/contacts/C6747/tags") for w in writes)
      and any(w[0] == "DELETE" and w[1].endswith("/contacts/C6747/tags") for w in writes))
check("no card deleted, other contacts' notes untouched",
      not any(w[0] == "DELETE" and "/opportunities/" in w[1] for w in writes) and am == {"9": {"opp_id": "OTHER_CARD", "contact_id": "OTHER"}})

print("--- --apply, only an upcoming appointment since the lead: Appointment Booked, no value")
code, writes, cm, am = run("C6747", FORM, [APTS_6747[0], APTS_6747[2]], FEES, apply=True)
body = next((w[2] for w in writes if w[0] == "PUT"), {})
check("Appointment Booked, value untouched", body.get("pipelineStageId") == "S_BOOKED" and "monetaryValue" not in body)

print("--- --apply, the appointment broken (10150, Facebook)")
FB = dict(FORM, id="CARD_10150", source="Facebook", createdAt="2026-12-02T12:00:00Z")
code, writes, cm, am = run("C10150", FB, [{"AptNum": "40808", "PatNum": "10150", "AptDateTime": "2026-12-02 11:00:00",
                                            "AptStatus": "Broken"}], {"40808": 438.0}, apply=True, pat="10150")
body = next((w[2] for w in writes if w[0] == "PUT"), {})
check("No Show, no value (the broken appointment's fee isn't counted)",
      body.get("pipelineStageId") == "S_NOSHOW" and "monetaryValue" not in body
      and cm["C10150"]["status"] == "new" and cm["C10150"]["since"] == "2026-12-02")

print("--- refuses (changes nothing)")
code, writes, cm, am = run("C6747", dict(FORM, status="lost"), APTS_6747, FEES, apply=True)
check("the lead's card isn't open: nothing changed", code == 1 and not writes and cm["C6747"]["status"] == "existing")
code, writes, cm, am = run("C6747", dict(FORM, pipelineStageId="S_BOOKED"), APTS_6747, FEES, apply=True)
check("the lead's card isn't in the Existing Patient column: nothing changed", code == 1 and not writes)

if failed:
    print(f"{failed} failed")
    sys.exit(1)
print("\nALL FIX_LEAD_WIN TESTS PASSED")

"""Offline check of the sync logic (no network): leads / new / existing patients,
stage moves, and the Value = cumulative payments rule.

Run:  python test_handlers.py
"""
import json
import os
import tempfile

import requests

import config
import handlers
import reverse_sync as rs

tmp = tempfile.mkdtemp()
handlers.MAP_FILE = os.path.join(tmp, "apt_map.json")
handlers.CONTACTS_FILE = os.path.join(tmp, "contact_map.json")
config.STATE_FILE = os.path.join(tmp, "sync_state.json")
rs.REVERSE_STATE_FILE = os.path.join(tmp, "reverse_state.json")
config.GHL_PIPELINE_ID = "P"
config.VALUE_MODE = "payments"
config.GHL_STAGE_ID_NEW_APPOINTMENT = "S_BOOKED"
config.GHL_STAGE_ID_EXISTING_PATIENT = "S_EXIST"
config.GHL_STAGE_ID_TREATMENT_STARTED = "S_TREAT"

FEES = {"T1356": ("Exam", 55.0), "T3541": ("Prophy, Adult", 72.0)}
LABEL = {c: f"{c} {d} - ${f:.2f}" for c, (d, f) in FEES.items()}
EXISTING_LABEL = "Existing Patient"


def http_error(code, body=None):
    r = requests.Response()
    r.status_code = code
    r._content = json.dumps(body or {}).encode()
    return requests.HTTPError(response=r)


class FakeOD:
    def __init__(self):
        self.patients = {
            10: {"PatNum": 10, "FName": "Ann", "LName": "Existing",
                 "WirelessPhone": "5550010", "Email": "a@x.com"},
        }
        self.appts = {}
        self.procs = {}
        self.calls = []
        self.next_apt = 100
        self.next_pat = 200
        self.next_proc = 900
        self.payments = {}

    def find_patient_by_phone_or_email(self, phone=None, email=None, first_name=None, last_name=None):
        for p in self.patients.values():
            if (email and p["Email"] == email) or (phone and p["WirelessPhone"] == phone):
                if (p["FName"], p["LName"]) == (first_name, last_name):
                    return p
        return None

    def create_patient(self, first, last, phone, email):
        self.next_pat += 1
        p = {"PatNum": self.next_pat, "FName": first, "LName": last,
             "WirelessPhone": phone, "Email": email}
        self.patients[self.next_pat] = p
        self.calls.append(("create_patient", self.next_pat))
        return p

    def get_patient(self, n):
        return self.patients[n]

    def get_appointment(self, n):
        if n not in self.appts:
            raise http_error(404)
        return self.appts[n]

    def get_payments(self, pat_num):
        return list(self.payments.get(pat_num, []))

    def get_appointments(self, date_start=None, date_end=None, offset=0):
        return list(self.appts.values())

    def create_appointment(self, pat_num, apt_datetime, prov_num, op, is_new_patient=None, pattern=None):
        self.next_apt += 1
        self.appts[self.next_apt] = {
            "AptNum": self.next_apt, "PatNum": pat_num, "AptDateTime": apt_datetime,
            "AptStatus": "Scheduled", "IsNewPatient": str(bool(is_new_patient))}
        self.calls.append(("create", self.next_apt, apt_datetime, bool(is_new_patient)))
        return {"AptNum": self.next_apt}

    def add_proc(self, apt, code, status="TP"):
        self.next_proc += 1
        desc, fee = FEES[code]
        self.procs.setdefault(apt, []).append({
            "ProcNum": self.next_proc, "ProcCode": code, "descript": desc,
            "ProcFee": str(fee), "ProcStatus": status, "AptNum": apt})

    def attach_procedure(self, pat_num, apt_num, code, proc_date=None):
        self.add_proc(apt_num, code)
        self.calls.append(("proc", apt_num, code))

    def get_procedures_for_appointment(self, n):
        return list(self.procs.get(n, []))

    def delete_procedure(self, proc_num):
        for lst in self.procs.values():
            lst[:] = [p for p in lst if p["ProcNum"] != proc_num]

    def update_appointment(self, n, dt):
        self.calls.append(("update", n, dt))
        self.appts[n]["AptDateTime"] = dt

    def break_appointment(self, n, send_to_unscheduled_list=None):
        self.calls.append(("break", n))
        self.appts[n]["AptStatus"] = "Broken"


class FakeGHL:
    IDS = {"appointment_date_time": "FID", "procedures": "PID", "existing_patient": "EID"}

    def __init__(self):
        self.opps = {}
        self.contacts = {}
        self.calls = []
        self.n = 0

    # contacts
    def get_pipeline_stage_ids(self, pid):
        return ["S_LEAD1", "S_LEAD2", "S_LEAD3", "S_BOOKED", "S_TREAT", "S_EXIST"]

    def upsert_contact(self, first_name, last_name, phone, email, tags=None):
        for cid, c in self.contacts.items():
            if c["email"] == email:
                return {"contact": {"id": cid}}
        cid = f"C{len(self.contacts) + 1}"
        self.contacts[cid] = {"id": cid, "firstName": first_name, "lastName": last_name,
                              "phone": phone, "email": email, "tags": ["sync to open dental"],
                              "customFields": []}
        return {"contact": {"id": cid}}

    def get_contact(self, cid):
        return self.contacts[cid]

    # fields
    def get_custom_field_ids(self, model):
        return dict(self.IDS) if model == "opportunity" else {}

    def ensure_dropdown_options(self, field_id, labels):
        return []

    # opportunities
    def _store(self, opp, custom_fields):
        for cf in custom_fields or []:
            opp["customFields"] = [f for f in opp["customFields"] if f["id"] != cf["id"]]
            v = cf["field_value"]
            opp["customFields"].append(
                {"id": cf["id"], "fieldValueArray": v} if isinstance(v, list)
                else {"id": cf["id"], "fieldValueString": v})

    def create_opportunity(self, contact_id, name, monetary_value=0, source=None, custom_fields=None, stage_id=None):
        for o in self.opps.values():
            if o["contactId"] == contact_id:
                raise http_error(400, {"meta": {"existingId": o["id"]}})
        self.n += 1
        oid = f"N{self.n}"
        opp = {"id": oid, "contactId": contact_id, "status": "open", "name": name,
               "monetaryValue": monetary_value, "customFields": [],
               "pipelineStageId": stage_id or "S_BOOKED"}
        self._store(opp, custom_fields)
        self.opps[oid] = opp
        self.calls.append(("create", oid, name, monetary_value))
        return {"opportunity": {"id": oid}}

    def update_opportunity(self, oid, name=None, monetary_value=None, custom_fields=None, stage_id=None):
        opp = self.opps[oid]
        if stage_id:
            opp["pipelineStageId"] = stage_id
        if name is not None:
            opp["name"] = name
        if monetary_value is not None:
            opp["monetaryValue"] = monetary_value
        self._store(opp, custom_fields)
        self.calls.append(("update", oid, monetary_value))

    def update_opportunity_status(self, oid, status):
        self.opps[oid]["status"] = status
        self.calls.append(("status", oid, status))

    def delete_opportunity(self, oid):
        self.opps.pop(oid, None)
        self.calls.append(("delete", oid))

    def get_opportunity(self, oid):
        if oid not in self.opps:
            raise http_error(404)
        return self.opps[oid]

    def search_opportunities_by_contact(self, contact_id, pipeline_id=None):
        return [o for o in self.opps.values() if o["contactId"] == contact_id]

    # helpers for the test
    def new_card(self, oid, contact_id, date=None, codes=(), stage="S_LEAD1"):
        opp = {"id": oid, "contactId": contact_id, "status": "open", "name": "card",
               "monetaryValue": 0, "customFields": [], "pipelineStageId": stage}
        cf = []
        if date:
            cf.append({"id": "FID", "field_value": date})
        if codes:
            cf.append({"id": "PID", "field_value": [LABEL[c] for c in codes]})
        self._store(opp, cf)
        self.opps[oid] = opp

    def set_card(self, oid, date=None, codes=None):
        cf = []
        if date:
            cf.append({"id": "FID", "field_value": date})
        if codes:
            cf.append({"id": "PID", "field_value": [LABEL[c] for c in codes]})
        self._store(self.opps[oid], cf)

    def field(self, oid, fid):
        for f in self.opps[oid]["customFields"]:
            if f["id"] == fid:
                return f.get("fieldValueArray", f.get("fieldValueString"))
        return None


def add_contact(ghl, cid, first, last, email, phone, tagged=True):
    ghl.contacts[cid] = {"id": cid, "firstName": first, "lastName": last, "phone": phone,
                         "email": email, "tags": ["sync to open dental"] if tagged else [],
                         "customFields": []}


def values_written(ghl, oid, after=0):
    return [c[2] for c in ghl.calls[after:] if c[0] == "update" and c[1] == oid and c[2] is not None]


od, ghl = FakeOD(), FakeGHL()
add_contact(ghl, "CA", "Ann", "Existing", "a@x.com", "5550010", tagged=False)  # already a patient in Open Dental
add_contact(ghl, "CB", "Bob", "Brandnew", "b@x.com", "5550020", tagged=False)  # a lead, not in Open Dental
add_contact(ghl, "CD", "Dan", "Dee", "d@x.com", "5550040")                     # booked from GHL, not in Open Dental
add_contact(ghl, "CE", "Eve", "Later", "e@x.com", "5550050", tagged=False)     # lead, clinic adds her later
contacts_of = lambda: json.load(open(handlers.CONTACTS_FILE))
creates = lambda: [c for c in od.calls if c[0] == "create"]
patients_made = lambda: [c for c in od.calls if c[0] == "create_patient"]

print("\n--- 1. lead already in Open Dental -> Existing Patient (box + column), no patient created")
ghl.new_card("GA", "CA", stage="S_LEAD1")
handlers.ghl_opportunity_event("GA", ghl, od)
assert contacts_of()["CA"]["status"] == "existing"
assert ghl.field("GA", "EID") == [EXISTING_LABEL] and ghl.opps["GA"]["pipelineStageId"] == "S_EXIST"
assert not patients_made() and not creates()

print("--- 2. brand-new lead -> stays a lead, NOTHING created in Open Dental")
ghl.new_card("GB", "CB", stage="S_LEAD2")
handlers.ghl_opportunity_event("GB", ghl, od)
assert contacts_of()["CB"]["status"] == "lead"
assert not patients_made() and not creates() and ghl.opps["GB"]["pipelineStageId"] == "S_LEAD2"
assert ghl.opps["GB"]["monetaryValue"] == 0

print("--- 3. weeks later the clinic adds the patient and books in Open Dental -> same card, Appointment Booked, still $0")
od.patients[201] = {"PatNum": 201, "FName": "Bob", "LName": "Brandnew", "WirelessPhone": "5550020", "Email": "b@x.com"}
od.appts[300] = {"AptNum": 300, "PatNum": 201, "AptDateTime": "2027-02-01 09:00:00", "AptStatus": "Scheduled", "IsNewPatient": "True"}
od.add_proc(300, "T1356")
handlers.od_appointment_event(300, od, ghl)
assert len(ghl.opps) == 2, "same card, no new opportunity"
assert ghl.opps["GB"]["pipelineStageId"] == "S_BOOKED"
assert ghl.opps["GB"]["monetaryValue"] == 0, "an appointment is not revenue"
assert contacts_of()["CB"]["status"] == "new" and contacts_of()["CB"]["pat_num"] == 201
assert ghl.field("GB", "PID") == [LABEL["T1356"]]

print("--- 4. first payment -> Treatment Started, Value = payment")
od.payments[201] = [{"PayNum": 1, "PayAmt": "100.00"}]
handlers.check_all_payments(od, ghl)
assert ghl.opps["GB"]["pipelineStageId"] == "S_TREAT" and ghl.opps["GB"]["monetaryValue"] == 100.0

print("--- 5. more payments add up; a refund subtracts; nothing changes -> no calls")
od.payments[201].append({"PayNum": 2, "PayAmt": "50.00"})
handlers.od_appointment_event(300, od, ghl)           # the appointment event also re-checks payments
assert ghl.opps["GB"]["monetaryValue"] == 150.0
od.payments[201].append({"PayNum": 3, "PayAmt": "-20.00"})
handlers.check_all_payments(od, ghl)
assert ghl.opps["GB"]["monetaryValue"] == 130.0
n = len(ghl.calls); handlers.check_all_payments(od, ghl); assert len(ghl.calls) == n
assert ghl.opps["GB"]["pipelineStageId"] == "S_TREAT"
assert contacts_of()["CB"]["paid_total"] == 130.0

print("--- 6. existing patient's payments are NOT counted, card stays put")
od.payments[10] = [{"PayNum": 9, "PayAmt": "500.00"}]
od.appts[310] = {"AptNum": 310, "PatNum": 10, "AptDateTime": "2027-03-01 09:00:00", "AptStatus": "Scheduled", "IsNewPatient": "False"}
od.add_proc(310, "T3541")
handlers.od_appointment_event(310, od, ghl)
handlers.check_all_payments(od, ghl)
assert ghl.opps["GA"]["monetaryValue"] == 0 and ghl.opps["GA"]["pipelineStageId"] == "S_EXIST"
assert len(ghl.opps) == 2

print("--- 7. a payment before any card/appointment moves nothing backwards; value stays")
# (Treatment Started card is never moved back to Appointment Booked by a later appointment)
od.appts[320] = {"AptNum": 320, "PatNum": 201, "AptDateTime": "2027-04-01 09:00:00", "AptStatus": "Scheduled", "IsNewPatient": "False"}
od.add_proc(320, "T1356")
handlers.od_appointment_event(320, od, ghl)
assert ghl.opps["GB"]["pipelineStageId"] == "S_TREAT" and ghl.opps["GB"]["monetaryValue"] == 130.0

print("--- 8. cancelling every appointment of a new patient keeps the card (it holds the revenue)")
od.appts[300]["AptStatus"] = "Broken"; handlers.od_appointment_event(300, od, ghl)
od.appts[320]["AptStatus"] = "Broken"; handlers.od_appointment_event(320, od, ghl)
assert ghl.opps["GB"]["status"] == "open" and ghl.opps["GB"]["monetaryValue"] == 130.0

print("--- 9. booked from GHL by someone not in Open Dental -> patient CREATED, new, value $0")
ghl.new_card("GD", "CD", "2027-03-01 10:00", ["T1356"], stage="S_LEAD1")
handlers.ghl_opportunity_event("GD", ghl, od)
assert len(patients_made()) == 1 and len(creates()) == 1
assert creates()[0][3] is True, "booked as a new patient"
assert contacts_of()["CD"]["status"] == "new"
assert ghl.opps["GD"]["monetaryValue"] == 0

print("--- 10. date change in GHL moves the Open Dental appointment")
apt_d = creates()[0][1]
handlers.od_appointment_event(apt_d, od, ghl)
ghl.set_card("GD", date="2027-03-02 10:00")
handlers.ghl_opportunity_event("GD", ghl, od)
assert od.calls[-1] == ("update", apt_d, "2027-03-02 10:00:00"), od.calls[-1]
assert len(creates()) == 1

print("--- 11. timer finds a lead the clinic added -> links the appointment, card to Appointment Booked")
ghl.new_card("GE", "CE", stage="S_LEAD3")
handlers.ghl_opportunity_event("GE", ghl, od)
assert contacts_of()["CE"]["status"] == "lead"
od.patients[202] = {"PatNum": 202, "FName": "Eve", "LName": "Later", "WirelessPhone": "5550050", "Email": "e@x.com"}
od.appts[330] = {"AptNum": 330, "PatNum": 202, "AptDateTime": "2027-05-01 09:00:00", "AptStatus": "Scheduled", "IsNewPatient": "True"}
od.add_proc(330, "T1356")
handlers.check_leads(od, ghl)
assert ghl.opps["GE"]["pipelineStageId"] == "S_BOOKED" and contacts_of()["CE"]["status"] == "new"
assert len(ghl.opps) == 4

print("--- 12. opportunity closed in GHL -> its appointments are broken")
ghl.opps["GD"]["status"] = "lost"
handlers.ghl_opportunity_event("GD", ghl, od)
assert od.appts[apt_d]["AptStatus"] == "Broken"

print("\n=== VALUE_MODE = fees (procedure fees stack on the card) ===")
config.VALUE_MODE = "fees"
add_contact(ghl, "CF", "Fay", "Fees", "f@x.com", "5550060", tagged=True)
print("--- 13. new patient booked from GHL with a procedure -> Value = its fee")
ghl.new_card("GF", "CF", "2025-06-01 10:00", ["T1356"], stage="S_LEAD1")
handlers.ghl_opportunity_event("GF", ghl, od)
apt_f1 = creates()[-1][1]
handlers.od_appointment_event(apt_f1, od, ghl)
assert ghl.opps["GF"]["monetaryValue"] == 55.0, ghl.opps["GF"]["monetaryValue"]
print("--- 14. second appointment -> fees stack")
ghl.set_card("GF", date="2027-07-01 10:00", codes=["T3541"])
handlers.ghl_opportunity_event("GF", ghl, od)
apt_f2 = creates()[-1][1]
handlers.od_appointment_event(apt_f2, od, ghl)
assert ghl.opps["GF"]["monetaryValue"] == 127.0, ghl.opps["GF"]["monetaryValue"]
print("--- 14b. Confirmed changed to Arrived in Open Dental -> Treatment Started, value stays the fees")
assert ghl.opps["GF"]["pipelineStageId"] != "S_TREAT"
od.appts[apt_f1].update(Confirmed=21, confirmed="Unconfirmed")
handlers.od_appointment_event(apt_f1, od, ghl)
assert ghl.opps["GF"]["pipelineStageId"] != "S_TREAT", "not arrived yet"
od.appts[apt_f1].update(Confirmed=22, confirmed="Arrived")  # real API sends number AND name
handlers.od_appointment_event(apt_f1, od, ghl)
assert ghl.opps["GF"]["pipelineStageId"] == "S_TREAT" and ghl.opps["GF"]["monetaryValue"] == 127.0
print("--- 14c. an existing patient who arrives moves nothing")
od.appts[350] = {"AptNum": 350, "PatNum": 10, "AptDateTime": "2027-08-05 09:00:00", "AptStatus": "Scheduled", "Confirmed": "Arrived", "IsNewPatient": "False"}
od.add_proc(350, "T1356")
handlers.od_appointment_event(350, od, ghl)
assert ghl.opps["GA"]["pipelineStageId"] == "S_EXIST" and ghl.opps["GA"]["monetaryValue"] == 0
print("--- 15. payments don't overwrite the fee value")
od.payments[contacts_of()["CF"]["pat_num"]] = [{"PayNum": 77, "PayAmt": "10.00"}]
handlers.check_all_payments(od, ghl)
assert ghl.opps["GF"]["monetaryValue"] == 127.0 and ghl.opps["GF"]["pipelineStageId"] == "S_TREAT"
print("--- 16. one appointment cancelled -> its fee leaves the Value")
od.appts[apt_f2]["AptStatus"] = "Broken"
handlers.od_appointment_event(apt_f2, od, ghl)
assert ghl.opps["GF"]["monetaryValue"] == 55.0, ghl.opps["GF"]["monetaryValue"]
print("--- 17. existing patient: still no value")
od.appts[340] = {"AptNum": 340, "PatNum": 10, "AptDateTime": "2027-08-01 09:00:00", "AptStatus": "Scheduled", "IsNewPatient": "False"}
od.add_proc(340, "T3541")
handlers.od_appointment_event(340, od, ghl)
assert ghl.opps["GA"]["monetaryValue"] == 0

print("\nALL TESTS PASSED")
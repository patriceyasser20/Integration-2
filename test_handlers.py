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
config.LEAD_FIRST_IS_WIN = False   # tests 1-42: the old rule (a lead already in Open Dental -> Existing Patient)
config.GHL_STAGE_ID_NEW_APPOINTMENT = "S_BOOKED"
config.GHL_STAGE_ID_EXISTING_PATIENT = "S_EXIST"
config.GHL_STAGE_ID_TREATMENT_STARTED = "S_TREAT"
config.GHL_STAGE_ID_NO_SHOW = "S_NOSHOW"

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
        self.chart = {}

    def find_patient_by_phone_or_email(self, phone=None, email=None, first_name=None, last_name=None):
        for p in self.patients.values():
            if (email and p["Email"] == email) or (phone and p["WirelessPhone"] == phone):
                if (p["FName"], p["LName"]) == (first_name, last_name):
                    return p
        return None

    def create_patient(self, first, last, phone, email, birthdate=None, gender=None):
        self.next_pat += 1
        p = {"PatNum": self.next_pat, "FName": first, "LName": last,
             "WirelessPhone": phone, "Email": email}
        if birthdate: p["Birthdate"] = birthdate
        self.patients[self.next_pat] = p
        self.calls.append(("create_patient", self.next_pat))
        return p

    def set_birthdate_if_missing(self, n, b):
        p = self.patients[n]
        if p.get("Birthdate") and not p["Birthdate"].startswith("0001"): return False
        p["Birthdate"] = b; return True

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

    def get_patient_procedures(self, pat_num):
        return list(self.chart.get(pat_num, []))

    def break_appt(self, apt, code=None, pat_num=None):
        """Staff use Break Appointment in Open Dental: status Broken; the 'Missed'/'Cancelled'
        choice is recorded as a D9986 / D9987 procedure on the patient."""
        self.appts[apt]["AptStatus"] = "Broken"
        if code:
            self.next_proc += 1
            from datetime import datetime as _dt
            self.chart.setdefault(pat_num, []).append({"ProcNum": self.next_proc, "ProcCode": code,
                "ProcDate": _dt.now().strftime("%Y-%m-%d"), "ProcStatus": "C", "AptNum": 0})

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

    def set_confirmed(self, n, name):
        self.calls.append(("confirmed", n, name))
        self.appts[n].update(Confirmed=22, confirmed=name)

    def break_appointment(self, n, send_to_unscheduled_list=None, break_type=None):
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

    def update_contact_name(self, cid, first, last):
        self.contacts[cid].update(firstName=first, lastName=last)
        self.calls.append(("rename", cid, first, last))

    def fill_contact_details(self, cid, phone, email, first="", last=""):
        c, added = self.contacts[cid], []
        if phone and not c.get("phone"):
            c["phone"] = phone; added.append("phone")
        if email and not c.get("email"):
            c["email"] = email; added.append("email")
        self.calls.append(("fill", cid, tuple(added)))
        return added

    def set_contact_source(self, cid, source, current=None):
        c = self.contacts[cid]
        if str(c.get("source") or "").strip().lower() not in ("", "oryx import", "oryx sync", "open dental sync"):
            return False
        c["source"] = source
        self.calls.append(("contact_source", cid, source))
        return True

    def add_contact_tags(self, cid, tags):
        c = self.contacts.get(cid)
        if c is not None:
            for t in tags:
                if t not in c.setdefault("tags", []):
                    c["tags"].append(t)
        self.calls.append(("tags", cid, list(tags)))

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
               "monetaryValue": monetary_value, "customFields": [], "source": source,
               "pipelineStageId": stage_id or "S_BOOKED"}
        self._store(opp, custom_fields)
        self.opps[oid] = opp
        self.calls.append(("create", oid, name, monetary_value))
        return {"opportunity": {"id": oid}}

    def update_opportunity(self, oid, name=None, monetary_value=None, custom_fields=None, stage_id=None,
                           pipeline_id=None, source=None):
        opp = self.opps[oid]
        if source is not None:
            opp["source"] = source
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

    def search_opportunities_by_contact(self, contact_id, pipeline_id=None, status=None):
        # (status="all": the real code also looks at lost / abandoned cards; the fake keeps every card anyway)
        return [o for o in self.opps.values() if o["contactId"] == contact_id]

    def is_dup_record(self, first, last):
        return False   # no records marked as a duplicate ("..._dup2") in these tests

    def lead_holding(self, phone, email, first, last, taken=None):
        return None    # these tests find the lead through upsert_contact (same email), as before

    # helpers for the test
    def new_card(self, oid, contact_id, date=None, codes=(), stage="S_LEAD1"):
        opp = {"id": oid, "contactId": contact_id, "status": "open", "name": "card",
               "monetaryValue": 0, "customFields": [], "pipelineStageId": stage, "createdAt": "2025-01-01T09:00:00.000Z"}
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
print("--- 13. new patient booked from GHL with a procedure -> Appointment Booked, Value still $0")
ghl.new_card("GF", "CF", "2025-06-01 10:00", ["T1356"], stage="S_LEAD1")
handlers.ghl_opportunity_event("GF", ghl, od)
apt_f1 = creates()[-1][1]
handlers.od_appointment_event(apt_f1, od, ghl)
assert ghl.opps["GF"]["monetaryValue"] == 0, ghl.opps["GF"]["monetaryValue"]
assert ghl.opps["GF"]["pipelineStageId"] == "S_BOOKED"
print("--- 14. second appointment -> still $0 (nothing has arrived yet)")
ghl.set_card("GF", date="2027-07-01 10:00", codes=["T3541"])
handlers.ghl_opportunity_event("GF", ghl, od)
apt_f2 = creates()[-1][1]
handlers.od_appointment_event(apt_f2, od, ghl)
assert ghl.opps["GF"]["monetaryValue"] == 0, ghl.opps["GF"]["monetaryValue"]
print("--- 14b. Confirmed changed to Arrived in Open Dental -> Treatment Started, Value = that appointment's fee")
assert ghl.opps["GF"]["pipelineStageId"] != "S_TREAT"
od.appts[apt_f1].update(Confirmed=21, confirmed="Unconfirmed")
handlers.od_appointment_event(apt_f1, od, ghl)
assert ghl.opps["GF"]["pipelineStageId"] != "S_TREAT", "not arrived yet"
od.appts[apt_f1].update(Confirmed=22, confirmed="Arrived")  # real API sends number AND name
handlers.od_appointment_event(apt_f1, od, ghl)
assert ghl.opps["GF"]["pipelineStageId"] == "S_TREAT" and ghl.opps["GF"]["monetaryValue"] == 55.0, ghl.opps["GF"]["monetaryValue"]
od.appts[apt_f2].update(Confirmed=22, confirmed="Arrived")  # the second visit arrives: its fee is added
handlers.od_appointment_event(apt_f2, od, ghl)
assert ghl.opps["GF"]["monetaryValue"] == 127.0, ghl.opps["GF"]["monetaryValue"]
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

print("\n=== No show / missed appointment ===")
config.GHL_STAGE_ID_NO_SHOW = "S_NOSHOW"
print("--- 18. Break Appointment > Missed in Open Dental -> No Show / Missed Appt")
add_contact(ghl, "CN", "Nora", "Noshow", "n@x.com", "5550070", tagged=True)
ghl.new_card("GN", "CN", "2025-06-10 10:00", ["T1356"], stage="S_LEAD1")
handlers.ghl_opportunity_event("GN", ghl, od)
apt_n = creates()[-1][1]
pat_n = contacts_of()["CN"]["pat_num"]
handlers.od_appointment_event(apt_n, od, ghl)
assert ghl.opps["GN"]["pipelineStageId"] == "S_BOOKED" and ghl.opps["GN"]["monetaryValue"] == 0
od.break_appt(apt_n, "D9986", pat_n)
assert handlers.od_appointment_event(apt_n, od, ghl) in (None, "moved")
assert ghl.opps["GN"]["pipelineStageId"] == "S_NOSHOW", ghl.opps["GN"]["pipelineStageId"]
assert ghl.opps["GN"]["monetaryValue"] == 0 and ghl.opps["GN"]["status"] == "open"
print("--- 18b. the same event again changes nothing")
handlers.od_appointment_event(apt_n, od, ghl)
assert ghl.opps["GN"]["pipelineStageId"] == "S_NOSHOW"
print("--- 18c. the appointment is put back on the book at a new time -> card back to Appointment Booked")
od.appts[apt_n]["AptStatus"] = "Scheduled"; od.appts[apt_n]["AptDateTime"] = "2027-09-10 10:00:00"
handlers.od_appointment_event(apt_n, od, ghl)
assert ghl.opps["GN"]["pipelineStageId"] == "S_BOOKED", ghl.opps["GN"]["pipelineStageId"]
print("--- 18d. 'Cancelled' (D9987) goes to the No Show stage too; a break Open Dental hasn't labelled yet waits")
add_contact(ghl, "CO", "Omar", "Cancels", "o@x.com", "5550071", tagged=True)
ghl.new_card("GO", "CO", "2027-10-10 10:00", ["T1356"], stage="S_LEAD1")
handlers.ghl_opportunity_event("GO", ghl, od)
apt_o = creates()[-1][1]; pat_o = contacts_of()["CO"]["pat_num"]
handlers.od_appointment_event(apt_o, od, ghl)
od.break_appt(apt_o)                                   # broken, no label yet
assert handlers.od_appointment_event(apt_o, od, ghl) == "unknown"
assert ghl.opps["GO"]["pipelineStageId"] == "S_BOOKED"
od.chart.setdefault(pat_o, []).append({"ProcNum": 7001, "ProcCode": "D9987", "ProcDate": __import__("datetime").datetime.now().strftime("%Y-%m-%d")})
assert handlers.no_show_from_break(apt_o, od, ghl) == "cancelled"
assert ghl.opps["GO"]["pipelineStageId"] == "S_NOSHOW", "a Cancelled break also goes to the No Show stage"
print("--- 18e. the label shows up a moment later -> the one-off re-check moves the card")
add_contact(ghl, "CP", "Pia", "Late", "p@x.com", "5550072", tagged=True)
ghl.new_card("GP", "CP", "2027-10-11 10:00", ["T1356"], stage="S_LEAD1")
handlers.ghl_opportunity_event("GP", ghl, od)
apt_p = creates()[-1][1]; pat_p = contacts_of()["CP"]["pat_num"]
handlers.od_appointment_event(apt_p, od, ghl)
od.break_appt(apt_p)
assert handlers.od_appointment_event(apt_p, od, ghl) == "unknown"
od.break_appt(apt_p, "D9986", pat_p)
assert handlers.no_show_from_break(apt_p, od, ghl) == "moved"
assert ghl.opps["GP"]["pipelineStageId"] == "S_NOSHOW"
print("--- 18f. staff mark the booking No Show in the GHL calendar -> No Show stage")
add_contact(ghl, "CQ2", "Quin", "Gone", "q2@x.com", "5550073", tagged=True)
ghl.new_card("GQ", "CQ2", "2027-10-12 10:00", ["T1356"], stage="S_LEAD1")
handlers.ghl_opportunity_event("GQ", ghl, od)
apt_q = creates()[-1][1]
handlers.od_appointment_event(apt_q, od, ghl)
assert handlers.no_show_marked_in_ghl(apt_q, ghl) is True
assert ghl.opps["GQ"]["pipelineStageId"] == "S_NOSHOW"
print("--- 18g. they turn up late -> Treatment Started")
od.appts[apt_n].update(Confirmed=22, confirmed="Arrived")
ghl.opps["GN"]["pipelineStageId"] = "S_NOSHOW"
handlers.od_appointment_event(apt_n, od, ghl)
assert ghl.opps["GN"]["pipelineStageId"] == "S_TREAT" and ghl.opps["GN"]["monetaryValue"] == 55.0
print("--- 18h. an existing patient is never a no-show; a patient who already arrived isn't either")
od.appts[360] = {"AptNum": 360, "PatNum": 10, "AptDateTime": "2025-06-20 09:00:00", "AptStatus": "Scheduled", "IsNewPatient": "False"}
od.add_proc(360, "T1356")
handlers.od_appointment_event(360, od, ghl)
od.break_appt(360, "D9986", 10)
handlers.od_appointment_event(360, od, ghl)
assert ghl.opps["GA"]["pipelineStageId"] == "S_EXIST"
assert handlers.no_show_marked_in_ghl(apt_f1, ghl) is False and ghl.opps["GF"]["pipelineStageId"] == "S_TREAT"

print("--- 19. $100 visit then a $50 visit: the second arrival ADDS on top; Treatment Started never shows 0")
FEES["T9100"] = ("Crown", 100.0); FEES["T9050"] = ("Filling", 50.0)
LABEL.update({c: f"{c} {d} - ${f:.2f}" for c, (d, f) in FEES.items()})
add_contact(ghl, "CS", "Sam", "Stack", "s@x.com", "5550080", tagged=True)
ghl.new_card("GS", "CS", "2025-10-01 10:00", ["T9100"], stage="S_LEAD1")
handlers.ghl_opportunity_event("GS", ghl, od)
a1 = creates()[-1][1]
handlers.od_appointment_event(a1, od, ghl)
assert ghl.opps["GS"]["monetaryValue"] == 0 and ghl.opps["GS"]["pipelineStageId"] == "S_BOOKED"
od.appts[a1].update(Confirmed=22, confirmed="Arrived")
handlers.od_appointment_event(a1, od, ghl)
assert ghl.opps["GS"]["monetaryValue"] == 100.0 and ghl.opps["GS"]["pipelineStageId"] == "S_TREAT"
handlers.od_appointment_event(a1, od, ghl)   # same event again: nothing is added twice
assert ghl.opps["GS"]["monetaryValue"] == 100.0
ghl.set_card("GS", date="2027-11-01 10:00", codes=["T9050"])
handlers.ghl_opportunity_event("GS", ghl, od)
a2 = creates()[-1][1]
handlers.od_appointment_event(a2, od, ghl)   # booked, not arrived: value untouched, never reset to 0
assert ghl.opps["GS"]["monetaryValue"] == 100.0 and ghl.opps["GS"]["pipelineStageId"] == "S_TREAT"
od.appts[a2].update(Confirmed=22, confirmed="Arrived")
handlers.od_appointment_event(a2, od, ghl)
assert ghl.opps["GS"]["monetaryValue"] == 150.0, ghl.opps["GS"]["monetaryValue"]
handlers.od_appointment_event(a2, od, ghl)
assert ghl.opps["GS"]["monetaryValue"] == 150.0

print("--- 19b. a card holding a wrong/inflated value (a restart forgot what was counted) is corrected to the TOTAL of the arrived visits, never added to")
ghl.new_card("GT", "CS", None, [], stage="S_TREAT") if False else None
ghl.opps["GS"]["monetaryValue"] = 400.0     # staff / an older version had put 400 on the card
m_ = handlers.load_map(); m_[str(a2)].pop("counted_fee", None); m_[str(a2)]["arrived"] = False; handlers.save_map(m_)
handlers.od_appointment_event(a2, od, ghl)   # arrives (again, from the server's point of view)
assert ghl.opps["GS"]["monetaryValue"] == 150.0, ghl.opps["GS"]["monetaryValue"]
m_ = handlers.load_map(); m_[str(a2)].pop("counted_fee", None); m_[str(a2)]["arrived"] = False; handlers.save_map(m_)
handlers.od_appointment_event(a2, od, ghl)   # forgotten and counted again: still 150, not 200
assert ghl.opps["GS"]["monetaryValue"] == 150.0

print("--- 19c. an appointment with NO fee arrives -> card moves to Treatment Started, value stays what it was before")
FEES["T0000"] = ("No charge visit", 0.0); LABEL["T0000"] = "T0000 No charge visit - $0.00"
m_ = handlers.load_map(); m_[str(a2)]["datetime"] = m_[str(a2)]["ghl_dt"] = "2026-01-01 10:00:00"; handlers.save_map(m_)  # that visit is in the past
ghl.set_card("GS", date="2027-12-01 10:00", codes=["T0000"])
handlers.ghl_opportunity_event("GS", ghl, od)
a3 = creates()[-1][1]
handlers.od_appointment_event(a3, od, ghl)
od.appts[a3].update(Confirmed=22, confirmed="Arrived")
handlers.od_appointment_event(a3, od, ghl)
assert ghl.opps["GS"]["monetaryValue"] == 150.0 and ghl.opps["GS"]["pipelineStageId"] == "S_TREAT", ghl.opps["GS"]["monetaryValue"]

print("\n=== One appointment per slot / No Show without a label ===")
print("--- 20. the card's date arrives after a GHL calendar booking already made the appointment -> LINK, no twin")
def known_new_patient(cid, first, last, email, phone):
    p = od.create_patient(first, last, phone, email); od.calls.pop()
    c = handlers.load_contacts(); c[cid] = {"status": "new", "pat_num": p["PatNum"]}; handlers.save_contacts(c)
    return p["PatNum"]
add_contact(ghl, "CR", "Rae", "Twin", "r@x.com", "5550090", tagged=True)
pr = known_new_patient("CR", "Rae", "Twin", "r@x.com", "5550090")
od.appts[900] = {"AptNum": 900, "PatNum": pr, "AptDateTime": "2027-11-05 10:00:00", "AptStatus": "Scheduled", "IsNewPatient": "True"}
n = len(creates())
ghl.new_card("GR", "CR", "2027-11-05 10:00", ["T1356"], stage="S_LEAD1")
handlers.ghl_opportunity_event("GR", ghl, od)
assert len(creates()) == n, "must not book a second appointment"
assert handlers.load_map()["900"]["opp_id"] == "GR" and ghl.opps["GR"]["pipelineStageId"] == "S_BOOKED"
handlers.ghl_opportunity_event("GR", ghl, od)
assert len(creates()) == n

print("--- 20b. an overlapping appointment at another start time -> not booked a second time")
add_contact(ghl, "CT", "Tia", "Twice", "t@x.com", "5550091", tagged=True)
pt = known_new_patient("CT", "Tia", "Twice", "t@x.com", "5550091")
od.appts[901] = {"AptNum": 901, "PatNum": pt, "AptDateTime": "2027-11-06 10:00:00", "AptStatus": "Scheduled", "IsNewPatient": "True"}
ghl.new_card("GT2", "CT", "2027-11-06 10:30", ["T1356"], stage="S_LEAD1")
handlers.ghl_opportunity_event("GT2", ghl, od)
assert len(creates()) == n and "901" not in handlers.load_map()

print("--- 21. broken with NO Missed/Cancelled label: after its start time -> No Show (decided once, no timer)")
add_contact(ghl, "CU", "Una", "Unlabeled", "u@x.com", "5550092", tagged=True)
ghl.new_card("GU", "CU", "2025-06-12 10:00", ["T1356"], stage="S_LEAD1")
handlers.ghl_opportunity_event("GU", ghl, od)
apt_u = creates()[-1][1]; handlers.od_appointment_event(apt_u, od, ghl)
od.break_appt(apt_u)
assert handlers.od_appointment_event(apt_u, od, ghl) == "unknown"
assert handlers.no_show_from_break(apt_u, od, ghl) == "unknown" and ghl.opps["GU"]["pipelineStageId"] == "S_BOOKED"
assert handlers.no_show_from_break(apt_u, od, ghl, final=True) == "moved" and ghl.opps["GU"]["pipelineStageId"] == "S_NOSHOW"

print("--- 21b. broken with no label BEFORE its start time = a cancellation -> No Show stage as well")
add_contact(ghl, "CV", "Vic", "Early", "v@x.com", "5550093", tagged=True)
ghl.new_card("GV", "CV", "2027-12-12 10:00", ["T1356"], stage="S_LEAD1")
handlers.ghl_opportunity_event("GV", ghl, od)
apt_v = creates()[-1][1]; handlers.od_appointment_event(apt_v, od, ghl)
od.break_appt(apt_v); handlers.od_appointment_event(apt_v, od, ghl)
assert handlers.no_show_from_break(apt_v, od, ghl) == "unknown" and ghl.opps["GV"]["pipelineStageId"] == "S_BOOKED"
assert handlers.no_show_from_break(apt_v, od, ghl, final=True) == "moved" and ghl.opps["GV"]["pipelineStageId"] == "S_NOSHOW"

print("--- 21c. an appointment the sync itself broke (double booking) is never a no-show")
add_contact(ghl, "CW", "Wes", "Dup", "w@x.com", "5550094", tagged=True)
ghl.new_card("GW", "CW", "2025-06-13 10:00", ["T1356"], stage="S_LEAD1")
handlers.ghl_opportunity_event("GW", ghl, od)
apt_w = creates()[-1][1]; handlers.od_appointment_event(apt_w, od, ghl)
m_ = handlers.load_map(); m_[str(apt_w)]["overlap_broken"] = True; handlers.save_map(m_)
od.break_appt(apt_w); handlers.od_appointment_event(apt_w, od, ghl)
assert handlers.no_show_from_break(apt_w, od, ghl, final=True) == "cancelled" and ghl.opps["GW"]["pipelineStageId"] == "S_BOOKED"

print("--- 22. 'Showed' in the GHL calendar -> Open Dental Arrived, card to Treatment Started with the fee")
add_contact(ghl, "CY2", "Yan", "Showed", "y@x.com", "5550095", tagged=True)
ghl.new_card("GY", "CY2", "2025-07-01 10:00", ["T1356"], stage="S_LEAD1")
handlers.ghl_opportunity_event("GY", ghl, od)
apt_y = creates()[-1][1]; handlers.od_appointment_event(apt_y, od, ghl)
assert ghl.opps["GY"]["pipelineStageId"] == "S_BOOKED" and ghl.opps["GY"]["monetaryValue"] == 0
handlers.showed_marked_in_ghl(apt_y, od, ghl)
assert ("confirmed", apt_y, "Arrived") in od.calls
assert ghl.opps["GY"]["pipelineStageId"] == "S_TREAT" and ghl.opps["GY"]["monetaryValue"] == 55.0
handlers.showed_marked_in_ghl(apt_y, od, ghl); handlers.od_appointment_event(apt_y, od, ghl)   # Open Dental's echo
assert ghl.opps["GY"]["monetaryValue"] == 55.0, "never added twice"

print("\n--- birth date goes to Open Dental")
assert handlers._birthdate("2000-08-24T00:00:00.000Z") == "2000-08-24" and handlers._birthdate("08/24/2000") == "2000-08-24"
assert handlers._birthdate("") is None and handlers._birthdate(None) is None
n, st, cr = handlers._resolve_patient(od, "BD1", "Dob", "Test", "+14165550111", "dob@x.com", birthdate="2000-08-24T00:00:00.000Z")
assert cr and od.patients[n]["Birthdate"] == "2000-08-24"
od.patients[n]["Birthdate"] = "0001-01-01"           # created earlier without one: filled in on the next look
handlers._resolve_patient(od, "BD1", "Dob", "Test", "+14165550111", "dob@x.com", birthdate="2000-08-24")
assert od.patients[n]["Birthdate"] == "2000-08-24"
handlers._resolve_patient(od, "BD1", "Dob", "Test", "+14165550111", "dob@x.com", birthdate="1999-01-01")
assert od.patients[n]["Birthdate"] == "2000-08-24", "a date already there is never overwritten"

print("\n--- a contact taken over by another family member is not linked to the first one's chart")
a_num, st, cr = handlers._resolve_patient(od, "FAM1", "Allan", "Lewis", "+12266412000", "fam@x.com")
assert cr
b_num, st, cr = handlers._resolve_patient(od, "FAM1", "Janat", "Lewis", "+12266412000", "fam@x.com")   # same contact, renamed
assert cr and b_num != a_num and od.patients[b_num]["FName"] == "Janat", "a new patient, not Allan's chart"
assert handlers.load_contacts()["FAM1"]["pat_num"] == b_num

print("--- 31. the front desk fixes a linked patient's name in Open Dental -> GHL takes Open Dental's spelling")
add_contact(ghl, "CJ", "Jon", "Smithe", "jon.smithe@x.com", "5550888", tagged=True)
j_num, st, cr = handlers._resolve_patient(od, "CJ", "Jon", "Smithe", "5550888", "jon.smithe@x.com", ghl=ghl, tags=[])
assert cr and od.patients[j_num]["FName"] == "Jon"
od.patients[j_num]["FName"] = "John"                       # spelling fixed in Open Dental
# (a) the next booking comes from GHL first, while GHL still says "Jon": same patient, NOT a second one
n_pat = len(od.patients)
j2, st, cr = handlers._resolve_patient(od, "CJ", "Jon", "Smithe", "5550888", "jon.smithe@x.com", ghl=ghl, tags=[])
assert j2 == j_num and not cr and len(od.patients) == n_pat, "no duplicate patient"
assert ghl.contacts["CJ"]["firstName"] == "John", ghl.contacts["CJ"]
# (b) a new last name, picked up from an Open Dental appointment change
od.patients[j_num]["LName"] = "Kim"
assert handlers.follow_od_name(od, ghl, "CJ", j_num) and ghl.contacts["CJ"]["lastName"] == "Kim"
assert not handlers.follow_od_name(od, ghl, "CJ", j_num), "nothing to do the second time"
# (c) capitals only, even with no remembered name (linked before this version)
cc = handlers.load_contacts(); cc["CJ"].pop("name", None); handlers.save_contacts(cc)
ghl.contacts["CJ"].update(firstName="john", lastName="kim")
assert handlers.follow_od_name(od, ghl, "CJ", j_num) and ghl.contacts["CJ"]["firstName"] == "John"
# (d) a contact that now has SOMEONE ELSE's name (a family member took it over) is never renamed
ghl.contacts["CJ"].update(firstName="Mary", lastName="Kim")
assert not handlers.follow_od_name(od, ghl, "CJ", j_num) and ghl.contacts["CJ"]["firstName"] == "Mary"
m3, st, cr = handlers._resolve_patient(od, "CJ", "Mary", "Kim", "5550888", "jon.smithe@x.com", ghl=ghl, tags=[])
assert m3 != j_num and od.patients[j_num]["FName"] == "John", "Mary gets her own chart; John's is untouched"
# (f) end to end: an appointment change in Open Dental carries the new spelling to GHL
f_pat = handlers.load_contacts()["CF"]["pat_num"]
od.patients[f_pat]["FName"] = "Faye"
handlers.od_appointment_event(apt_f1, od, ghl)
assert ghl.contacts["CF"]["firstName"] == "Faye", ghl.contacts["CF"]
# (e) a contact linked to ANOTHER patient is never renamed after this one
assert not handlers.follow_od_name(od, ghl, "CJ", j_num)

print("--- 30. the server restarts and forgets everything (no disk), then a NEW patient's next visit arrives:")
print("        still a new patient (GHL's tag remembers), and the value is ALL arrived visits (Open Dental remembers)")
config.VALUE_MODE = "fees"
add_contact(ghl, "CRS", "Rae", "Restartson", "rae.restart@x.com", "5550777", tagged=True)
ghl.new_card("GRS", "CRS", "2027-10-01 10:00", ["T1356"], stage="S_LEAD1")
handlers.ghl_opportunity_event("GRS", ghl, od)
apt_r1 = creates()[-1][1]
handlers.od_appointment_event(apt_r1, od, ghl)
od.appts[apt_r1].update(Confirmed=22, confirmed="Arrived")
handlers.od_appointment_event(apt_r1, od, ghl)
assert ghl.opps["GRS"]["monetaryValue"] == 55.0 and ghl.opps["GRS"]["pipelineStageId"] == "S_TREAT", ghl.opps["GRS"]
assert "od new patient" in ghl.contacts["CRS"]["tags"], ghl.contacts["CRS"]["tags"]
def _wipe():   # what a deploy on a host without a disk does: every saved file is gone
    for f in (handlers.CONTACTS_FILE, handlers.MAP_FILE, config.STATE_FILE, rs.REVERSE_STATE_FILE):
        if os.path.exists(f): os.remove(f)
_wipe()
ghl.set_card("GRS", date="2027-11-01 10:00", codes=["T3541"])
handlers.ghl_opportunity_event("GRS", ghl, od)
apt_r2 = creates()[-1][1]
assert apt_r2 != apt_r1
handlers.od_appointment_event(apt_r2, od, ghl)
od.appts[apt_r2].update(Confirmed=22, confirmed="Arrived")
handlers.od_appointment_event(apt_r2, od, ghl)
assert handlers.load_contacts()["CRS"]["status"] == "new", handlers.load_contacts()["CRS"]
assert ghl.opps["GRS"]["monetaryValue"] == 127.0, ghl.opps["GRS"]["monetaryValue"]   # 55 + 72: the first visit isn't lost
handlers.od_appointment_event(apt_r2, od, ghl)
assert ghl.opps["GRS"]["monetaryValue"] == 127.0, "the same visit is never counted twice"
_wipe()   # and again: a second restart changes nothing
handlers.od_appointment_event(apt_r2, od, ghl)
assert ghl.opps["GRS"]["monetaryValue"] == 127.0, ghl.opps["GRS"]["monetaryValue"]
print("--- 30b. notes that wrongly say 'existing' (written while the server had forgotten) are corrected by the tag")
cc = handlers.load_contacts(); cc["CRS"]["status"] = "existing"; handlers.save_contacts(cc)
assert handlers.contact_status(ghl, "CRS") == "new" and handlers.load_contacts()["CRS"]["status"] == "new"
assert handlers._merge_status("existing", {"lead"}) == "new" and handlers._merge_status(None, {"lead"}) == "lead"
assert handlers._merge_status(None, set()) is None and handlers._merge_status("existing", {"existing"}) == "existing"

print("--- 31. a 'Planned' appointment (a treatment plan, no time yet) or a patient note gets no contact and no card")
_n_opps, _n_contacts = len(ghl.opps), len(handlers.load_contacts())
od.patients[901] = {"PatNum": 901, "FName": "Pia", "LName": "Planned", "WirelessPhone": "5559010", "Email": "p@x.com"}
for _n, _st in ((901, "Planned"), (902, "PtNote"), (903, "PtNoteCompleted")):
    od.appts[_n] = {"AptNum": _n, "PatNum": 901, "AptDateTime": "2027-03-01 00:00:00", "AptStatus": _st}
    handlers.od_appointment_event(_n, od, ghl)
assert len(ghl.opps) == _n_opps, "no card"
assert len(handlers.load_contacts()) == _n_contacts, "no contact"
assert not any(k in handlers.load_map() for k in ("901", "902", "903")), "not linked"
print("    ... once it is booked (Scheduled) it is handled as usual")
od.appts[901]["AptStatus"] = "Scheduled"; od.appts[901]["AptDateTime"] = "2027-03-01 10:00:00"
handlers.od_appointment_event(901, od, ghl)
assert "901" in handlers.load_map()

print("--- 32. GHL refuses a detail: only that one is left out, the contact is still made")
_real_upsert = ghl.upsert_contact
_tries = []
def _picky(first_name, last_name, phone, email, tags=None):
    _tries.append((phone, email))
    if email and "@" not in email:
        raise http_error(422, {"message": ["email must be an email"], "error": "Unprocessable Entity", "statusCode": 422})
    if phone == "000":
        raise http_error(400, {"message": "Invalid phone number"})
    return _real_upsert(first_name, last_name, phone, email, tags)
ghl.upsert_contact = _picky
od.patients[911] = {"PatNum": 911, "FName": "Ella", "LName": "Typo", "WirelessPhone": "(705)266-0171 ", "Email": "ella.typo.ca "}
od.appts[911] = {"AptNum": 911, "PatNum": 911, "AptDateTime": "2027-03-02 10:00:00", "AptStatus": "Scheduled"}
handlers.od_appointment_event(911, od, ghl)
_c = handlers.load_map()["911"]["contact_id"]
assert ghl.contacts[_c]["phone"] == "(705)266-0171" and ghl.contacts[_c]["email"] == "", ghl.contacts[_c]
assert _tries[0] == ("(705)266-0171", "ella.typo.ca"), "spaces are trimmed first"
print("    ... a phone GHL refuses: the email is kept")
od.patients[912] = {"PatNum": 912, "FName": "Finn", "LName": "Phone", "WirelessPhone": "000", "Email": "finn@x.com"}
od.appts[912] = {"AptNum": 912, "PatNum": 912, "AptDateTime": "2027-03-02 11:00:00", "AptStatus": "Scheduled"}
handlers.od_appointment_event(912, od, ghl)
_c = handlers.load_map()["912"]["contact_id"]
assert ghl.contacts[_c]["email"] == "finn@x.com" and ghl.contacts[_c]["phone"] == "", ghl.contacts[_c]
ghl.upsert_contact = _real_upsert

print("--- 33. CARDS_FOR_EXISTING_PATIENTS off: the clinic's own patient gets a contact but NO card")
config.CARDS_FOR_EXISTING_PATIENTS = False
_n_opps = len(ghl.opps)
od.patients[920] = {"PatNum": 920, "FName": "Walt", "LName": "Walkin", "WirelessPhone": "5559200", "Email": "walt@x.com"}
od.appts[920] = {"AptNum": 920, "PatNum": 920, "AptDateTime": "2027-04-01 10:00:00", "AptStatus": "Scheduled"}
od.add_proc(920, "T1356")
handlers.od_appointment_event(920, od, ghl)
assert len(ghl.opps) == _n_opps, "no card was made"
_walt = next(c for c, v in ghl.contacts.items() if v.get("lastName") == "Walkin")
assert handlers.load_contacts()[_walt]["status"] == "existing", handlers.load_contacts()[_walt]
assert "920" not in handlers.load_map(), "the appointment is not linked to a card"
print("    ... a NEW patient (a lead the clinic then booked) still gets one")
ghl.new_card("GW2", "CW2", stage="S_LEAD1")
add_contact(ghl, "CW2", "Lea", "Leadly", "lea@x.com", "5559300")
handlers.ghl_opportunity_event("GW2", ghl, od)
od.patients[921] = {"PatNum": 921, "FName": "Lea", "LName": "Leadly", "WirelessPhone": "5559300", "Email": "lea@x.com"}
od.appts[921] = {"AptNum": 921, "PatNum": 921, "AptDateTime": "2027-04-02 10:00:00", "AptStatus": "Scheduled"}
od.add_proc(921, "T1356")
handlers.od_appointment_event(921, od, ghl)
assert "921" in handlers.load_map(), "a lead the clinic booked is still linked to their card"

print("--- 34. when that walk-in patient later reaches GHL, the card goes to Existing Patient")
ghl.new_card("GW3", _walt, stage="S_LEAD1")
handlers.ghl_opportunity_event("GW3", ghl, od)
assert ghl.opps["GW3"]["pipelineStageId"] == "S_EXIST", ghl.opps["GW3"]["pipelineStageId"]
print("    ... and a card staff already moved on is left where it is")
ghl.opps["GW3"]["pipelineStageId"] = "S_TREAT"
handlers.ghl_opportunity_event("GW3", ghl, od)
assert ghl.opps["GW3"]["pipelineStageId"] == "S_TREAT"
config.CARDS_FOR_EXISTING_PATIENTS = True

print("--- 35. the card's Source is the PATIENT SOURCE (where the patient says they heard about the clinic)")
od.patients[930] = {"PatNum": 930, "FName": "Gia", "LName": "Google", "WirelessPhone": "5559400", "Email": "gia@x.com"}
od.appts[930] = {"AptNum": 930, "PatNum": 930, "AptDateTime": "2027-05-01 10:00:00", "AptStatus": "Scheduled"}
od.patient_source_of = lambda n: {930: "Google search, Instagram"}.get(int(n), "")
handlers.od_appointment_event(930, od, ghl)
_gia = handlers.load_map()["930"]["opp_id"]
assert ghl.opps[_gia]["source"] == "Google search, Instagram", ghl.opps[_gia]["source"]

print("    ... a patient the clinic never asked falls back to the name of their system")
od.patients[931] = {"PatNum": 931, "FName": "Una", "LName": "Unknown", "WirelessPhone": "5559401", "Email": "una@x.com"}
od.appts[931] = {"AptNum": 931, "PatNum": 931, "AptDateTime": "2027-05-02 10:00:00", "AptStatus": "Scheduled"}
handlers.od_appointment_event(931, od, ghl)
_una = handlers.load_map()["931"]["opp_id"]
assert ghl.opps[_una]["source"].endswith(" Sync"), ghl.opps[_una]["source"]

print("    ... a PMS that errors never stops the appointment syncing")
od.patient_source_of = lambda n: (_ for _ in ()).throw(RuntimeError("boom"))
od.patients[932] = {"PatNum": 932, "FName": "Bea", "LName": "Broken", "WirelessPhone": "5559402", "Email": "bea@x.com"}
od.appts[932] = {"AptNum": 932, "PatNum": 932, "AptDateTime": "2027-05-03 10:00:00", "AptStatus": "Scheduled"}
handlers.od_appointment_event(932, od, ghl)
assert "932" in handlers.load_map(), "the appointment still synced"
assert ghl.opps[handlers.load_map()["932"]["opp_id"]]["source"].endswith(" Sync")

print("    ... CARD_SOURCE_FROM_PMS off keeps the plain label")
config.CARD_SOURCE_FROM_PMS = False
od.patient_source_of = lambda n: "Instagram"
od.patients[933] = {"PatNum": 933, "FName": "Ora", "LName": "Offswitch", "WirelessPhone": "5559403", "Email": "ora@x.com"}
od.appts[933] = {"AptNum": 933, "PatNum": 933, "AptDateTime": "2027-05-04 10:00:00", "AptStatus": "Scheduled"}
handlers.od_appointment_event(933, od, ghl)
assert ghl.opps[handlers.load_map()["933"]["opp_id"]]["source"].endswith(" Sync")
config.CARD_SOURCE_FROM_PMS = True
del od.patient_source_of

print("--- 36. Oryx's patient source (its field is called 'referral') is read without the free text that holds names")
from pms.oryx.client import patient_source_text
assert patient_source_text({"referral": [{"name": "Google search"}]}) == "Google search"
assert patient_source_text({"referral": [{"name": "Google search"}, {"name": "Instagram"}]}) == "Google search, Instagram"
assert patient_source_text({"referral": [{"name": "Friend or family", "text": "Dr. Mindi"}]}) == "Friend or family"
assert patient_source_text({"referral": []}) == ""
assert patient_source_text({}) == ""
assert patient_source_text({"referral": None}) == ""
assert patient_source_text({"referral": {"name": "Instagram"}}) == "Instagram"
assert patient_source_text({"referral": [{"name": "Instagram"}, {"name": "Instagram"}]}) == "Instagram"

print("--- 37. the PATIENT SOURCE goes on the contact's Source too, never over a lead's own attribution")
od.patient_source_of = lambda n: {940: "Google search", 941: "Instagram"}.get(int(n), "")
od.patients[940] = {"PatNum": 940, "FName": "Cora", "LName": "Contact", "WirelessPhone": "5559500", "Email": "cora@x.com"}
od.appts[940] = {"AptNum": 940, "PatNum": 940, "AptDateTime": "2027-06-01 10:00:00", "AptStatus": "Scheduled"}
handlers.od_appointment_event(940, od, ghl)
_cora = handlers.load_map()["940"]["contact_id"]
assert ghl.contacts[_cora].get("source") == "Google search", ghl.contacts[_cora]
add_contact(ghl, "CL7", "Lia", "Lead", "lia@x.com", "5559501")
ghl.contacts["CL7"]["source"] = "Paid Search"                 # a lead GHL attributed itself
od.patients[941] = {"PatNum": 941, "FName": "Lia", "LName": "Lead", "WirelessPhone": "5559501", "Email": "lia@x.com"}
od.appts[941] = {"AptNum": 941, "PatNum": 941, "AptDateTime": "2027-06-02 10:00:00", "AptStatus": "Scheduled"}
handlers.od_appointment_event(941, od, ghl)
assert ghl.contacts["CL7"]["source"] == "Paid Search", "a lead's own source is kept"
n_src = len([c for c in ghl.calls if c[0] == "contact_source"])
handlers.od_appointment_event(940, od, ghl)
assert len([c for c in ghl.calls if c[0] == "contact_source"]) == n_src, "written once, not on every change"
del od.patient_source_of

print("--- 38. Open Dental: a DENTIST in its referral list is not a patient source")
import pms.opendental.client as odc
_od = odc.OpenDentalClient.__new__(odc.OpenDentalClient)
_od.base_url, _od.headers = "https://od", {}
odc.OpenDentalClient._source_names = None
class _R:
    def __init__(self, data): self.status_code, self._d = 200, data
    def json(self): return self._d
_real_get = odc.requests.get
odc.requests.get = lambda url, **kw: _R(
    [{"ReferralNum": 1, "RefType": 1}, {"ReferralNum": 2, "RefType": 1}, {"ReferralNum": 3, "RefType": 0}]
    if url.endswith("/referralattaches") else
    [{"ReferralNum": 1, "LName": "Google", "IsDoctor": False}, {"ReferralNum": 2, "LName": "Smith", "FName": "Dr. Ann",
      "IsDoctor": True}, {"ReferralNum": 3, "LName": "Ortho Clinic", "IsDoctor": False}])
assert _od.patient_source_of(5) == "Google", _od.patient_source_of(5)
odc.requests.get = _real_get

print("--- 39. a patient with NO phone and NO email gets no contact and no card (yet)")
_n_opps, _n_contacts = len(ghl.opps), len(ghl.contacts)
od.patients[950] = {"PatNum": 950, "FName": "Nia", "LName": "Nodetails", "WirelessPhone": "", "Email": ""}
od.appts[950] = {"AptNum": 950, "PatNum": 950, "AptDateTime": "2027-07-01 10:00:00", "AptStatus": "Scheduled"}
handlers.od_appointment_event(950, od, ghl)
assert len(ghl.opps) == _n_opps and len(ghl.contacts) == _n_contacts and "950" not in handlers.load_map()

print("--- 40. the clinic adds a phone later: the linked contact gets it, once")
_lc = handlers.load_map()["940"]["contact_id"]
ghl.contacts[_lc]["phone"] = ""
od.patients[940]["WirelessPhone"] = "5559599"
handlers.od_appointment_event(940, od, ghl)
assert ghl.contacts[_lc]["phone"] == "5559599", ghl.contacts[_lc]
n_fill = len([c for c in ghl.calls if c[0] == "fill"])
handlers.od_appointment_event(940, od, ghl)
assert len([c for c in ghl.calls if c[0] == "fill"]) == n_fill, "not looked at again for the same details"

print("--- 41. phone first: a website lead 'Patrice' IS the clinic's 'Patrice Yasser'; 'Mary Lee' is not 'John Lee'")
from ghl_client import GHLClient as _G
assert _G.same_person({"firstName": "Patrice", "lastName": ""}, "Patrice", "Yasser")
assert _G.same_person({"firstName": "asmisharma710", "email": "asmisharma710@gmail.com"}, "Asmi", "Sharma")
assert _G.same_person({"firstName": "Maria", "lastName": "Lopez"}, "Maria", "Garcia")
assert not _G.same_person({"firstName": "John", "lastName": "Lee"}, "Mary", "Lee")
assert _G.same_person({"firstName": "TORONTO", "lastName": "ON"}, "Mary", "Lee"), "a caller ID is no name"
assert _G.same_person({"firstName": "WIRELESS", "lastName": "CALLER"}, "Mary", "Lee")
assert _G.same_person({"firstName": "(437) 829-7976"}, "Mary", "Lee") and _G.same_person({"firstName": "-"}, "Mary", "Lee")

print("--- 43. LEAD_FIRST_IS_WIN: a GHL lead who is already a patient is a marketing win: Booked, then Treatment Started")
config.LEAD_FIRST_IS_WIN = True
config.VALUE_MODE = "payments"
add_contact(ghl, "CWIN", "Wendy", "Winner", "w@x.com", "5550990", tagged=False)
od.patients[990] = {"PatNum": 990, "FName": "Wendy", "LName": "Winner", "WirelessPhone": "5550990", "Email": "w@x.com"}
od.payments[990] = [{"PayNum": 9901, "PayAmt": "700.00", "PayDate": "2020-05-01"}]     # paid years before the lead
ghl.new_card("GWIN", "CWIN", stage="S_LEAD1")
handlers.ghl_opportunity_event("GWIN", ghl, od)
assert contacts_of()["CWIN"]["status"] == "new" and contacts_of()["CWIN"].get("lead_first")
assert ghl.opps["GWIN"]["pipelineStageId"] != "S_EXIST" and ghl.field("GWIN", "EID") in ([], None)
od.appts[990] = {"AptNum": 990, "PatNum": 990, "AptDateTime": "2027-08-01 10:00:00", "AptStatus": "Scheduled"}
handlers.od_appointment_event(990, od, ghl)
assert ghl.opps["GWIN"]["pipelineStageId"] == "S_BOOKED", ghl.opps["GWIN"]["pipelineStageId"]
handlers.check_all_payments(od, ghl)
assert ghl.opps["GWIN"]["monetaryValue"] == 0, "payments from before the lead aren't the win's"
od.payments[990].append({"PayNum": 9902, "PayAmt": "150.00", "PayDate": "2099-01-01"})
handlers.check_all_payments(od, ghl)
assert ghl.opps["GWIN"]["pipelineStageId"] == "S_TREAT" and ghl.opps["GWIN"]["monetaryValue"] == 150.0
config.LEAD_FIRST_IS_WIN = False

print("--- 44. a patient with no phone/email of their own is renamed in the practice system while registering:")
print("        the SAME contact is used (and renamed), never a second one")
add_contact(ghl, "CBARE", "Olivia", "Simon", "", "", tagged=False)
od.patients[440] = {"PatNum": 440, "FName": "Olivia", "LName": "Simon", "WirelessPhone": "", "Email": ""}
cc = handlers.load_contacts(); cc["CBARE"] = {"status": "existing", "pat_num": 440, "name": ["Olivia", "Simon"]}
handlers.save_contacts(cc)
od.patients[440]["LName"] = "Simeon"                              # the front desk fixes the spelling
od.appts[440] = {"AptNum": 440, "PatNum": 440, "AptDateTime": "2027-09-01 09:00:00", "AptStatus": "Scheduled"}
n_before = len(ghl.contacts)
handlers.od_appointment_event(440, od, ghl)
assert len(ghl.contacts) == n_before, "no second contact"
assert ghl.contacts["CBARE"]["lastName"] == "Simeon", ghl.contacts["CBARE"]
# a family member took the contact over (a third name): not reused
ghl.contacts["CBARE"].update(firstName="Liam", lastName="Simeon")
od.patients[440]["FName"] = "Olivia-Rose"
assert handlers._linked_contact(ghl, 440, "Olivia-Rose", "Simeon") is None

print("--- 45. a family member the contacts import made WITHOUT the shared phone / email books an appointment:")
print("        the import's contact is used (from its list), never a second contact or the family member's")
handlers.IMPORTED_CONTACTS_FILE = os.path.join(tmp, "oryx_contacts_done.json")
add_contact(ghl, "CFAM", "Bilal", "Dsouza", "fam@example.com", "4165550450")    # holds the family's email / phone
add_contact(ghl, "CIMP", "Prinson", "Dsouza", "", "", tagged=False)             # the import's, no details
with open(handlers.IMPORTED_CONTACTS_FILE, "w") as f:
    json.dump({"450": "CIMP"}, f)
od.patients[450] = {"PatNum": 450, "FName": "Prinson", "LName": "Dsouza", "WirelessPhone": "4165550450",
                    "Email": "fam@example.com"}
od.appts[450] = {"AptNum": 450, "PatNum": 450, "AptDateTime": "2027-11-26 09:30:00", "AptStatus": "Scheduled"}
n_before = len(ghl.contacts)
handlers.od_appointment_event(450, od, ghl)
assert len(ghl.contacts) == n_before, "no second contact"
assert any(o.get("contactId") == "CIMP" for o in ghl.opps.values()), "the card is on the import's contact"
assert not any(o.get("contactId") == "CFAM" for o in ghl.opps.values()), "not on the family member's"
assert str(handlers.load_contacts()["CIMP"].get("pat_num")) == "450"
assert handlers.load_contacts()["CIMP"].get("status") == "existing", "a direct patient, not a lead"
# the import's contact now carries another name (a family member took it over): not used
ghl.contacts["CIMP"].update(firstName="Ana")
assert handlers._imported_contact(ghl, 450, "Prinson", "Dsouza") is None
# deleted / merged away in GHL (GHL answers 400 "Contact not found"): not used, no crash
real_get = ghl.get_contact
def gone(cid):
    r = requests.Response(); r.status_code = 400; r._content = b'{"message":"Contact not found for id:CIMP"}'
    raise requests.HTTPError(response=r)
ghl.get_contact = gone
assert handlers._imported_contact(ghl, 450, "Prinson", "Dsouza") is None
ghl.get_contact = real_get
# another patient on the list -> nothing
assert handlers._imported_contact(ghl, 999, "X", "Y") is None

print("\nALL TESTS PASSED")
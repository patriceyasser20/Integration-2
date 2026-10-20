"""Offline check of the calendar sync (no network).  Run: python test_calendar.py"""
import os, tempfile
import requests
import config, handlers, calendar_sync as cs
config.GHL_STAGE_ID_NEW_APPOINTMENT = "S_BOOKED"
config.GHL_PIPELINE_ID = "P"
config.VALUE_MODE = "payments"

tmp = tempfile.mkdtemp()
cs.BLOCKS_FILE = os.path.join(tmp, "block_map.json")
handlers.CONTACTS_FILE = os.path.join(tmp, "contacts.json")
handlers.MAP_FILE = os.path.join(tmp, "apt_map.json")
config.GHL_STAGE_ID_TREATMENT_STARTED = "S_TREAT"
config.CALENDAR_MAP = [{"ghl_calendar_id": "CAL1", "op": 1, "prov": 1},
                       {"ghl_calendar_id": "CAL2", "op": 2, "prov": 2}]
config.GHL_TIMEZONE = ""
config.GHL_TIMEZONE_OFFSET = "+03:00"


def http404():
    r = requests.Response(); r.status_code = 404
    return requests.HTTPError(response=r)


class OD:
    def __init__(self):
        self.appts, self.calls, self.n = {}, [], 100
        self.patients = [{"PatNum": 10, "FName": "Ann", "LName": "Existing", "Email": "a@x.com", "WirelessPhone": "1"}]
    def get_appointments(self, date_start=None, date_end=None, offset=0):
        return [a for a in self.appts.values() if date_start <= a["AptDateTime"][:10] <= date_end]
    def get_appointment(self, n):
        if n not in self.appts: raise http404()
        return self.appts[n]
    def get_patient(self, n): return {"FName": "Ann", "LName": "Existing"}
    def get_procedures_for_appointment(self, n): return [{"ProcCode": "T1356", "descript": "Exam"}]
    def find_patient_by_phone_or_email(self, phone=None, email=None, first_name=None, last_name=None):
        for p in self.patients:
            if p["Email"] == email and (p["FName"], p["LName"]) == (first_name, last_name): return p
    def create_patient(self, first, last, phone, email):
        self.n += 1
        p = {"PatNum": 500 + self.n, "FName": first, "LName": last, "Email": email, "WirelessPhone": phone}
        self.patients.append(p); self.calls.append(("patient", p["PatNum"])); return p
    def create_appointment(self, pat_num, apt_datetime, prov_num, op, is_new_patient=None, pattern=None):
        self.n += 1
        self.appts[self.n] = {"AptNum": self.n, "PatNum": pat_num, "AptDateTime": apt_datetime, "Op": op,
                              "Pattern": pattern, "AptStatus": "Scheduled"}
        self.calls.append(("create", self.n, apt_datetime, op, pattern)); return {"AptNum": self.n}
    def attach_procedure(self, *a, **k): self.calls.append(("proc", a[1], a[2]))
    def update_appointment(self, n, dt, pattern=None):
        self.calls.append(("move", n, dt) if not pattern else ("resize", n, dt, pattern))
        self.appts[n]["AptDateTime"] = dt
        if pattern: self.appts[n]["Pattern"] = pattern
    def break_appointment(self, n, send_to_unscheduled_list=None):
        self.calls.append(("break", n)); self.appts[n]["AptStatus"] = "Broken"


class GHL:
    def __init__(self):
        self.blocks, self.events, self.calls, self.k, self.titles = {}, {}, [], 0, {}
        self.opps = {}
        self.contacts = {"CX": {"firstName": "Ann", "lastName": "Existing", "email": "a@x.com", "phone": "1"},
                         "CY": {"firstName": "Lee", "lastName": "Lead", "email": "l@x.com", "phone": "2"}}
    def create_block_slot(self, cal, s, e, title="x", user_id=None):
        self.k += 1; self.blocks[f"B{self.k}"] = (cal, s, e); self.titles[f"B{self.k}"] = title; self.calls.append(("block", cal, s, e)); return {"id": f"B{self.k}"}
    def update_block_slot(self, bid, cal, s, e, title="x", user_id=None): self.blocks[bid] = (cal, s, e); self.calls.append(("reblock", bid, s, e))
    def delete_calendar_event(self, bid): self.blocks.pop(bid, None); self.calls.append(("unblock", bid))
    def update_calendar_appointment_time(self, eid, cal, s, e, user_id=None):
        self.events[eid]["startTime"], self.events[eid]["endTime"] = s, e; self.calls.append(("gtime", eid, s, e))
    def get_calendar_events(self, cal, s, e):
        return [{"id": k, **v} for k, v in self.events.items() if v.get("calendarId") == cal]
    def get_calendar_appointment(self, eid):
        if eid not in self.events: raise http404()
        return self.events[eid]
    def set_calendar_appointment_status(self, eid, st): self.events[eid]["appointmentStatus"] = st; self.calls.append(("status", eid, st))
    def get_contact(self, cid): return self.contacts[cid]
    def add_contact_tags(self, cid, tags): self.calls.append(("tag", cid, tags))
    # --- pipeline / opportunity pieces used by the stage move
    opps = None
    def get_pipeline_stage_ids(self, pid): return ["S_LEAD1", "S_LEAD2", "S_LEAD3", "S_BOOKED", "S_TREAT"]
    def get_custom_field_ids(self, model):
        return {"procedures": "PID", "appointment_date_time": "FID"} if model == "opportunity" else {"procedures": "CPID"}
    def ensure_dropdown_options(self, fid, labels): return []
    def search_opportunities_by_contact(self, cid, pipeline_id=None):
        return [o for o in (self.opps or {}).values() if o["contactId"] == cid]
    def get_opportunity(self, oid): return self.opps[oid]
    def update_opportunity(self, oid, name=None, monetary_value=None, custom_fields=None, stage_id=None):
        o = self.opps[oid]
        if stage_id: o["pipelineStageId"] = stage_id
        if monetary_value is not None: o["monetaryValue"] = monetary_value
        self.calls.append(("upd", oid, monetary_value, stage_id, custom_fields))
    def create_opportunity(self, contact_id, name, monetary_value=0, source=None, custom_fields=None, stage_id=None):
        oid = f"N{len(self.opps) + 1}"
        self.opps[oid] = {"id": oid, "contactId": contact_id, "pipelineStageId": "S_BOOKED", "monetaryValue": monetary_value, "customFields": []}
        self.calls.append(("newcard", oid, monetary_value, custom_fields)); return {"opportunity": {"id": oid}}


def ev(cid, cal, start, end, status="confirmed"):
    return {"contactId": cid, "calendarId": cal, "startTime": start, "endTime": end, "appointmentStatus": status, "title": "Visit"}


od, ghl = OD(), GHL()

print("--- 1. Open Dental appointment -> blocked slot on the right calendar")
od.appts[1] = {"AptNum": 1, "PatNum": 10, "AptDateTime": "2027-01-10 09:00:00", "Op": 1, "Pattern": "X" * 12, "AptStatus": "Scheduled"}
cs.od_block_event(1, od, ghl)
assert ghl.calls[-1] == ("block", "CAL1", "2027-01-10T09:00:00+03:00", "2027-01-10T10:00:00+03:00"), ghl.calls[-1]
n = len(ghl.calls); cs.od_block_event(1, od, ghl); assert len(ghl.calls) == n, "unchanged -> no call"

assert any(c[0] == "block" for c in ghl.calls)
title = list(ghl.titles.values())[-1]
assert title == "Busy (Open Dental) | Ann Existing | T1356 Exam", title

print("--- 2. moved in Open Dental -> block moves; cancelled -> block removed")
od.appts[1]["AptDateTime"] = "2027-01-10 11:00:00"
cs.od_block_event(1, od, ghl)
assert ghl.calls[-1][0] == "reblock" and ghl.calls[-1][2] == "2027-01-10T11:00:00+03:00"
od.appts[1]["AptStatus"] = "Broken"
cs.od_block_event(1, od, ghl)
assert ghl.calls[-1][0] == "unblock" and not ghl.blocks

print("--- 3. GHL booking by an existing patient -> Open Dental appointment (right chair, right length)")
ghl.events["E1"] = ev("CX", "CAL2", "2027-02-01T09:30:00+03:00", "2027-02-01T10:15:00+03:00")
cs.ghl_appointment_event("E1", ghl, od)
c = [x for x in od.calls if x[0] == "create"][-1]
assert c[2:] == ("2027-02-01 09:30:00", 2, "X" * 9), c
apt = c[1]
cs.od_block_event(apt, od, ghl)  # Open Dental echo
assert not [x for x in ghl.calls if x[0] == "block" and x[1] == "CAL2"], "must not block its own booking"
n = len(od.calls); cs.ghl_appointment_event("E1", ghl, od); assert len(od.calls) == n, "same event again -> nothing"

print("--- 4. clash with an Open Dental appointment -> GHL booking cancelled, nothing booked")
ghl.events["E2"] = ev("CX", "CAL2", "2027-02-01T10:00:00+03:00", "2027-02-01T10:30:00+03:00")
n = len([x for x in od.calls if x[0] == "create"])
cs.ghl_appointment_event("E2", ghl, od)
assert ghl.calls[-1] == ("status", "E2", "cancelled") and len([x for x in od.calls if x[0] == "create"]) == n

print("--- 5. other chair at the same time is fine")
ghl.events["E3"] = ev("CX", "CAL1", "2027-02-01T10:00:00+03:00", "2027-02-01T10:30:00+03:00")
cs.ghl_appointment_event("E3", ghl, od)
assert [x for x in od.calls if x[0] == "create"][-1][3] == 1

print("--- 6. not in Open Dental -> patient CREATED, then the appointment; card made at Appointment Booked with $0")
ghl.events["E4"] = ev("CY", "CAL1", "2027-03-01T09:00:00+03:00", "2027-03-01T10:00:00+03:00")
n = len([x for x in od.calls if x[0] == "create"])
cs.ghl_appointment_event("E4", ghl, od)
assert [x for x in od.calls if x[0] == "patient"], "patient must be created"
assert len([x for x in od.calls if x[0] == "create"]) == n + 1
assert not [c for c in ghl.calls if c[0] == "tag"], "no 'Not in Open Dental' tag any more"
nc = [c for c in ghl.calls if c[0] == "newcard"][-1]
assert nc[2] == 0, "no value from fees"
assert handlers.load_contacts()["CY"]["status"] == "new"
for k in [k for k, o in ghl.opps.items() if o["contactId"] == "CY"]: ghl.opps.pop(k)

print("--- 7. moved in GHL -> Open Dental appointment moves; moved onto a taken time -> cancelled")
ghl.events["E1"] = ev("CX", "CAL2", "2027-02-01T14:00:00+03:00", "2027-02-01T14:45:00+03:00")
cs.ghl_appointment_event("E1", ghl, od)
assert od.calls[-1] == ("move", apt, "2027-02-01 14:00:00")

print("--- 8. cancelled in GHL -> appointment broken")
ghl.events["E1"]["appointmentStatus"] = "cancelled"
cs.ghl_appointment_event("E1", ghl, od)
assert od.calls[-1] == ("break", apt)

print("--- 8b. calendar with ghl_user_id -> block is made for the team member")
config.CALENDAR_MAP[1]["ghl_user_id"] = "U2"
seen = []
orig = ghl.create_block_slot
ghl.create_block_slot = lambda cal, s, e, title="x", user_id=None: (seen.append(user_id), orig(cal, s, e, title))[1]
od.appts[8] = {"AptNum": 8, "PatNum": 10, "AptDateTime": "2027-04-02 09:00:00", "Op": 2, "Pattern": "X" * 6, "AptStatus": "Scheduled"}
cs.od_block_event(8, od, ghl)
assert seen == ["U2"], seen
ghl.create_block_slot = orig

print("--- 8c. appointment booked from GHL (opportunity path) -> no blocked slot")
handlers.MAP_FILE = os.path.join(tmp, "apt_map.json")
handlers._save(handlers.MAP_FILE, {"9": {"opp_id": "O", "origin": "ghl"}})
od.appts[9] = {"AptNum": 9, "PatNum": 10, "AptDateTime": "2027-04-03 09:00:00", "Op": 1, "Pattern": "X" * 6, "AptStatus": "Scheduled"}
n = len(ghl.calls); cs.od_block_event(9, od, ghl); assert len(ghl.calls) == n, "must not block GHL-origin appointments"

print("--- 9. our own blocked slot echoing back from GHL is ignored")
od.appts[7] = {"AptNum": 7, "PatNum": 10, "AptDateTime": "2027-04-01 09:00:00", "Op": 1, "Pattern": "X" * 6, "AptStatus": "Scheduled"}
cs.od_block_event(7, od, ghl)
bid = [k for k in ghl.blocks][-1]
ghl.events[bid] = {"calendarId": "CAL1", "startTime": "x", "endTime": "y", "title": "Busy (Open Dental)"}
n = len(od.calls); cs.ghl_appointment_event(bid, ghl, od); assert len(od.calls) == n
print("--- 10. existing patient books on the calendar with procedures -> card moves to Appointment Booked")
handlers.CONTACTS_FILE = os.path.join(tmp, "contacts.json")
handlers._FIELD_IDS = {"opportunity": {"procedures": "PID", "appointment_date_time": "FID"}, "contact": {"procedures": "CPID"}}
ghl.opps["LEAD1"] = {"id": "LEAD1", "contactId": "CX", "pipelineStageId": "S_LEAD2", "monetaryValue": 0, "customFields": []}
ghl.contacts["CX"]["customFields"] = [{"id": "CPID", "value": ["T1356 Exam - $55.00", "T3541 Prophy, Adult - $72.00"]}]
ghl.events["E10"] = ev("CX", "CAL1", "2027-05-03T09:00:00+03:00", "2027-05-03T09:30:00+03:00")
cs.ghl_appointment_event("E10", ghl, od)
procs = [c[2] for c in od.calls if c[0] == "proc"][-2:]
assert procs == ["T1356", "T3541"], procs
assert ghl.opps["LEAD1"]["pipelineStageId"] == "S_LEAD2", "existing patient stays in their column"
assert ghl.opps["LEAD1"]["monetaryValue"] == 0, "no value added"
assert handlers.load_contacts()["CX"]["status"] == "existing"

print("--- 11. a new patient's card already at Treatment Started is not moved back")
ghl.opps["LEAD2"] = {"id": "LEAD2", "contactId": "CY", "pipelineStageId": "S_TREAT", "monetaryValue": 90.0, "customFields": []}
ghl.events["E11"] = ev("CY", "CAL1", "2027-05-04T09:00:00+03:00", "2027-05-04T09:30:00+03:00")
cs.ghl_appointment_event("E11", ghl, od)
assert ghl.opps["LEAD2"]["pipelineStageId"] == "S_TREAT" and ghl.opps["LEAD2"]["monetaryValue"] == 90.0

print("--- 12. lead (known, not in Open Dental) books with procedures -> new patient, card to Appointment Booked, value untouched")
ghl.contacts["CZ"] = {"firstName": "Zed", "lastName": "Lead", "email": "z@x.com", "phone": "3", "customFields": [{"id": "CPID", "value": ["T1356 Exam - $55.00", "T3541 Prophy, Adult - $72.00"]}]}
ghl.opps["LEAD3"] = {"id": "LEAD3", "contactId": "CZ", "pipelineStageId": "S_LEAD1", "monetaryValue": 0, "customFields": []}
handlers.save_contacts({**handlers.load_contacts(), "CZ": {"status": "lead", "pat_num": None}})
ghl.events["E12"] = ev("CZ", "CAL1", "2027-06-01T09:00:00+03:00", "2027-06-01T09:30:00+03:00")
cs.ghl_appointment_event("E12", ghl, od)
assert ghl.opps["LEAD3"]["pipelineStageId"] == "S_BOOKED" and ghl.opps["LEAD3"]["monetaryValue"] == 0
assert handlers.load_contacts()["CZ"]["status"] == "new"
upd = [c for c in ghl.calls if c[0] == "upd" and c[1] == "LEAD3"][-1]
assert {f["id"]: f["field_value"] for f in upd[4]}["PID"] == ["T1356 Exam - $55.00", "T3541 Prophy, Adult - $72.00"]

print("--- 13. fees mode: procedures chosen at booking -> total goes to the card Value")
config.VALUE_MODE = "fees"
ghl.contacts["CW"] = {"firstName": "Wes", "lastName": "Fees", "email": "w@x.com", "phone": "4", "customFields": []}
ghl.opps["LEAD4"] = {"id": "LEAD4", "contactId": "CW", "pipelineStageId": "S_LEAD1", "monetaryValue": 0,
                     "customFields": [{"id": "PID", "fieldValueArray": ["T1356 Exam - $55.00", "T3541 Prophy, Adult - $72.00"]}]}
handlers.save_contacts({**handlers.load_contacts(), "CW": {"status": "lead", "pat_num": None}})
ghl.events["E13"] = ev("CW", "CAL1", "2027-07-01T09:00:00+03:00", "2027-07-01T09:30:00+03:00")
cs.ghl_appointment_event("E13", ghl, od)   # procedures read from the card (not the contact)
assert [c[2] for c in od.calls if c[0] == "proc"][-2:] == ["T1356", "T3541"]
assert ghl.opps["LEAD4"]["monetaryValue"] == 127.0 and ghl.opps["LEAD4"]["pipelineStageId"] == "S_BOOKED"

print("--- 14. a GHL booking the server never saw (it was off) is booked by the catch-up, once")
ghl.contacts["CQ"] = {"firstName": "Quinn", "lastName": "Missed", "email": "q@x.com", "phone": "5", "customFields": []}
ghl.events["E14"] = ev("CQ", "CAL2", "2027-09-01T09:00:00+03:00", "2027-09-01T09:30:00+03:00")
n = len([x for x in od.calls if x[0] == "create"])
cs.catch_up_ghl(od, ghl)
assert len([x for x in od.calls if x[0] == "create"]) == n + 1, "missed booking must be created in Open Dental"
cs.catch_up_ghl(od, ghl)
assert len([x for x in od.calls if x[0] == "create"]) == n + 1, "and only once"

print("--- 15. resized in GHL -> Open Dental appointment gets the new length")
ghl.events["E14"] = ev("CQ", "CAL2", "2027-09-01T09:00:00+03:00", "2027-09-01T10:00:00+03:00")
cs.ghl_appointment_event("E14", ghl, od)
rz = od.calls[-1]
assert rz[0] == "resize" and rz[3] == "X" * 12, rz

print("--- 16. moved / lengthened in Open Dental -> the GHL booking follows, and its echo does nothing")
apt14 = rz[1]
od.appts[apt14]["AptDateTime"] = "2027-09-01 11:00:00"; od.appts[apt14]["Pattern"] = "X" * 9
cs.od_block_event(apt14, od, ghl)
g = ghl.calls[-1]
assert g == ("gtime", "E14", "2027-09-01T11:00:00+03:00", "2027-09-01T11:45:00+03:00"), g
n = len(od.calls); cs.ghl_appointment_event("E14", ghl, od); assert len(od.calls) == n, "echo must not touch Open Dental"
n = len(ghl.calls); cs.od_block_event(apt14, od, ghl); assert len(ghl.calls) == n

print("\nALL CALENDAR TESTS PASSED")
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
config.GHL_STAGE_ID_NO_SHOW = "S_NOSHOW"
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
    chart = {}
    def get_patient_procedures(self, pat): return list(self.chart.get(pat, []))
    def get_patient(self, n): return next((p for p in self.patients if p.get("PatNum") == n), {"FName": "Ann", "LName": "Existing"})
    def get_procedures_for_appointment(self, n): return [{"ProcCode": "T1356", "descript": "Exam"}]
    def find_patient_by_phone_or_email(self, phone=None, email=None, first_name=None, last_name=None):
        for p in self.patients:
            if p["Email"] == email and (p["FName"], p["LName"]) == (first_name, last_name): return p
    def create_patient(self, first, last, phone, email, birthdate=None, gender=None):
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
    def break_appointment(self, n, send_to_unscheduled_list=None, break_type=None):
        self.calls.append(("break", n)); self.appts[n]["AptStatus"] = "Broken"
        self.__dict__.setdefault("breaks", []).append((n, send_to_unscheduled_list, break_type))
    def set_confirmed(self, n, name):
        self.__dict__.setdefault("confirmed_set", []).append((n, name))


class GHL:
    def __init__(self):
        self.blocks, self.events, self.calls, self.k, self.titles = {}, {}, [], 0, {}
        self.opps = {}
        self.contacts = {"CX": {"firstName": "Ann", "lastName": "Existing", "email": "a@x.com", "phone": "1"},
                         "CY": {"firstName": "Lee", "lastName": "Lead", "email": "l@x.com", "phone": "2"}}
    def create_block_slot(self, cal, s, e, title="x", user_id=None):
        self.k += 1; self.blocks[f"B{self.k}"] = (cal, s, e); self.titles[f"B{self.k}"] = title; self.calls.append(("block", cal, s, e)); return {"id": f"B{self.k}"}
    def update_block_slot(self, bid, cal, s, e, title="x", user_id=None): self.blocks[bid] = (cal, s, e); self.calls.append(("reblock", bid, s, e))
    def delete_calendar_event(self, bid):
        if bid in self.events: self.events.pop(bid); self.calls.append(("delete_event", bid))
        self.blocks.pop(bid, None); self.calls.append(("unblock", bid))
    def update_calendar_appointment_time(self, eid, cal, s, e, user_id=None):
        self.events[eid]["startTime"], self.events[eid]["endTime"] = s, e; self.events[eid]["calendarId"] = cal
        self.calls.append(("gtime", eid, s, e))
    def get_calendar_events(self, cal, s, e, user_id=None):
        return [{"id": k, **v} for k, v in self.events.items() if v.get("calendarId") == cal]
    def get_blocked_slots(self, cal, s, e, user_id=None):
        # like GHL: blocked slots are listed here and NOT by get_calendar_events
        return [{"id": k, "calendarId": c, "title": self.titles.get(k, "x"), "startTime": st, "endTime": en}
                for k, (c, st, en) in self.blocks.items() if c == cal]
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
    def search_opportunities_by_contact(self, cid, pipeline_id=None, status=None):
        return [o for o in (self.opps or {}).values() if o["contactId"] == cid]
    def get_opportunity(self, oid): return self.opps[oid]
    def update_opportunity(self, oid, name=None, monetary_value=None, custom_fields=None, stage_id=None,
                           pipeline_id=None, source=None):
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
assert title == "Busy (Open Dental) - Operatory 1 | Ann Existing | T1356 Exam", title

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

print("--- 5. other chair at the same time is fine for ANOTHER patient")
od.patients.append({"PatNum": 11, "FName": "Bob", "LName": "Other", "Email": "b@x.com", "WirelessPhone": "9"})
ghl.contacts["CB"] = {"firstName": "Bob", "lastName": "Other", "email": "b@x.com", "phone": "9"}
ghl.events["E3"] = ev("CB", "CAL1", "2027-02-01T10:00:00+03:00", "2027-02-01T10:30:00+03:00")
cs.ghl_appointment_event("E3", ghl, od)
assert [x for x in od.calls if x[0] == "create"][-1][3] == 1

print("--- 5b. the SAME patient in another chair at the same time -> refused (cancelled), nothing booked")
ghl.events["E3b"] = ev("CX", "CAL1", "2027-02-01T10:00:00+03:00", "2027-02-01T10:30:00+03:00")
n = len([x for x in od.calls if x[0] == "create"])
cs.ghl_appointment_event("E3b", ghl, od)
assert ghl.calls[-1] == ("status", "E3b", "cancelled") and len([x for x in od.calls if x[0] == "create"]) == n

print("--- 6. not in Open Dental -> patient CREATED, then the appointment; card made at Appointment Booked with $0")
ghl.events["E4"] = ev("CY", "CAL1", "2027-03-01T09:00:00+03:00", "2027-03-01T10:00:00+03:00")
n = len([x for x in od.calls if x[0] == "create"])
cs.ghl_appointment_event("E4", ghl, od)
assert [x for x in od.calls if x[0] == "patient"], "patient must be created"
assert len([x for x in od.calls if x[0] == "create"]) == n + 1
assert not [c for c in ghl.calls if c[0] == "tag" and "Not in Open Dental" in str(c)], "no 'Not in Open Dental' tag any more"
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

print("--- 13. fees mode: procedures chosen at booking -> card moves to Appointment Booked, Value stays $0")
config.VALUE_MODE = "fees"
ghl.contacts["CW"] = {"firstName": "Wes", "lastName": "Fees", "email": "w@x.com", "phone": "4", "customFields": []}
ghl.opps["LEAD4"] = {"id": "LEAD4", "contactId": "CW", "pipelineStageId": "S_LEAD1", "monetaryValue": 0,
                     "customFields": [{"id": "PID", "fieldValueArray": ["T1356 Exam - $55.00", "T3541 Prophy, Adult - $72.00"]}]}
handlers.save_contacts({**handlers.load_contacts(), "CW": {"status": "lead", "pat_num": None}})
ghl.events["E13"] = ev("CW", "CAL1", "2027-07-01T09:00:00+03:00", "2027-07-01T09:30:00+03:00")
cs.ghl_appointment_event("E13", ghl, od)   # procedures read from the card (not the contact)
assert [c[2] for c in od.calls if c[0] == "proc"][-2:] == ["T1356", "T3541"]
assert ghl.opps["LEAD4"]["monetaryValue"] == 0 and ghl.opps["LEAD4"]["pipelineStageId"] == "S_BOOKED"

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

print("--- 17. appointment deleted in Open Dental while the server was off -> catch-up DELETES the GHL booking")
del od.appts[apt14]
cs.catch_up_ghl(od, ghl)
assert "E14" not in cs._state()["ghl"], "booking must be unlinked"
assert ("delete_event", "E14") in ghl.calls and "E14" not in ghl.events, "removed from the GHL calendar, not left struck-through"
assert ("status", "E14", "cancelled") not in ghl.calls

print("--- 18. staff mark a GHL booking No Show -> the Open Dental appointment is crossed out (Missed, stays on the schedule)")
ghl.events["E13"]["appointmentStatus"] = "noshow"
n = len([c for c in od.calls if c[0] == "break"])
apt13 = cs._state()["ghl"]["E13"]["apt_num"]
cs.ghl_appointment_event("E13", ghl, od)
assert od.breaks[-1] == (apt13, False, "Missed"), od.breaks[-1]
cs.ghl_appointment_event("E13", ghl, od)
assert len([c for c in od.calls if c[0] == "break"]) == n + 1, "only once"
cs.od_block_event(apt13, od, ghl)   # Open Dental's echo of the break changes nothing
assert len([c for c in od.calls if c[0] == "break"]) == n + 1 and ("status", "E13", "cancelled") not in ghl.calls

print("--- 18b. the break Open Dental echoes is not mistaken for a new Missed/Cancelled")
handlers.save_map({**handlers.load_map(), str(apt13): {**handlers.load_map().get(str(apt13), {"opp_id": "OPPX", "contact_id": "CX", "pat_num": 10}), "sync_break": "missed", "cancelled": True}})
assert handlers.no_show_from_break(apt13, od, ghl, final=True) == "cancelled"
assert ("status", "E13", "cancelled") not in ghl.calls

print("--- 18c. staff mark a booking Showed in GHL -> Open Dental Arrived, card to Treatment Started")
ghl.events["E18c"] = ev("CX", "CAL2", "2028-03-01T09:00:00+03:00", "2028-03-01T09:30:00+03:00")
cs.ghl_appointment_event("E18c", ghl, od)
a18 = cs._state()["ghl"]["E18c"]["apt_num"]
ghl.events["E18c"]["appointmentStatus"] = "showed"
cs.ghl_appointment_event("E18c", ghl, od)
assert (a18, "Arrived") in od.confirmed_set
k = len(od.confirmed_set); cs.ghl_appointment_event("E18c", ghl, od); assert len(od.confirmed_set) == k, "only once"

print("--- 18d. Confirmed / Unconfirmed in GHL follow to Open Dental; a Cancelled booking is broken as Cancelled")
ghl.events["E18d"] = ev("CX", "CAL2", "2028-03-02T09:00:00+03:00", "2028-03-02T09:30:00+03:00")
cs.ghl_appointment_event("E18d", ghl, od)
a18d = cs._state()["ghl"]["E18d"]["apt_num"]
ghl.events["E18d"]["appointmentStatus"] = "new"          # GHL's "Unconfirmed"
cs.ghl_appointment_event("E18d", ghl, od)
assert (a18d, "Unconfirmed") in od.confirmed_set
ghl.events["E18d"]["appointmentStatus"] = "cancelled"
cs.ghl_appointment_event("E18d", ghl, od)
assert od.breaks[-1] == (a18d, None, "Cancelled"), od.breaks[-1]

print("--- 19. never two appointments in one slot: a newcomer on a taken chair yields (Unscheduled List)")
od.appts[701] = {"AptNum": 701, "PatNum": 10, "AptDateTime": "2028-06-01 09:00:00", "Op": 1, "Pattern": "X" * 12, "AptStatus": "Scheduled"}
assert cs.od_overlap_guard(701, od, ghl) is False
cs.od_block_event(701, od, ghl)
od.appts[702] = {"AptNum": 702, "PatNum": 11, "AptDateTime": "2028-06-01 09:30:00", "Op": 1, "Pattern": "X" * 6, "AptStatus": "Scheduled"}
assert cs.od_overlap_guard(702, od, ghl) is True
assert ("break", 702) in od.calls and od.appts[701]["AptStatus"] == "Scheduled"
assert cs.od_overlap_guard(702, od, ghl) is False, "already handled"
od.appts[704] = {"AptNum": 704, "PatNum": 11, "AptDateTime": "2028-06-01 10:00:00", "Op": 1, "Pattern": "X" * 6, "AptStatus": "Scheduled"}
assert cs.od_overlap_guard(704, od, ghl) is False, "back-to-back is fine"

print("--- 19b. the SAME patient in another chair at the same time yields too")
od.appts[703] = {"AptNum": 703, "PatNum": 10, "AptDateTime": "2028-06-01 09:15:00", "Op": 2, "Pattern": "X" * 6, "AptStatus": "Scheduled"}
assert cs.od_overlap_guard(703, od, ghl) is True and ("break", 703) in od.calls

print("--- 19c. the guard can be switched off")
config.PREVENT_DOUBLE_BOOKING = False
od.appts[705] = {"AptNum": 705, "PatNum": 11, "AptDateTime": "2028-06-01 09:00:00", "Op": 1, "Pattern": "X" * 6, "AptStatus": "Scheduled"}
assert cs.od_overlap_guard(705, od, ghl) is False
config.PREVENT_DOUBLE_BOOKING = True

print("--- 20. the appointment already exists in Open Dental (staff made it / a retry): the GHL booking LINKS to it, no twin")
od.appts[710] = {"AptNum": 710, "PatNum": 11, "AptDateTime": "2027-07-01 09:00:00", "Op": 2, "Pattern": "X" * 6, "AptStatus": "Scheduled"}
cs.od_block_event(710, od, ghl)
assert "710" in cs._state()["od"]
ghl.events["E20"] = ev("CB", "CAL2", "2027-07-01T09:00:00+03:00", "2027-07-01T09:30:00+03:00")
n = len([x for x in od.calls if x[0] == "create"]); k = len(ghl.calls)
cs.ghl_appointment_event("E20", ghl, od)
assert len([x for x in od.calls if x[0] == "create"]) == n, "no second appointment"
assert cs._state()["ghl"]["E20"]["apt_num"] == 710 and "710" not in cs._state()["od"]
assert not [c for c in ghl.calls[k:] if c[0] == "status"], "the booking is NOT cancelled"
k = len(ghl.calls); cs.ghl_appointment_event("E20", ghl, od); assert len(ghl.calls) == k and len([x for x in od.calls if x[0] == "create"]) == n

print("--- 20b. the same patient already has an overlapping (not identical) appointment -> booking refused")
ghl.events["E20b"] = ev("CB", "CAL1", "2027-07-01T09:10:00+03:00", "2027-07-01T09:40:00+03:00")
cs.ghl_appointment_event("E20b", ghl, od)
assert ghl.calls[-1] == ("status", "E20b", "cancelled") and len([x for x in od.calls if x[0] == "create"]) == n

print("--- 21. identical copies are removed, a unique unknown slot is NOT (until a complete catch-up), past slots never")
from datetime import datetime as _d21, timedelta as _td21
_fut = _d21.now() + _td21(days=5); _fut = _fut.replace(hour=9, minute=0, second=0, microsecond=0)
_iso21 = lambda d: cs._iso(d)
real = cs._state()["od"]["701"]["block_id"]
ghl.events[real] = {"calendarId": "CAL1", "title": "Busy (Open Dental) | real", "startTime": _iso21(_fut), "endTime": _iso21(_fut + _td21(hours=1))}
for _id in ("COPY1", "COPY2"):     # two copies of one slot nobody owns: one stays
    ghl.events[_id] = {"calendarId": "CAL1", "title": "Busy (Open Dental) | twin", "startTime": _iso21(_fut + _td21(hours=2)), "endTime": _iso21(_fut + _td21(hours=3))}
ghl.events["COPYREAL"] = {"calendarId": "CAL1", "title": "Busy (Open Dental) | real", "startTime": _iso21(_fut), "endTime": _iso21(_fut + _td21(hours=1))}   # a copy of the owned one
ghl.events["LONE"] = {"calendarId": "CAL1", "title": "Busy (Open Dental) | lone", "startTime": _iso21(_fut + _td21(hours=4)), "endTime": _iso21(_fut + _td21(hours=5))}
_past = _d21.now() - _td21(days=2)
ghl.events["PAST1"] = {"calendarId": "CAL1", "title": "Busy (Open Dental) | old", "startTime": _iso21(_past), "endTime": _iso21(_past + _td21(hours=1))}
ghl.events["PAST2"] = {"calendarId": "CAL1", "title": "Busy (Open Dental) | old", "startTime": _iso21(_past), "endTime": _iso21(_past + _td21(hours=1))}
cs.catch_up_ghl(od, ghl)
_gone = {c[1] for c in ghl.calls if c[0] == "unblock"}
assert "COPYREAL" in _gone and real not in _gone, "the copy of an owned slot goes, the owned one stays"
assert ("COPY1" in _gone) != ("COPY2" in _gone), "of two unowned twins exactly one stays"
assert "LONE" not in _gone, "a slot with no copy is left alone by the ordinary check"
assert "PAST1" not in _gone and "PAST2" not in _gone, "slots that are over are never touched"
cs.remove_orphan_blocks(ghl)
assert ("unblock", "LONE") in ghl.calls, "after a complete catch-up the leftover is removed"
assert ("unblock", "PAST1") not in ghl.calls

print("--- 22. the browser refresh endpoint changes when the calendar changes")
import webhook_server as ws
ws.WEBHOOK_SECRET = "s3"
ws.calendar_sync.BLOCKS_FILE = cs.BLOCKS_FILE
c = ws.app.test_client()
assert c.get("/calendar-version?secret=nope").status_code == 401
v1 = c.get("/calendar-version?secret=s3").get_json()["v"]
od.appts[720] = {"AptNum": 720, "PatNum": 10, "AptDateTime": "2027-08-01 09:00:00", "Op": 1, "Pattern": "X" * 6, "AptStatus": "Scheduled"}
cs.od_block_event(720, od, ghl)
v2 = c.get("/calendar-version?secret=s3").get_json()["v"]
assert v1 != v2

print("--- 23. marked Missed in Open Dental -> the GHL calendar booking shows No Show (and only once)")
import datetime as _d
handlers.save_contacts({**handlers.load_contacts(), "CB": {"status": "existing", "pat_num": 11}})
m_ = handlers.load_map(); m_["710"] = {"opp_id": "OPPX", "contact_id": "CB", "pat_num": 11, "cancelled": True,
                                       "origin": "od", "datetime": "2027-07-01 09:00:00"}; handlers.save_map(m_)
od.appts[710]["AptStatus"] = "Broken"
od.chart[11] = [{"ProcNum": 5001, "ProcCode": "D9986", "ProcDate": _d.datetime.now().strftime("%Y-%m-%d")}]
handlers.no_show_from_break(710, od, ghl)
assert ("status", "E20", "noshow") in ghl.calls and cs._state()["ghl"]["E20"].get("noshow")
k = len(ghl.calls); handlers.no_show_from_break(710, od, ghl); assert len(ghl.calls) == k
cs.od_block_event(710, od, ghl)           # the broken appointment's own event changes nothing more
assert len(ghl.calls) == k

print("--- 23b. a Cancelled break cancels the GHL booking (and does not show No Show)")
ghl.events["E23"] = ev("CB", "CAL2", "2027-07-02T09:00:00+03:00", "2027-07-02T09:30:00+03:00")
cs.ghl_appointment_event("E23", ghl, od)
a23 = cs._state()["ghl"]["E23"]["apt_num"]
m_ = handlers.load_map(); m_[str(a23)] = {"opp_id": "OPPX", "contact_id": "CB", "pat_num": 11, "cancelled": True,
                                           "origin": "od", "datetime": "2027-07-02 09:00:00"}; handlers.save_map(m_)
od.appts[a23]["AptStatus"] = "Broken"
od.chart[11].append({"ProcNum": 5002, "ProcCode": "D9987", "ProcDate": _d.datetime.now().strftime("%Y-%m-%d")})
handlers.no_show_from_break(a23, od, ghl)
assert ("status", "E23", "noshow") not in ghl.calls
assert ("status", "E23", "cancelled") in ghl.calls and "E23" not in cs._state()["ghl"]
k = len(od.calls); cs.ghl_appointment_event("E23", ghl, od)
assert len(od.calls) == k, "the cancel echoing back must not touch Open Dental again"

print("--- 23c. the missed appointment is put back on the book -> booking is confirmed again")
od.appts[710]["AptStatus"] = "Scheduled"
cs.od_block_event(710, od, ghl)
assert ("status", "E20", "confirmed") in ghl.calls and not cs._state()["ghl"]["E20"].get("noshow")

print("--- 24. a booking already missed before this version gets its No Show status at the next catch-up")
ghl.events["E24"] = ev("CB", "CAL2", "2027-07-03T09:00:00+03:00", "2027-07-03T09:30:00+03:00")
cs.ghl_appointment_event("E24", ghl, od)
a24 = cs._state()["ghl"]["E24"]["apt_num"]
m_ = handlers.load_map(); m_[str(a24)] = {"opp_id": "OPPX", "contact_id": "CB", "pat_num": 11, "noshow": True, "datetime": "2027-07-03 09:00:00"}; handlers.save_map(m_)
od.appts[a24]["AptStatus"] = "Broken"
cs.catch_up_ghl(od, ghl)
assert ("status", "E24", "noshow") in ghl.calls
k = len(ghl.calls); cs.catch_up_ghl(od, ghl); assert not [x for x in ghl.calls[k:] if x == ("status", "E24", "noshow")]

print("--- 25. broken with no label BEFORE its start time -> counted as a cancellation, GHL booking cancelled")
ghl.events["E25"] = ev("CB", "CAL2", "2028-02-04T09:00:00+03:00", "2028-02-04T09:30:00+03:00")
cs.ghl_appointment_event("E25", ghl, od)
a25 = cs._state()["ghl"]["E25"]["apt_num"]
m_ = handlers.load_map(); m_[str(a25)] = {"opp_id": "OPPX", "contact_id": "CB", "pat_num": 11, "cancelled": True,
                                           "origin": "od", "datetime": "2028-02-04 09:00:00"}; handlers.save_map(m_)
od.appts[a25]["AptStatus"] = "Broken"
handlers.no_show_from_break(a25, od, ghl)                 # first look: label may still be coming
assert ("status", "E25", "cancelled") not in ghl.calls
handlers.no_show_from_break(a25, od, ghl, final=True)     # the one-off re-check
assert ("status", "E25", "cancelled") in ghl.calls and "E25" not in cs._state()["ghl"]

print("--- 26. cancelled in the GHL calendar -> the new patient's card goes to No Show / Missed Appt")
ghl.contacts["CN2"] = {"firstName": "Nia", "lastName": "Newbie", "email": "n2@x.com", "phone": "77", "customFields": []}
ghl.events["E26"] = ev("CN2", "CAL2", "2028-04-01T09:00:00+03:00", "2028-04-01T09:30:00+03:00")
cs.ghl_appointment_event("E26", ghl, od)
a26 = cs._state()["ghl"]["E26"]["apt_num"]
opp26 = [o for o in ghl.opps.values() if o["contactId"] == "CN2"][0]
assert opp26["pipelineStageId"] == "S_BOOKED"
m_ = handlers.load_map(); m_[str(a26)] = {"opp_id": opp26["id"], "contact_id": "CN2", "pat_num": handlers.load_contacts()["CN2"]["pat_num"],
                                          "origin": "od", "datetime": "2028-04-01 09:00:00"}; handlers.save_map(m_)
ghl.events["E26"]["appointmentStatus"] = "cancelled"
cs.ghl_appointment_event("E26", ghl, od)
assert opp26["pipelineStageId"] == "S_NOSHOW", opp26["pipelineStageId"]
assert od.breaks[-1] == (a26, None, "Cancelled")

print("--- 26b. a booking the SYNC cancels (slot taken) does not touch any card")
before = {k: o["pipelineStageId"] for k, o in ghl.opps.items()}
ghl.events["E26b"] = ev("CN2", "CAL2", "2027-07-01T09:10:00+03:00", "2027-07-01T09:20:00+03:00")  # chair already taken (appointment 710)
cs.ghl_appointment_event("E26b", ghl, od)
assert {k: o["pipelineStageId"] for k, o in ghl.opps.items()} == before

print("--- 27. a double booking that was already there is resolved by the sweep: the later one yields")
od.appts[801] = {"AptNum": 801, "PatNum": 10, "AptDateTime": "2028-09-01 09:00:00", "Op": 1, "Pattern": "X" * 12, "AptStatus": "Scheduled"}
od.appts[802] = {"AptNum": 802, "PatNum": 11, "AptDateTime": "2028-09-01 09:30:00", "Op": 1, "Pattern": "X" * 6, "AptStatus": "Scheduled"}
od.appts[803] = {"AptNum": 803, "PatNum": 10, "AptDateTime": "2028-09-01 09:10:00", "Op": 2, "Pattern": "X" * 6, "AptStatus": "Scheduled"}   # same patient as 801, other chair
od.appts[804] = {"AptNum": 804, "PatNum": 11, "AptDateTime": "2028-09-01 11:00:00", "Op": 1, "Pattern": "X" * 6, "AptStatus": "Scheduled"}   # fine
od.appts[805] = {"AptNum": 805, "PatNum": 10, "AptDateTime": "2020-01-01 09:00:00", "Op": 1, "Pattern": "X" * 12, "AptStatus": "Scheduled"}   # long past
od.appts[806] = {"AptNum": 806, "PatNum": 11, "AptDateTime": "2020-01-01 09:30:00", "Op": 1, "Pattern": "X" * 6, "AptStatus": "Scheduled"}    # long past, overlaps 805
for n in (801, 802, 803, 804): cs.od_block_event(n, od, ghl)
_r = cs.overlap_sweep(od, ghl, days=3000); assert _r >= 2  # (an overlap left by an earlier test, 705, is also resolved)
assert od.appts[801]["AptStatus"] == "Scheduled" and od.appts[804]["AptStatus"] == "Scheduled"
assert od.appts[802]["AptStatus"] == "Broken" and od.appts[803]["AptStatus"] == "Broken"
assert od.appts[805]["AptStatus"] == "Scheduled" and od.appts[806]["AptStatus"] == "Scheduled", "history is left alone"
assert "802" not in cs._state()["od"] and "803" not in cs._state()["od"] and "801" in cs._state()["od"]
k = len(od.calls); assert cs.overlap_sweep(od, ghl, days=3000) == 0 and len(od.calls) == k, "second run changes nothing"

print("--- 28. a wiped list / two servers at once never leave a duplicate blocked slot")
from datetime import datetime as _dt
od.appts[810] = {"AptNum": 810, "PatNum": 10, "AptDateTime": "2028-10-02 09:00:00", "Op": 1, "Pattern": "X" * 12, "AptStatus": "Scheduled"}
_start, _end = cs._od_span(od.appts[810])
_title = cs._block_title(810, od.appts[810], od)
for _id in ("D1", "D2"):   # two slots another server (or an earlier run) already made for this very appointment
    ghl.events[_id] = {"calendarId": "CAL1", "title": _title, "startTime": cs._iso(_start), "endTime": cs._iso(_end)}
_before = [c for c in ghl.calls if c[0] == "block"]
cs.od_block_event(810, od, ghl)
assert [c for c in ghl.calls if c[0] == "block"] == _before, "no new slot was made"
assert cs._state()["od"]["810"]["block_id"] == "D1" and "D2" not in ghl.events and "D1" in ghl.events, "one kept, the copy removed"
cs.od_block_event(810, od, ghl)
assert [c for c in ghl.calls if c[0] == "block"] == _before, "a second look changes nothing"
# a slot owned by ANOTHER appointment (two appointments at the same time) is never taken over
od.appts[811] = dict(od.appts[810], AptNum=811, PatNum=10)
cs.od_block_event(811, od, ghl)
assert cs._state()["od"]["811"]["block_id"] != "D1", "811 got its own slot"
# the slot was deleted in GHL (clean-up) -> the next change makes it again instead of failing
_gone = cs._state()["od"]["810"]["block_id"]
_orig = ghl.update_block_slot
def _missing(bid, *a, **k):
    if bid == _gone: raise http404()
    return _orig(bid, *a, **k)
ghl.update_block_slot = _missing
ghl.events.pop(_gone, None)
od.appts[810]["AptDateTime"] = "2028-10-02 10:00:00"
cs.od_block_event(810, od, ghl)
assert cs._state()["od"]["810"]["block_id"] != _gone, "made a fresh slot after the 404"
ghl.update_block_slot = _orig

print("--- 29. blocked slots (listed only by get_blocked_slots) survive a wiped list without a duplicate")
od.appts[820] = {"AptNum": 820, "PatNum": 10, "AptDateTime": "2028-11-02 13:00:00", "Op": 1, "Pattern": "X" * 6, "AptStatus": "Scheduled"}
cs.od_block_event(820, od, ghl)
_id820 = cs._state()["od"]["820"]["block_id"]
_n = len(ghl.blocks)
_saved = cs._state(); _saved["od"].pop("820")      # the free plan restarted: the list forgot appointment 820
cs._save(cs.BLOCKS_FILE, _saved)
cs.od_block_event(820, od, ghl)
assert len(ghl.blocks) == _n, "no second slot"
assert cs._state()["od"]["820"]["block_id"] == _id820, "the existing slot was taken back"
# and a copy made by another server in the meantime is cleaned up by the dedupe script's finder too
ghl.blocks["ZZ"] = ghl.blocks[_id820]; ghl.titles["ZZ"] = ghl.titles[_id820]
import sys as _sys20; _sys20.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "tools"))   # the script is tools/dedupe_blocks.py
import dedupe_blocks as _dd
_d = _dd.find_extras(ghl, days_back=3000, days_ahead=3000)
assert any(x[0] == "ZZ" and x[4] == "duplicate" for x in _d), _d
ghl.delete_calendar_event("ZZ")

print("--- 30. an Open Dental appointment that IS a GHL booking never gets a grey slot next to it (lost list)")
od.appts[830] = {"AptNum": 830, "PatNum": 10, "AptDateTime": "2028-12-02 09:00:00", "Op": 1, "Pattern": "X" * 12, "AptStatus": "Scheduled"}
_s, _e = cs._od_span(od.appts[830])
ghl.events["EV830"] = {"calendarId": "CAL1", "contactId": "CX", "title": "Exam", "startTime": cs._iso(_s), "endTime": cs._iso(_e),
                       "appointmentStatus": "confirmed"}
_nb = len(ghl.blocks)
cs.od_block_event(830, od, ghl)
assert len(ghl.blocks) == _nb, "no grey slot next to the booking"
assert cs._state()["ghl"]["EV830"]["apt_num"] == 830, "the booking is linked to the appointment again"
# a booking of ANOTHER patient at the same time does not count as this appointment
od.appts[831] = {"AptNum": 831, "PatNum": 10, "AptDateTime": "2028-12-02 11:00:00", "Op": 1, "Pattern": "X" * 12, "AptStatus": "Scheduled"}
_s2, _e2 = cs._od_span(od.appts[831])
ghl.events["EV831"] = {"calendarId": "CAL1", "contactId": "CY", "title": "Exam", "startTime": cs._iso(_s2), "endTime": cs._iso(_e2),
                       "appointmentStatus": "confirmed"}
cs.od_block_event(831, od, ghl)
assert len(ghl.blocks) == _nb + 1 and "831" in cs._state()["od"] and "EV831" not in cs._state()["ghl"]
# the clean-up script finds a grey slot lying on a booking of the same patient, and leaves the other alone
ghl.blocks["SH"] = ("CAL1", cs._iso(_s), cs._iso(_e)); ghl.titles["SH"] = "Busy (Open Dental) | Ann Existing | T1356 Exam"
_x = _dd.find_extras(ghl, days_back=3000, days_ahead=3000)
assert any(r[0] == "SH" and "booking" in r[4] for r in _x), _x
assert not any(r[0] == cs._state()["od"]["831"]["block_id"] for r in _x), "a slot of a different patient stays"
ghl.delete_calendar_event("SH")

print("--- 31. a GHL-booked appointment MOVED in Open Dental after the list was lost: the booking follows, no grey slot")
od.appts[900] = {"AptNum": 900, "PatNum": 10, "AptDateTime": "2029-01-02 15:00:00", "Op": 1, "Pattern": "X" * 4, "AptStatus": "Scheduled"}
_s3, _e3 = _dt(2029, 1, 2, 15, 10), _dt(2029, 1, 2, 15, 30)         # the booking still shows the OLD time (20 min)
ghl.events["EV900"] = {"calendarId": "CAL1", "contactId": "CX", "title": "Cosmetic Consultation", "startTime": cs._iso(_s3),
                       "endTime": cs._iso(_e3), "appointmentStatus": "confirmed"}
_nb = len(ghl.blocks)
cs.od_block_event(900, od, ghl)
assert len(ghl.blocks) == _nb, "no grey slot next to its own booking"
assert cs._state()["ghl"]["EV900"]["apt_num"] == 900
assert any(c[0] == "gtime" and c[1] == "EV900" for c in ghl.calls), "the booking was moved to the new time"
assert cs._local(ghl.events["EV900"]["startTime"]) == _dt(2029, 1, 2, 15, 0)
# two equally good candidates (or another length) -> not guessed: a normal grey slot
od.appts[901] = {"AptNum": 901, "PatNum": 10, "AptDateTime": "2029-01-03 15:00:00", "Op": 1, "Pattern": "X" * 4, "AptStatus": "Scheduled"}
for _id, _h in (("EV901a", 9), ("EV901b", 11)):
    ghl.events[_id] = {"calendarId": "CAL1", "contactId": "CX", "title": "Exam", "startTime": cs._iso(_dt(2029, 1, 3, _h, 0)),
                       "endTime": cs._iso(_dt(2029, 1, 3, _h, 20)), "appointmentStatus": "confirmed"}
cs.od_block_event(901, od, ghl)
assert "901" in cs._state()["od"] and not any(v.get("apt_num") == 901 for v in cs._state()["ghl"].values())
od.appts[902] = {"AptNum": 902, "PatNum": 10, "AptDateTime": "2029-01-04 15:00:00", "Op": 1, "Pattern": "X" * 4, "AptStatus": "Scheduled"}
ghl.events["EV902"] = {"calendarId": "CAL1", "contactId": "CX", "title": "Exam", "startTime": cs._iso(_dt(2029, 1, 4, 9, 0)),
                       "endTime": cs._iso(_dt(2029, 1, 4, 10, 0)), "appointmentStatus": "confirmed"}   # 60 min, not 20
cs.od_block_event(902, od, ghl)
assert "902" in cs._state()["od"], "a different length is not the same booking"

print("--- 32. a GHL-booked appointment moved to ANOTHER chair in Open Dental -> the booking moves to that calendar")
od.appts[950] = {"AptNum": 950, "PatNum": 10, "AptDateTime": "2029-02-02 10:00:00", "Op": 1, "Pattern": "X" * 4, "AptStatus": "Scheduled"}
ghl.events["EV950"] = {"calendarId": "CAL1", "contactId": "CX", "title": "Exam", "startTime": cs._iso(_dt(2029, 2, 2, 10, 0)),
                       "endTime": cs._iso(_dt(2029, 2, 2, 10, 20)), "appointmentStatus": "confirmed"}
_st950 = cs._state()
_st950["ghl"]["EV950"] = {"apt_num": 950, "calendar_id": "CAL1", "start": cs._fmt(_dt(2029, 2, 2, 10, 0)),
                               "end": cs._fmt(_dt(2029, 2, 2, 10, 20)), "status": "confirmed"}
cs._save(cs.BLOCKS_FILE, _st950)
od.appts[950]["Op"] = 2
cs.od_block_event(950, od, ghl)
assert ghl.events["EV950"]["calendarId"] == "CAL2", ghl.events["EV950"]
assert cs._state()["ghl"]["EV950"]["calendar_id"] == "CAL2"
n = len(ghl.calls); cs.od_block_event(950, od, ghl); assert len(ghl.calls) == n, "no second move"
n = len(od.calls); cs.ghl_appointment_event("EV950", ghl, od); assert len(od.calls) == n, "echo must not touch Open Dental"

print("--- 33. restart forgot the link and the contact: the booking's OWN appointment (same chair, start, name) is linked, not cancelled")
ghl.contacts["CZ"] = {"firstName": "Zed", "lastName": "Newname", "email": "zed@x.com", "phone": "9"}
od.patients.append({"PatNum": 77, "FName": "Zed", "LName": "Newname", "Email": "", "WirelessPhone": "5"})
od.appts[960] = {"AptNum": 960, "PatNum": 77, "AptDateTime": "2029-03-03 09:00:00", "Op": 1, "Pattern": "X" * 6, "AptStatus": "Scheduled"}
ghl.events["E33"] = ev("CZ", "CAL1", "2029-03-03T09:00:00+03:00", "2029-03-03T09:30:00+03:00")
n = len([x for x in od.calls if x[0] == "create"]); k = len(ghl.calls)
cs.ghl_appointment_event("E33", ghl, od)
assert cs._state()["ghl"]["E33"]["apt_num"] == 960, cs._state()["ghl"].get("E33")
assert len([x for x in od.calls if x[0] == "create"]) == n and not [c for c in ghl.calls[k:] if c[0] == "status"]
od.appts[961] = {"AptNum": 961, "PatNum": 77, "AptDateTime": "2029-03-04 09:00:00", "Op": 1, "Pattern": "X" * 6, "AptStatus": "Scheduled"}
ghl.contacts["CW"] = {"firstName": "Other", "lastName": "Person", "email": "o@x.com", "phone": "8"}
ghl.events["E33b"] = ev("CW", "CAL1", "2029-03-04T09:00:00+03:00", "2029-03-04T09:30:00+03:00")
cs.ghl_appointment_event("E33b", ghl, od)
assert ghl.calls[-1] == ("status", "E33b", "cancelled"), "a different person on a taken chair is still refused"

print("--- 34. the blocked slot names the chair: CALENDAR_MAP name, else Open Dental's name, else the number; can be switched off")
cs._op_names.clear()
class _ODops(OD):
    def get_operatories(self): return [{"OperatoryNum": 1, "OpName": "Operatory 1"}, {"OperatoryNum": 2, "OpName": "Hygiene Op 1"}]
_o = _ODops(); _o.appts = od.appts; _o.patients = od.patients
assert cs._block_title(1, {"Op": 2, "PatNum": 10}, _o).startswith("Busy (Open Dental) - Hygiene Op 1 | "), cs._block_title(1, {"Op": 2, "PatNum": 10}, _o)
config.CALENDAR_MAP[0]["name"] = "Chair A"
assert cs._block_title(1, {"Op": 1, "PatNum": 10}, _o).startswith("Busy (Open Dental) - Chair A | ")
config.CALENDAR_MAP[0].pop("name")
_t = cs._block_title(1, {"Op": 1, "PatNum": 10}, _o)
assert _t.split("|")[1].strip() == "Ann Existing" and _t.startswith(cs.BLOCK_TITLE), "patient stays in the 2nd part (dedupe reads it)"
config.BLOCK_DETAIL = "minimal"; assert cs._block_title(1, {"Op": 2}, _o) == "Busy (Open Dental) - Hygiene Op 1"
assert cs._block_title(1, {"Op": "Hygiene 1"}, _o) == "Busy (Open Dental) - Hygiene 1", "a chair NAME (Oryx) is used as it is"
config.BLOCK_SHOW_OPERATORY = False; assert cs._block_title(1, {"Op": 2}, _o) == "Busy (Open Dental)"
config.BLOCK_DETAIL = "full"; config.BLOCK_SHOW_OPERATORY = True
# an existing slot with the old title is renamed in place (no second slot)
od.appts[970] = {"AptNum": 970, "PatNum": 10, "AptDateTime": "2029-04-04 09:00:00", "Op": 1, "Pattern": "X" * 6, "AptStatus": "Scheduled"}
config.BLOCK_SHOW_OPERATORY = False; cs.od_block_event(970, od, ghl); config.BLOCK_SHOW_OPERATORY = True
_nb = len(ghl.blocks); cs.od_block_event(970, od, ghl)
assert len(ghl.blocks) == _nb and ghl.calls[-1][0] == "reblock", ghl.calls[-1]

print("--- 35. moved in Open Dental while the server had lost its notes -> the old slot MOVES, no second one")
od.appts[980] = {"AptNum": 980, "PatNum": 10, "AptDateTime": "2029-05-05 16:10:00", "Op": 1, "Pattern": "X" * 6, "AptStatus": "Scheduled"}
cs.od_block_event(980, od, ghl)
_b980 = cs._state()["od"]["980"]["block_id"]
_st = cs._state(); _st["od"] = {k: v for k, v in _st["od"].items() if k != "980"}; cs._save(cs.BLOCKS_FILE, _st)   # notes lost
od.appts[980]["AptDateTime"] = "2029-05-05 16:30:00"                                   # moved 20 minutes later
_nblocks = len([c for c in ghl.calls if c[0] == "block"])
cs.od_block_event(980, od, ghl)
assert len([c for c in ghl.calls if c[0] == "block"]) == _nblocks, "no second slot"
assert cs._state()["od"]["980"]["block_id"] == _b980 and cs._local(ghl.blocks[_b980][1]) == _dt(2029, 5, 5, 16, 30), ghl.blocks[_b980]
# another patient's unclaimed slot that day is never taken
ghl.k += 1; ghl.blocks["LEE"] = ("CAL1", cs._iso(_dt(2029, 5, 5, 10, 0)), cs._iso(_dt(2029, 5, 5, 10, 30)))
ghl.titles["LEE"] = "Busy (Open Dental) - Operatory 1 | Lee Lead | T1356 Exam"
od.appts[981] = {"AptNum": 981, "PatNum": 10, "AptDateTime": "2029-05-05 18:00:00", "Op": 1, "Pattern": "X" * 6, "AptStatus": "Scheduled"}
cs.od_block_event(981, od, ghl)
assert cs._state()["od"]["981"]["block_id"] not in ("LEE", _b980), "981 got its own slot"
assert ghl.blocks["LEE"][1] == cs._iso(_dt(2029, 5, 5, 10, 0)), "Lee's slot untouched"

print("--- 36. a booking made as an online booking type gets that type's procedure codes in Open Dental")
config.SCHEDULER_TYPES = [{"id": "emergency", "name": "Emergency Visit", "minutes": 30, "codes": ["01205", "02111", "02601"]},
                          {"id": "np", "name": "New Patient Exam", "minutes": 60, "code": "D0150"},
                          {"id": "plain", "name": "Cleaning", "minutes": 60}]
config.OPENDENTAL_DEFAULT_PROC_CODE = "DEF1"
for cid, first in (("CE1", "Ema"), ("CE2", "Nora"), ("CE3", "Pia")):
    ghl.contacts[cid] = {"firstName": first, "lastName": "Typed", "email": f"{first}@t.x", "phone": cid, "customFields": []}
def _booked(eid, cid, title, h):
    ghl.events[eid] = {"contactId": cid, "calendarId": "CAL1", "startTime": f"2030-01-0{h}T09:00:00+03:00",
                       "endTime": f"2030-01-0{h}T09:30:00+03:00", "appointmentStatus": "confirmed", "title": title}
    k = len(od.calls); cs.ghl_appointment_event(eid, ghl, od)
    return [c[2] for c in od.calls[k:] if c[0] == "proc"]
assert _booked("E36a", "CE1", "Emergency Visit", 2) == ["01205", "02111", "02601"]
assert _booked("E36b", "CE2", "new patient exam", 3) == ["D0150"], "one code, name case ignored"
assert _booked("E36c", "CE3", "Cleaning", 4) == ["DEF1"], "a type without codes: the default, as before"
del config.SCHEDULER_TYPES

print("\nALL CALENDAR TESTS PASSED")
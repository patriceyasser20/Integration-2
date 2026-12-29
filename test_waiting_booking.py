"""Online bookings that WAIT when Open Dental can't be written (its API Service / eConnector, or the clinic's agent):
the patient stays booked in GHL, the front desk sees it on the Problems screen, it's written automatically later,
never twice, and the front desk is told if the time was taken meanwhile. Offline (no network).
Run: python test_waiting_booking.py"""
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
    def update_appointment(self, n, dt, pattern=None, op=None):
        if op is not None: self.appts[n]["Op"] = int(op); self.calls.append(("chair", n, int(op)))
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


import json  # noqa: E402
import problems  # noqa: E402
import server_alerts  # noqa: E402
import time as _time  # noqa: E402
problems.FILE = os.path.join(tmp, "problems.json")
failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


class DownOD(OD):
    """Open Dental that can be read but not written (the API Service's key check failed; reads come from the
    clinic's database)."""
    down = False

    def create_appointment(self, *a, **k):
        if self.down:
            raise requests.ConnectionError("Open Dental (through the clinic's agent): the API Service didn't answer")
        return super().create_appointment(*a, **k)

    def create_patient(self, *a, **k):
        if self.down:
            raise requests.ConnectionError("Open Dental (through the clinic's agent): the API Service didn't answer")
        return super().create_patient(*a, **k)


def waiting():
    return {k: v for k, v in problems._load().items() if v.get("kind") == "waiting"}


od, ghl = DownOD(), GHL()
ghl.contacts["CN"] = {"firstName": "Nora", "lastName": "New", "email": "n@x.com", "phone": "4165550111"}

print("--- 1. Open Dental can't be written: the booking waits, the front desk sees it")
od.down = True
ghl.events["W1"] = ev("CN", "CAL1", "2027-02-01T10:00:00+03:00", "2027-02-01T11:00:00+03:00")
try:
    cs.ghl_appointment_event("W1", ghl, od)
    check("the failure still reaches the worker (it retries: 2, 5, 15 min, then the 15-minute catch-up)", False)
except requests.ConnectionError:
    check("the failure still reaches the worker (it retries: 2, 5, 15 min, then the 15-minute catch-up)", True)
w = waiting()
check("one 'waiting' entry on the Problems screen, with the patient's name, phone and email",
      list(w) == ["waiting:W1"] and w["waiting:W1"]["patient"]["name"] == "Nora New"
      and "4165550111" in w["waiting:W1"]["patient"]["detail"] and "2027-02-01" in w["waiting:W1"]["text"])
check("the GHL booking stays (the patient is booked)", ghl.events["W1"]["appointmentStatus"] == "confirmed")
try:
    cs.ghl_appointment_event("W1", ghl, od)
except requests.ConnectionError:
    pass
check("a retry doesn't add a second entry", list(waiting()) == ["waiting:W1"] and
      waiting()["waiting:W1"]["count"] == 2)

print("--- 1b. Dec 20: the clinic's computer is off, so even reading Open Dental fails: still the booking's own entry")


class OffOD(DownOD):
    def get_appointments(self, *a, **k):
        raise requests.ConnectionError("Open Dental (through the clinic's agent): the agent didn't pick up the request")


off = OffOD()
ghl.contacts["CL"] = {"firstName": "Lena", "lastName": "Lewis", "email": "l@x.com", "phone": "4165550122"}
ghl.events["W9"] = ev("CL", "CAL1", "2027-02-02T10:00:00+03:00", "2027-02-02T11:00:00+03:00")
try:
    cs.ghl_appointment_event("W9", ghl, off)
except requests.ConnectionError:
    pass
w9 = waiting().get("waiting:W9") or {}
check("the Problems entry has the patient's name, phone and email (not the general 'a change made in GHL')",
      (w9.get("patient") or {}).get("name") == "Lena Lewis" and "4165550122" in w9["patient"]["detail"]
      and "l@x.com" in w9["patient"]["detail"])
problems.resolve("waiting:W9")

print("--- 2. the watchdog emails Profound when a booking waits more than 30 minutes (no patient details)")
folder = os.path.join(tmp, "clinics", "demo")
os.makedirs(folder, exist_ok=True)
data = problems._load()
data["waiting:W1"]["first"] = _time.strftime("%Y-%m-%d %H:%M:%S", _time.localtime(_time.time() - 3600))
with open(os.path.join(folder, "problems.json"), "w") as f:
    json.dump(data, f)


class C:
    problem = ""
    restarts = 0

    def running(self):
        return True
out = server_alerts.check({"demo": C()}, os.path.join(tmp, "clinics"))
check("an alert 'online bookings waiting' for the clinic", "waiting:demo" in out and "1 online booking"
      in out["waiting:demo"][1])
check("...with no patient name in it", "Nora" not in str(out["waiting:demo"]))
data["waiting:W1"]["first"] = _time.strftime("%Y-%m-%d %H:%M:%S")
with open(os.path.join(folder, "problems.json"), "w") as f:
    json.dump(data, f)
check("a booking waiting a few minutes isn't alerted yet", "waiting:demo" not in
      server_alerts.check({"demo": C()}, os.path.join(tmp, "clinics")))

print("--- 2b. the Problems screen shows the front desk who to call: name AND phone / email")
from dashboard import clinics as dc  # noqa: E402
real = (dc.data_dir, dc.info, dc.resolved)
dc.data_dir, dc.info, dc.resolved = (lambda cid: folder), (lambda cid, fresh=False: {"settings": {}}), (lambda cid: {})
rows = [r for r in dc.problems("demo", names=True) if r["kind"] == "waiting"]
hidden = [r for r in dc.problems("demo", names=False) if r["kind"] == "waiting"]
dc.data_dir, dc.info, dc.resolved = real
check("the row has the patient's phone and email", rows and "4165550111" in rows[0]["contact"]
      and "n@x.com" in rows[0]["contact"])
check("...but not for a user who may not see patient names", hidden and hidden[0]["contact"] == "")
page = open(os.path.join("dashboard", "templates", "problems.html")).read()
check("...and the page prints it under the name", "r.contact" in page)

print("--- 3. Open Dental can be written again: added once, the entry goes away")
od.down = False
cs.ghl_appointment_event("W1", ghl, od)
made = [c for c in od.calls if c[0] == "create"]
check("the appointment is created in Open Dental", len(made) == 1 and made[0][2].startswith("2027-02-01 10:00"))
check("the 'waiting' entry is gone", not waiting())
n = len(od.calls)
cs.ghl_appointment_event("W1", ghl, od)
check("the next look adds nothing (never twice)", len([c for c in od.calls[n:] if c[0] == "create"]) == 0)

print("--- 4. while it waited, the front desk entered the same appointment by hand: linked, not added twice")
od.down = True
ghl.contacts["CH"] = {"firstName": "Hal", "lastName": "Hand", "email": "h@x.com", "phone": "4165550122"}
ghl.events["W2"] = ev("CH", "CAL2", "2027-02-02T09:00:00+03:00", "2027-02-02T09:30:00+03:00")
try:
    cs.ghl_appointment_event("W2", ghl, od)
except requests.ConnectionError:
    pass
check("waiting", "waiting:W2" in waiting())
od.down = False
od.patients.append({"PatNum": 77, "FName": "Hal", "LName": "Hand", "Email": "h@x.com", "WirelessPhone": "4165550122"})
od.appts[900] = {"AptNum": 900, "PatNum": 77, "AptDateTime": "2027-02-02 09:00:00", "Op": 2, "Pattern": "XXXXXX",
                 "AptStatus": "Scheduled"}
n = len([c for c in od.calls if c[0] == "create"])
cs.ghl_appointment_event("W2", ghl, od)
check("the hand-made appointment is linked, nothing new created",
      len([c for c in od.calls if c[0] == "create"]) == n and cs._state()["ghl"]["W2"]["apt_num"] == 900)
check("the 'waiting' entry is gone", "waiting:W2" not in waiting())

print("--- 5. while it waited, someone else took that time: cancelled, and the front desk is asked to call")
od.down = True
ghl.contacts["CT"] = {"firstName": "Tia", "lastName": "Taken", "email": "t@x.com", "phone": "4165550133"}
ghl.events["W3"] = ev("CT", "CAL1", "2027-02-03T14:00:00+03:00", "2027-02-03T15:00:00+03:00")
try:
    cs.ghl_appointment_event("W3", ghl, od)
except requests.ConnectionError:
    pass
od.down = False
od.appts[901] = {"AptNum": 901, "PatNum": 10, "AptDateTime": "2027-02-03 14:00:00", "Op": 1, "Pattern": "X" * 12,
                 "AptStatus": "Scheduled"}
cs.ghl_appointment_event("W3", ghl, od)
probs = problems._load()
check("the online booking is cancelled in GHL (the existing rule)", ghl.events["W3"]["appointmentStatus"] == "cancelled")
check("'waiting' replaced by 'cancelled: please call the patient', with the patient's details",
      "waiting:W3" not in probs and probs.get("waited_taken:W3", {}).get("patient", {}).get("name") == "Tia Taken"
      and "call the patient" in probs["waited_taken:W3"]["text"])

print("--- 6. a booking that never waited and finds its time taken: the front desk is told too (Dec 26)")
ghl.contacts["CZ"] = {"firstName": "Zed", "lastName": "Zero", "email": "z@x.com", "phone": "4165550144"}
ghl.events["W4"] = ev("CZ", "CAL1", "2027-02-03T14:00:00+03:00", "2027-02-03T15:00:00+03:00")
cs.ghl_appointment_event("W4", ghl, od)
check("cancelled as before, and on the Problems screen: call the patient", ghl.events["W4"]["appointmentStatus"] == "cancelled"
      and problems._load().get("waited_taken:W4", {}).get("patient", {}).get("name") == "Zed Zero")

print("--- 7. a real error (not an outage) is not shown as 'waiting'")


class BadOD(OD):
    def create_appointment(self, *a, **k):
        r = requests.Response()
        r.status_code = 400
        r._content = b'{"message": "Op is invalid"}'
        raise requests.HTTPError("400", response=r)
od2 = BadOD()
ghl.events["W5"] = ev("CY", "CAL1", "2027-02-04T08:00:00+03:00", "2027-02-04T09:00:00+03:00")
try:
    cs.ghl_appointment_event("W5", ghl, od2)
except requests.HTTPError:
    pass
check("no 'waiting' entry (it fails and is reported as before)", "waiting:W5" not in waiting())

print("--- 8. the catch-up skips another calendar's bookings quietly (GHL lists a team member's on every calendar)")
logged = []
real_log = cs.log
cs.log = lambda m: logged.append(m)
ghl.events["F1"] = ev("CN", "FORMCAL", "2027-03-01T10:00:00+03:00", "2027-03-01T11:00:00+03:00")
real_events_for = cs._events_for
cs._events_for = lambda g, cal, lo, hi: [{"id": k, **v} for k, v in g.events.items()]
n = len(od.calls)
cs.catch_up_ghl(od, ghl)
cs._events_for, cs.log = real_events_for, real_log
check("no 'booking it' / 'isn't in CALENDAR_MAP' lines for the form calendar's booking",
      not any("F1" in m for m in logged))
check("...and nothing booked for it", not [c for c in od.calls[n:] if c[0] == "create" and
                                        str(c[2]).startswith("2027-03-01")])

print("--- 9. cancelled in GHL, and Open Dental doesn't take it the first time: tried again, never forgotten")


def said_no(text, code=500):
    r = requests.Response()
    r.status_code = code
    r._content = text.encode()
    return requests.HTTPError(text, response=r)


class StubbornOD(OD):
    """break_appointment raises `why` as many times as `times`, then works; `ends_as`: what the appointment is meanwhile."""
    times, why, ends_as = 0, None, None
    def __init__(self): super().__init__(); self.breaks = []
    def break_appointment(self, n, send_to_unscheduled_list=None, break_type=None):
        if self.times:
            self.times -= 1
            self.calls.append(("tried", n))
            if self.ends_as: self.appts[n]["AptStatus"] = self.ends_as
            raise self.why
        return super().break_appointment(n, send_to_unscheduled_list, break_type)


def cancel(eid, od3, **how):
    """Booked, then cancelled in GHL: (its appointment, what the first try raised)."""
    day = f"2027-05-{len(eid) + int(eid[1:]):02d}"
    ghl.events[eid] = ev("CX", "CAL1", f"{day}T10:00:00+03:00", f"{day}T10:30:00+03:00")
    cs.ghl_appointment_event(eid, ghl, od3)
    n_ = cs._state()["ghl"][eid]["apt_num"]
    ghl.events[eid]["appointmentStatus"] = "cancelled"
    for k_, v_ in how.items(): setattr(od3, k_, v_)
    return n_, again(eid, od3)


def again(eid, od3):
    try:
        cs.ghl_appointment_event(eid, ghl, od3)
    except Exception as e_:
        return e_


for eid, why in (("X1", said_no("it stopped, nothing was changed")), ("X2", requests.ConnectionError("the computer is off"))):
    od3 = StubbornOD()
    n3, raised = cancel(eid, od3, times=1, why=why)
    check(f"{eid}: the failure is raised, so the server tries again", raised is why)
    check(f"{eid}: the booking is still known as this appointment", cs._state()["ghl"].get(eid, {}).get("apt_num") == n3)
    problems.record("failed", "x", key=f"failed:ghl_appt:{eid}")
    check(f"{eid}: the next try cancels it in Open Dental", again(eid, od3) is None and od3.breaks == [(n3, None, "Cancelled")])
    check(f"{eid}: then it's over, also on the Problems screen", eid not in cs._state()["ghl"]
          and f"failed:ghl_appt:{eid}" not in problems._load())
    check(f"{eid}: GHL telling it once more changes nothing", again(eid, od3) is None and len(od3.breaks) == 1)

od3 = StubbornOD()
n3, raised = cancel("X3", od3, times=1, why=said_no("it stopped halfway"))
cs._events_for = lambda g, cal, lo, hi: []
cs.catch_up_ghl(od3, ghl)
cs._events_for = real_events_for
check("X3: every try failed: the catch-up still cancels it", od3.breaks == [(n3, None, "Cancelled")] and "X3" not in cs._state()["ghl"])

for eid, status in (("X4", "Broken"), ("X5", "UnschedList"), ("X6", "Complete")):
    od3 = StubbornOD()
    n3, raised = cancel(eid, od3, times=1, why=said_no("not scheduled any more", 400), ends_as=status)
    check(f"{eid}: Open Dental refuses because it's {status} already: nothing left to cancel, no error",
          raised is None and eid not in cs._state()["ghl"])
od3 = StubbornOD()
n3, raised = cancel("X7", od3, times=1, why=http404())
check("X7: deleted in Open Dental: nothing left to cancel", raised is None and "X7" not in cs._state()["ghl"])

print("--- 10. (Dec 26) the front desk saves an appointment at the same time while the online booking is going in: the front desk wins")


class BusyDesk(StubbornOD):
    """The front desk presses Save while the program is adding (or moving) the online booking."""
    desk = None
    def _desk(self):
        if self.desk: self.appts[self.desk["AptNum"]], self.desk = self.desk, None
    def create_appointment(self, *a, **k):
        self._desk()
        return super().create_appointment(*a, **k)
    def update_appointment(self, *a, **k):
        self._desk()
        return super().update_appointment(*a, **k)


def desk_appt(day, op=1, pat=777, at="10:00", num=9001):
    return {"AptNum": num, "PatNum": pat, "AptDateTime": f"{day} {at}:00", "Op": op, "Pattern": "XXXXXX", "AptStatus": "Scheduled", "ProvNum": 1}


def online(eid, day, at="10:00", to="10:30"):
    ghl.contacts["C" + eid] = {"id": "C" + eid, "firstName": "Olive", "lastName": "Online" + eid, "phone": "+15550004444", "email": f"{eid}@x.com"}
    ghl.events[eid] = ev("C" + eid, "CAL1", f"{day}T{at}:00+03:00", f"{day}T{to}:00+03:00")


def told(eid):
    return problems._load().get(f"waited_taken:{eid}") or {}


od4 = BusyDesk(); online("Y1", "2027-07-05"); od4.desk = desk_appt("2027-07-05")
check("Y1: no error", again("Y1", od4) is None)
mine = next(n for n in od4.appts if n != 9001)
check("Y1: the online one is taken off, the front desk's stays", od4.appts[mine]["AptStatus"] != "Scheduled" and od4.appts[9001]["AptStatus"] == "Scheduled")
check("Y1: its GHL booking is cancelled and forgotten", ghl.events["Y1"]["appointmentStatus"] == "cancelled" and "Y1" not in cs._state()["ghl"])
check("Y1: the clinic is told to call the patient", told("Y1").get("patient", {}).get("name") == "Olive OnlineY1" and told("Y1")["about"]["how"] == "both")
check("Y1: the front desk's appointment, heard about later, isn't touched", cs.od_overlap_guard(9001, od4, ghl) is False and od4.appts[9001]["AptStatus"] == "Scheduled")

od4 = BusyDesk(); online("Y2", "2027-07-06"); od4.desk = desk_appt("2027-07-06"); od4.times, od4.why = 1, said_no("it stopped")
first_try = again("Y2", od4)
mine = next(n for n in od4.appts if n != 9001)
check("Y2: taking it off fails the first time: tried again", first_try is od4.why and "Y2" in cs._state()["ghl"])
check("Y2: meanwhile the front desk's is heard about: still the online one goes", cs.od_overlap_guard(9001, od4, ghl) is False
      and od4.appts[9001]["AptStatus"] == "Scheduled" and od4.appts[mine]["AptStatus"] != "Scheduled")
check("Y2: ...and the clinic is told", told("Y2").get("patient", {}).get("name") == "Olive OnlineY2")
check("Y2: the server's own retry finds nothing left to do", again("Y2", od4) is None and od4.appts[9001]["AptStatus"] == "Scheduled")
od4 = BusyDesk(); online("Y3", "2027-07-07"); od4.desk = desk_appt("2027-07-07"); od4.times, od4.why = 1, said_no("it stopped")
again("Y3", od4)
mine = next(n for n in od4.appts if n != 9001)
check("Y3: or the retry does it", again("Y3", od4) is None and od4.appts[mine]["AptStatus"] != "Scheduled" and od4.appts[9001]["AptStatus"] == "Scheduled")

od4 = BusyDesk(); online("Y4", "2027-07-08"); again("Y4", od4)
mine = next(iter(od4.appts))
check("Y4: nobody in between: booked as always, no message", od4.appts[mine]["AptStatus"] == "Scheduled" and not told("Y4")
      and not cs._state()["ghl"]["Y4"].get("yields"))
check("Y4: one our server made is marked as ours", cs._state()["ghl"]["Y4"].get("ours") is True)
od4.appts[9001] = desk_appt("2027-07-08")
check("Y4: (Dec 28) a double booking the front desk makes LATER: both stay, and the Problems page says so", cs.od_overlap_guard(9001, od4, ghl) is False
      and od4.appts[mine]["AptStatus"] == od4.appts[9001]["AptStatus"] == "Scheduled" and ghl.events["Y4"]["appointmentStatus"] == "confirmed"
      and "double_booked:Y4" in problems._load())
od4.appts[9002] = desk_appt("2027-07-08", at="10:30", num=9002)
check("Y4: right after it is fine", cs.od_overlap_guard(9002, od4, ghl) is False)

od4 = BusyDesk(); online("Y5", "2027-07-09"); again("Y5", od4)
mine = next(iter(od4.appts))
online("Y5", "2027-07-09", "14:00", "14:30"); od4.desk = desk_appt("2027-07-09", at="14:00")
again("Y5", od4)
check("Y5: (Dec 29) a booking MOVED in GHL while the front desk takes that time: the clinic's move counts, both stay",
      od4.appts[mine]["AptStatus"] == od4.appts[9001]["AptStatus"] == "Scheduled" and od4.appts[mine]["AptDateTime"] == "2027-07-09 14:00:00"
      and ghl.events["Y5"]["appointmentStatus"] == "confirmed" and not told("Y5"))

od4 = BusyDesk(); online("Y6", "2027-07-12"); od4.desk = desk_appt("2027-07-12", op=2)
again("Y6", od4)
check("Y6: the same time in another chair is no problem", all(a["AptStatus"] == "Scheduled" for a in od4.appts.values()) and not told("Y6"))
config.DOUBLE_BOOK_OPS = [1]
od4 = BusyDesk(); online("Y7", "2027-07-13"); od4.desk = desk_appt("2027-07-13")
again("Y7", od4)
check("Y7: a chair that allows double booking keeps both", all(a["AptStatus"] == "Scheduled" for a in od4.appts.values()) and not told("Y7")
      and not cs._state()["ghl"]["Y7"].get("yields"))
del config.DOUBLE_BOOK_OPS

od4 = BusyDesk(); online("Y8", "2027-07-14"); od4.appts[9001] = desk_appt("2027-07-14")
again("Y8", od4)
check("Y8: taken before it began: no appointment made, GHL cancelled, and now the clinic is told too", list(od4.appts) == [9001]
      and ghl.events["Y8"]["appointmentStatus"] == "cancelled" and told("Y8").get("about", {}).get("how") == "just")

class TakenOD(OD):
    def create_appointment(self, *a, **k):
        e = said_no("Open Dental on the clinic's computer: it can't be done as asked (10:00 AM in Operatory 1 isn't free for 30 minutes any more)", 409)
        e.answer = {"result": "taken", "apt": 0, "pat": 5}
        raise e


od4 = TakenOD(); online("Y9", "2027-07-15")
check("Y9: the program saw it right before Save: no error, no retry", again("Y9", od4) is None and not od4.appts)
check("Y9: GHL cancelled and the clinic told", ghl.events["Y9"]["appointmentStatus"] == "cancelled" and told("Y9").get("about", {}).get("how") == "just"
      and "Y9" not in cs._state()["ghl"])

od4 = BusyDesk(); online("Y10", "2027-07-16")
od4.patients.append({"PatNum": 4242, "FName": "Olive", "LName": "OnlineY10", "WirelessPhone": "5550004444", "Email": "Y10@x.com"})
od4.desk = desk_appt("2027-07-16", pat=4242)
again("Y10", od4)
pats = {a["PatNum"] for a in od4.appts.values()}
check("Y10: the front desk booked this very patient at that time: one appointment stays, linked to the GHL booking, nobody is called",
      pats == {4242} and sorted(a["AptStatus"] == "Scheduled" for a in od4.appts.values()) == [False, True] and od4.appts[9001]["AptStatus"] == "Scheduled"
      and cs._state()["ghl"]["Y10"]["apt_num"] == 9001 and ghl.events["Y10"]["appointmentStatus"] != "cancelled" and not told("Y10"))

check("Y10: (Dec 28) ...and that one is the clinic's, not ours", "ours" not in cs._state()["ghl"]["Y10"])

print("--- 11. (Dec 27) the same, when something also fails halfway")


def fresh(num, **how):
    """A clinic of its own, with appointment numbers no other test has (as in real life)."""
    o_ = BusyDesk()
    o_.n = num
    for k_, v_ in how.items(): setattr(o_, k_, v_)
    return o_


def standing(o_, n): return o_.appts[n]["AptStatus"] == "Scheduled"


for eid, first_heard in (("Z1", False), ("Z2", True)):
    day_ = f"2027-08-0{eid[1]}"
    od4 = fresh(200000 + 100 * int(eid[1]), times=1, why=said_no("it stopped"))
    online(eid, day_)
    od4.patients.append({"PatNum": 4242, "FName": "Olive", "LName": "Online" + eid, "WirelessPhone": "5550004444", "Email": f"{eid}@x.com"})
    od4.desk = desk_appt(day_, pat=4242)
    again(eid, od4)
    mine = next(n for n in od4.appts if n != 9001)
    if first_heard: cs.od_overlap_guard(9001, od4, ghl)
    again(eid, od4)
    check(f"{eid}: the booking's own next try takes ours off", not standing(od4, mine) and standing(od4, 9001))
    cs.od_overlap_guard(9001, od4, ghl)
    check(f"{eid}: the front desk booked this very patient, and taking ours off failed once: theirs stays, ours goes, still booked in GHL",
          standing(od4, 9001) and not standing(od4, mine) and ghl.events[eid]["appointmentStatus"] == "confirmed"
          and cs._state()["ghl"][eid]["apt_num"] == 9001 and "drop" not in cs._state()["ghl"][eid] and not told(eid))


class LostAnswer(BusyDesk):
    """Saved in Open Dental, but the program's answer never arrived."""
    lost = True
    def create_appointment(self, *a, **k):
        r = super().create_appointment(*a, **k)
        if self.lost:
            self.lost = False
            raise said_no("it stopped halfway")
        return r


od4 = LostAnswer(); od4.n = 200300; online("Z3", "2027-08-03"); od4.desk = desk_appt("2027-08-03", num=9101)
again("Z3", od4)
mine = next(n for n in od4.appts if n != 9101)
again("Z3", od4)
cs.od_overlap_guard(9101, od4, ghl)
check("Z3: ours was saved, its answer got lost, and the front desk took the time: (Dec 28) it can't be known to be ours, so both stay "
      "and the clinic is told", standing(od4, 9101) and standing(od4, mine) and ghl.events["Z3"]["appointmentStatus"] == "confirmed"
      and "double_booked:Z3" in problems._load() and not told("Z3"))
od4 = LostAnswer(); od4.n = 200400; online("Z4", "2027-08-04"); again("Z4", od4)
check("Z4: ...and nobody took it: found again, booked once", again("Z4", od4) is None and len(od4.appts) == 1
      and ghl.events["Z4"]["appointmentStatus"] == "confirmed" and not told("Z4"))

od4 = fresh(200500); online("Z5", "2027-08-05"); od4.desk = desk_appt("2027-08-05")
works = ghl.set_calendar_appointment_status
def ghl_down(*a): raise said_no("GHL is down")
ghl.set_calendar_appointment_status = ghl_down
stopped = again("Z5", od4)
ghl.set_calendar_appointment_status = works
check("Z5: GHL doesn't answer when the booking must be cancelled there: tried again, and the clinic knows already", stopped is not None and bool(told("Z5")))
check("Z5: the next try cancels it in GHL", again("Z5", od4) is None and ghl.events["Z5"]["appointmentStatus"] == "cancelled"
      and "Z5" not in cs._state()["ghl"] and standing(od4, 9001))

od4 = fresh(200550); online("Z7", "2027-08-09"); od4.desk = desk_appt("2027-08-09")
ghl.set_calendar_appointment_status = ghl_down
for _ in range(4): again("Z7", od4)
ghl.set_calendar_appointment_status = works
cs._compare_linked("Z7", cs._state()["ghl"]["Z7"], "2027-01-01", od4, ghl)
check("Z7: every quick try failed: the regular catch-up finishes it", ghl.events["Z7"]["appointmentStatus"] == "cancelled" and "Z7" not in cs._state()["ghl"])

od4 = fresh(200600); online("Z6", "2027-08-06"); again("Z6", od4)
od4.appts[9001] = desk_appt("2027-08-06", at="14:00"); online("Z6", "2027-08-06", "14:00", "14:30")
again("Z6", od4)
mine = cs._state()["ghl"]["Z6"]["apt_num"]
cs.od_overlap_guard(mine, od4, ghl); cs.overlap_sweep(od4, ghl, days=3000)
check("Z6: (Dec 29) moved in GHL to a time that's taken: it moves in Open Dental too, both stay, nothing is cancelled",
      ghl.events["Z6"]["appointmentStatus"] == "confirmed" and standing(od4, 9001) and standing(od4, mine)
      and od4.appts[mine]["AptDateTime"] == "2027-08-06 14:00:00" and not told("Z6"))

print("--- 12. (Dec 27) chairs that allow double booking, and the front desk taking its own copy off")
config.DOUBLE_BOOK_OPS = [1]
od4 = fresh(200700); online("Z8", "2027-08-10"); od4.appts[9001] = desk_appt("2027-08-10")
again("Z8", od4)
check("Z8: the time has one already: the online booking is added next to it, nobody is called", len(od4.appts) == 2
      and all(a["AptStatus"] == "Scheduled" for a in od4.appts.values()) and ghl.events["Z8"]["appointmentStatus"] == "confirmed" and not told("Z8"))
od4.appts[9002] = desk_appt("2027-08-10", at="14:00", num=9002); online("Z8", "2027-08-10", "14:00", "14:30"); again("Z8", od4)
check("Z8: moved in GHL onto another one: both stay", od4.appts[cs._state()["ghl"]["Z8"]["apt_num"]]["AptDateTime"].endswith("14:00:00")
      and all(a["AptStatus"] == "Scheduled" for a in od4.appts.values()) and not told("Z8"))
od4 = fresh(200800); online("Z9", "2027-08-11")
od4.patients.append({"PatNum": 4242, "FName": "Olive", "LName": "OnlineZ9", "WirelessPhone": "5550004444", "Email": "Z9@x.com"})
od4.appts[9001] = desk_appt("2027-08-11", op=2, pat=4242)
again("Z9", od4)
check("Z9: this very patient has another appointment then: still not twice", ghl.events["Z9"]["appointmentStatus"] == "cancelled" and len(od4.appts) == 1)
config.DOUBLE_BOOK_OPS = [2]
od4 = fresh(200900); online("Z10", "2027-08-12"); od4.appts[9001] = desk_appt("2027-08-12"); again("Z10", od4)
check("Z10: only another chair allows it: cancelled and told, as before", ghl.events["Z10"]["appointmentStatus"] == "cancelled" and bool(told("Z10")))
del config.DOUBLE_BOOK_OPS

od4 = fresh(201000, times=1, why=said_no("the two can't be told apart", 409)); online("Z11", "2027-08-13")
od4.patients.append({"PatNum": 4242, "FName": "Olive", "LName": "OnlineZ11", "WirelessPhone": "5550004444", "Email": "Z11@x.com"})
od4.desk = desk_appt("2027-08-13", pat=4242)
again("Z11", od4)
mine = next(n for n in od4.appts if n != 9001)
od4.appts[9001]["AptStatus"] = "Broken"
again("Z11", od4)
check("Z11: the same patient twice, and the front desk takes THEIR one off: ours is the booking again", standing(od4, mine)
      and cs._state()["ghl"]["Z11"]["apt_num"] == mine and "drop" not in cs._state()["ghl"]["Z11"] and ghl.events["Z11"]["appointmentStatus"] == "confirmed")

print("--- 13. (Dec 28) an appointment the front desk typed in for an online booking is the clinic's own: never taken off")


def typed_in(eid, num, day_):
    """The front desk typed the online patient's appointment in by hand, next to another patient's."""
    o_ = fresh(num); online(eid, day_)
    o_.patients.append({"PatNum": 4242, "FName": "Olive", "LName": "Online" + eid, "WirelessPhone": "5550004444", "Email": f"{eid}@x.com"})
    o_.appts[num + 1], o_.appts[num + 2] = desk_appt(day_, pat=4242, num=num + 1), desk_appt(day_, num=num + 2)
    return o_


od4 = typed_in("W20", 202000, "2027-08-16")
err = again("W20", od4)
for n_ in (202002, 202001): cs.od_overlap_guard(n_, od4, ghl)
cs.overlap_sweep(od4, ghl, days=3000)
check("W20: linked to it; both of the front desk's appointments stay, and the booking isn't cancelled", err is None
      and cs._state()["ghl"]["W20"]["apt_num"] == 202001 and len(od4.appts) == 2 and standing(od4, 202001) and standing(od4, 202002)
      and ghl.events["W20"]["appointmentStatus"] == "confirmed" and "double_booked:W20" in problems._load() and not told("W20"))
od4 = typed_in("W21", 202100, "2027-08-17"); del od4.appts[202102]; again("W21", od4)
od4.appts[202103] = desk_appt("2027-08-17", at="14:00", num=202103); online("W21", "2027-08-17", "14:00", "14:30")
err = again("W21", od4)
cs.od_overlap_guard(202101, od4, ghl); cs.overlap_sweep(od4, ghl, days=3000)
check("W21: moved in GHL to a taken time: it moves in Open Dental too, both stay", err is None and od4.appts[202101]["AptDateTime"] == "2027-08-17 14:00:00"
      and standing(od4, 202101) and standing(od4, 202103) and ghl.events["W21"]["appointmentStatus"] == "confirmed" and not told("W21"))
check("W21: ...and the Problems page says they share that time", (problems._load().get("double_booked:W21") or {}).get("about", {}).get("when") == "2027-08-17 14:00")
od4 = fresh(202300); online("W23", "2027-08-19"); again("W23", od4)
mine = cs._state()["ghl"]["W23"]["apt_num"]
st_ = cs._state(); st_["ghl"]["W23"].update(yields=True, contact="C"); cs._save(cs.BLOCKS_FILE, st_)
od4.appts[202399] = desk_appt("2027-08-19", num=202399); online("W23", "2027-08-19", "15:00", "15:30")
err = again("W23", od4)
check("W23: it still had to give way when the clinic gave it another time in GHL: it moves there instead of being cancelled", err is None
      and standing(od4, mine) and od4.appts[mine]["AptDateTime"] == "2027-08-19 15:00:00" and "yields" not in cs._state()["ghl"]["W23"]
      and ghl.events["W23"]["appointmentStatus"] == "confirmed" and not told("W23"))
check("Z11: ours, taken back as the booking, is ours again", cs._state()["ghl"]["Z11"].get("ours") is True)
od4 = typed_in("W22", 202200, "2027-08-18"); od4.appts[202202]["PatNum"] = 4242
err = again("W22", od4)
cs.overlap_sweep(od4, ghl, days=3000)
check("W22: the front desk typed the same visit in twice: that's theirs to clean up, both stay", err is None and standing(od4, 202201) and standing(od4, 202202)
      and "drop" not in cs._state()["ghl"]["W22"])

print("--- 14. (Dec 29) who booked it: a patient gives way to the front desk, the clinic's own booking in GHL never does (no double booking here)")


def source(eid, src, user=None):
    ghl.events[eid]["createdBy"] = {"userId": user, "source": src}


for k_, (src, stays) in enumerate([("calendar_page", True), ("appointments_page", True), ("mobile_app", True), ("third_party", False),
                                   ("booking_widget", False), ("workflow", False), ("google_calendar", False), ("", False)]):
    e_, day_ = f"S{k_}", f"2027-09-{k_ + 1:02d}"
    od4 = fresh(203000 + 100 * k_); online(e_, day_); source(e_, src, "U1")
    od4.appts[9500 + k_] = desk_appt(day_, num=9500 + k_)
    again(e_, od4)
    in_ = e_ in cs._state()["ghl"]
    check(f"on a taken time, booked from {src or '(not said)'}: " + ("both stay" if stays else "cancelled, and the clinic calls"), in_ is stays
          and standing(od4, 9500 + k_) and (ghl.events[e_]["appointmentStatus"] == "cancelled") is (not stays) and bool(told(e_)) is (not stays))
od4 = fresh(204000); online("S9", "2027-09-20"); source("S9", "calendar_page", "U1"); od4.desk = desk_appt("2027-09-20", num=9600)
again("S9", od4)
mine = cs._state()["ghl"]["S9"]["apt_num"]
for n_ in (9600, mine): cs.od_overlap_guard(n_, od4, ghl)
cs.overlap_sweep(od4, ghl, days=3000)
check("S9: the clinic's own GHL booking, and its time is taken while it's saved: both stay, the Problems page says so", standing(od4, 9600)
      and standing(od4, mine) and ghl.events["S9"]["appointmentStatus"] == "confirmed" and not told("S9") and "double_booked:S9" in problems._load())
od4 = fresh(204100); online("S10", "2027-09-21"); source("S10", "calendar_page", "U1")
od4.patients.append({"PatNum": 4343, "FName": "Olive", "LName": "OnlineS10", "WirelessPhone": "5550004444", "Email": "S10@x.com"})
od4.appts[9700] = dict(desk_appt("2027-09-21", at="10:15", pat=4343, num=9700))
again("S10", od4)
check("S10: the same patient isn't booked twice at one time, and the clinic is told why", ghl.events["S10"]["appointmentStatus"] == "cancelled"
      and told("S10").get("about", {}).get("how") == "same" and len(od4.appts) == 1)

print("--- 15. (Dec 29, Patrice: Operatory 4 -> Operatory 1 in GHL didn't reach Open Dental) another chair's calendar in GHL = that chair")
map_ = config.CALENDAR_MAP
config.CALENDAR_MAP = [{"op": 1, "ghl_calendar_id": "CAL1", "prov": 1}, {"op": 2, "ghl_calendar_id": "CAL2", "prov": 1}, {"op": "*", "ghl_calendar_id": "ALL"}]


def chair(eid, cal, day_, at="10:00", to="10:30"):
    online(eid, day_, at, to); ghl.events[eid]["calendarId"] = cal
    return again(eid, od4)


def now(eid):
    a_ = od4.appts[cs._state()["ghl"][eid]["apt_num"]]
    return int(a_["Op"]), a_["AptDateTime"][11:16]


od4 = fresh(205000); chair("K1", "CAL2", "2027-10-04"); num_ = cs._state()["ghl"]["K1"]["apt_num"]
check("K1: booked in chair 2", now("K1") == (2, "10:00"))
chair("K1", "CAL1", "2027-10-04")
check("K1: only its chair changed in GHL: it moves to chair 1, same time, same appointment", now("K1") == (1, "10:00") and len(od4.appts) == 1
      and cs._state()["ghl"]["K1"]["calendar_id"] == "CAL1")
calls_ = len(od4.calls); chair("K1", "CAL1", "2027-10-04"); cs._follow_od_change(str(num_), cs._state(), od4, ghl)
check("K1: GHL's and Open Dental's echo of it change nothing", len([c_ for c_ in od4.calls[calls_:] if c_[0] in ("move", "resize", "chair")]) == 0
      and ghl.events["K1"]["calendarId"] == "CAL1")
chair("K1", "CAL2", "2027-10-04", "11:00", "12:00")
check("K1: chair, time and length at once", now("K1") == (2, "11:00") and len(od4.appts[num_]["Pattern"]) == 12)
od4.appts[9801] = desk_appt("2027-10-04", at="11:00", num=9801)
chair("K1", "CAL1", "2027-10-04", "11:00", "12:00")
check("K1: onto a taken chair: it moves there all the same, both stay", now("K1") == (1, "11:00") and standing(od4, 9801) and standing(od4, num_)
      and ghl.events["K1"]["appointmentStatus"] == "confirmed" and not told("K1"))
chair("K1", "ALL", "2027-10-04", "13:00", "14:00")
check("K1: onto the calendar for every chair: its chair can't be known, only the time follows", now("K1") == (1, "13:00"))
od4.appts[num_]["Op"] = 2; cs._follow_od_change(str(num_), cs._state(), od4, ghl)
check("K1: the front desk changes the chair in Open Dental: GHL follows, as before", ghl.events["K1"]["calendarId"] == "CAL2" and now("K1") == (2, "13:00"))
chair("K1", "CAL2", "2027-10-04", "13:00", "14:00")
check("K1: ...and it isn't sent back", now("K1") == (2, "13:00"))
od4.appts[num_]["Op"] = 1; calls_ = len(od4.calls); chair("K1", "CAL1", "2027-10-04", "13:00", "14:00")
check("K1: changed on both sides to the same chair: nothing is left to move", not [c_ for c_ in od4.calls[calls_:] if c_[0] in ("move", "resize", "chair")])
config.CALENDAR_MAP = map_

print(f"\n{'WAITING BOOKING TESTS PASSED' if not failed else f'{failed} FAILED'}")
import sys  # noqa: E402
sys.exit(1 if failed else 0)

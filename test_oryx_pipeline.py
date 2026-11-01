"""Offline check of the Oryx pipeline (no network): Oryx appointments move GHL cards with the same rules as Open
Dental. Uses the real Oryx client with Oryx's answers faked in the shapes Mississauga's Oryx sends.

Run:  python test_oryx_pipeline.py
"""
import json
import os
import tempfile
from datetime import datetime, timedelta

import requests

import config
import handlers
import reverse_sync as rs
import calendar_sync as cs
from pms.oryx import client as oryx_client
from pms.oryx import sync as oryx_sync

tmp = tempfile.mkdtemp()
handlers.MAP_FILE = os.path.join(tmp, "apt_map.json")
handlers.CONTACTS_FILE = os.path.join(tmp, "contact_map.json")
config.STATE_FILE = os.path.join(tmp, "sync_state.json")
rs.REVERSE_STATE_FILE = os.path.join(tmp, "reverse_state.json")
cs.BLOCKS_FILE = os.path.join(tmp, "block_map.json")
oryx_sync.STATE_FILE = os.path.join(tmp, "oryx_state.json")
handlers._FIELD_IDS = None
config.GHL_PIPELINE_ID = "P"
config.VALUE_MODE = "fees"
config.GHL_STAGE_ID_NEW_APPOINTMENT = "S_BOOKED"
config.GHL_STAGE_ID_EXISTING_PATIENT = "S_EXIST"
config.GHL_STAGE_ID_TREATMENT_STARTED = "S_TREAT"
config.GHL_STAGE_ID_NO_SHOW = "S_NOSHOW"
config.CALENDAR_MAP = [{"op": "*", "ghl_calendar_id": "ONE"}]
config.ORYX_OFFICE, config.ORYX_USERNAME, config.ORYX_PASSWORD = "https://demo.myoryx.ca/", "u", "p"
config.ORYX_PIPELINE = True
config.ORYX_BLOCKS = True
config.ORYX_DIRECTORY_RETRY_SECONDS = 0


def http_error(code, body=None):
    r = requests.Response()
    r.status_code = code
    r._content = json.dumps(body or {}).encode()
    return requests.HTTPError(response=r)


class Resp:
    def __init__(self, data, code=200): self._d, self.status_code = data, code
    def json(self): return self._d
    @property
    def text(self): return json.dumps(self._d)
    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(response=self)


class FakeOryx(oryx_client.OryxClient):
    """Oryx's answers: appointments (v2 shape), the patients report (phone / email two levels down), procedures."""
    def __init__(self):
        super().__init__()
        self.apts, self.patients, self.procs, self.calls = {}, {}, {}, []

    def _send(self, method, path, **kw):
        self.calls.append(path)
        if path.endswith("/login/"):
            return Resp({"message": "TOK"})
        if "/report/appointments/" in path:
            a, b = path.rstrip("/").split("/")[-2:]
            return Resp([r for r in self.apts.values() if a <= "%04d-%02d-%02d" % (r["date"]["year"], r["date"]["month"], r["date"]["day"]) <= b])
        if "/report/patients/" in path:
            return Resp(list(self.patients.values()))
        if "/report/procedures/" in path:
            return Resp(list(self.procs.values()))
        if "/operatory/schedule/" in path:
            return Resp([])
        return Resp([])

    # helpers
    def patient(self, pid, first, last, phone, email, created=None):
        self.patients[pid] = {"patient": {"id": pid, "inactive": False, "created": created, "patientInfo": {
            "firstName": first, "lastName": last, "homePhone": "", "mobilePhone": phone, "email": email}}}

    def book(self, aid, pid, when, status="Unconfirmed", procs=(), new=False, minutes=60):
        end = when + timedelta(minutes=minutes)
        self.apts[aid] = {"id": aid, "patientId": pid, "date": {"year": when.year, "month": when.month, "day": when.day},
                          "startTime": {"hour": when.hour, "minute": when.minute, "second": 0, "millis": 0},
                          "endTime": {"hour": end.hour, "minute": end.minute, "second": 0, "millis": 0},
                          "tag1": "", "tag2": "", "newPatient": new, "status": status, "providers": [13],
                          "procedures": list(procs), "patient": {"id": pid, **{k: v for k, v in
                              self.patients.get(pid, {}).get("patient", {}).get("patientInfo", {}).items()
                              if k in ("firstName", "lastName")}}}

    def proc(self, prid, pid, total, status="Scheduled", code="11113", category="Preventative"):
        self.procs[prid] = {"id": prid, "patientId": pid, "code": code, "category": category, "status": status,
                            "state": "Accepted", "total": total}


class FakeGHL:
    IDS = {"appointment_date_time": "FID", "procedures": "PID", "existing_patient": "EID"}

    def __init__(self):
        self.opps, self.contacts, self.calls, self.blocks, self.n, self.k = {}, {}, [], {}, 0, 0

    _names_match = staticmethod(__import__("ghl_client").GHLClient._names_match)

    def get_pipeline_stage_ids(self, pid):
        return ["S_LEAD1", "S_LEAD2", "S_BOOKED", "S_NOSHOW", "S_TREAT", "S_EXIST"]

    def find_contact_by_phone_or_email(self, phone=None, email=None):
        for c in self.contacts.values():
            if (email and c["email"] == email) or (phone and c["phone"] == phone and not email):
                return {"contact": c}
        return None

    def upsert_contact(self, first_name, last_name, phone, email, tags=None):
        for cid, c in self.contacts.items():
            if email and c["email"] == email:
                return {"contact": {"id": cid}}
        cid = f"C{len(self.contacts) + 1}"
        self.contacts[cid] = {"id": cid, "firstName": first_name, "lastName": last_name, "phone": phone,
                              "email": email, "tags": list(tags or []), "customFields": []}
        self.calls.append(("contact", cid, tuple(tags or ())))
        return {"contact": {"id": cid}}

    def get_contact(self, cid): return self.contacts[cid]
    def update_contact_name(self, cid, first, last): self.contacts[cid].update(firstName=first, lastName=last)

    def remove_contact_tags(self, cid, tags):
        c = self.contacts.get(cid)
        if c is not None:
            c["tags"] = [x for x in c.get("tags", []) if x not in tags]

    def add_contact_tags(self, cid, tags):
        c = self.contacts.get(cid)
        if c is not None:
            for t in tags:
                if t not in c.setdefault("tags", []):
                    c["tags"].append(t)

    def get_custom_field_ids(self, model): return dict(self.IDS) if model == "opportunity" else {}
    def ensure_dropdown_options(self, field_id, labels): return []

    def _store(self, opp, custom_fields):
        for cf in custom_fields or []:
            opp["customFields"] = [f for f in opp["customFields"] if f["id"] != cf["id"]]
            v = cf["field_value"]
            opp["customFields"].append({"id": cf["id"], "fieldValueArray": v} if isinstance(v, list)
                                       else {"id": cf["id"], "fieldValueString": v})

    def create_opportunity(self, contact_id, name, monetary_value=0, source=None, custom_fields=None, stage_id=None):
        for o in self.opps.values():
            if o["contactId"] == contact_id:
                raise http_error(400, {"meta": {"existingId": o["id"]}})
        self.n += 1
        oid = f"N{self.n}"
        self.opps[oid] = {"id": oid, "contactId": contact_id, "status": "open", "name": name, "pipelineId": "P",
                          "monetaryValue": monetary_value, "customFields": [], "pipelineStageId": stage_id or "S_BOOKED",
                          "createdAt": "2026-01-01T09:00:00.000Z"}
        self._store(self.opps[oid], custom_fields)
        self.calls.append(("create", oid))
        return {"opportunity": {"id": oid}}

    def update_opportunity(self, oid, name=None, monetary_value=None, custom_fields=None, stage_id=None, pipeline_id=None):
        opp = self.opps[oid]
        if pipeline_id: opp["pipelineId"] = pipeline_id
        if stage_id: opp["pipelineStageId"] = stage_id
        if name is not None: opp["name"] = name
        if monetary_value is not None: opp["monetaryValue"] = monetary_value
        self._store(opp, custom_fields)

    def update_opportunity_status(self, oid, status): self.opps[oid]["status"] = status
    def delete_opportunity(self, oid): self.opps.pop(oid, None); self.calls.append(("delete", oid))

    def get_opportunity(self, oid):
        if oid not in self.opps:
            raise http_error(404)
        return self.opps[oid]

    def search_opportunities_by_contact(self, contact_id, pipeline_id=None):
        return [o for o in self.opps.values() if o["contactId"] == contact_id
                and (pipeline_id is None or o.get("pipelineId", "P") == pipeline_id)]

    # calendar (busy blocks)
    def create_block_slot(self, cal, s, e, title="x", user_id=None):
        self.k += 1; self.blocks["B%d" % self.k] = (cal, s, e); return {"id": "B%d" % self.k}
    def update_block_slot(self, bid, cal, s, e, title="x", user_id=None): self.blocks[bid] = (cal, s, e)
    def delete_calendar_event(self, bid): self.blocks.pop(bid, None)

    def lead(self, oid, cid, first, last, email, phone, stage="S_LEAD1", pipeline="P"):
        self.contacts[cid] = {"id": cid, "firstName": first, "lastName": last, "phone": phone, "email": email,
                              "tags": [], "customFields": []}
        self.opps[oid] = {"id": oid, "contactId": cid, "status": "open", "name": "lead", "monetaryValue": 0,
                          "pipelineId": pipeline,
                          "customFields": [], "pipelineStageId": stage, "createdAt": "2026-01-01T09:00:00.000Z"}


now = datetime.now(cs._tz()).replace(tzinfo=None, second=0, microsecond=0)
soon = (now + timedelta(days=2)).replace(hour=10, minute=0)
ox, g = FakeOryx(), FakeGHL()
stage = lambda oid: g.opps[oid]["pipelineStageId"]
value = lambda oid: float(g.opps[oid]["monetaryValue"] or 0)

# Before switching on: Ann is a lead (card in "Urgent - Meta Leads") who already booked; Xavier is a regular patient.
ox.patient(1, "Ann", "Lead", "4165550001", "ann@x.com")
ox.patient(2, "Xavier", "Regular", "4165550002", "xav@x.com")
g.lead("L_ANN", "C_ANN", "Ann", "Lead", "ann@x.com", "4165550001")
ox.book(101, 1, soon, procs=[9001, 9002], new=True)
ox.book(102, 2, soon + timedelta(hours=2), procs=[9003])
ox.proc(9001, 1, 202.0); ox.proc(9002, 1, 55.0); ox.proc(9003, 2, 120.0)

print("--- 1. switching on: what is already booked is followed only for patients with a card (no flood)")
oryx_sync.poll_once(ox, g)
assert stage("L_ANN") == "S_BOOKED", "Ann the lead booked: her card moves to Appointment Booked"
assert not any(c["firstName"] == "Xavier" for c in g.contacts.values()), "no contact made for an already-booked regular"
assert len(g.opps) == 1, g.opps
assert len(g.blocks) == 2, "the busy blocks work as before"
st = json.load(open(oryx_sync.STATE_FILE))
assert sorted(st["pipeline"]["baseline"]) == ["101", "102"], st["pipeline"]

print("--- 2. a NEW booking after that: the patient gets a contact (tag 'Oryx patient') and a card")
print("    ... booked before the patient list has them: it waits (no contact without phone / email)")
ox.book(103, 3, soon + timedelta(hours=4), procs=[9004]); ox.proc(9004, 3, 80.0)
ox.apts[103]["patient"].update(firstName="Yara", lastName="Walkin")
oryx_sync.poll_once(ox, g)
assert not any(c["firstName"] == "Yara" for c in g.contacts.values())
ox.patient(3, "Yara", "Walkin", "4165550003", "yara@x.com")
oryx_sync.poll_once(ox, g)
yara = [c for c in g.contacts.values() if c["firstName"] == "Yara"][0]
assert "Oryx patient" in yara["tags"], yara
yopp = [o for o in g.opps.values() if o["contactId"] == yara["id"]][0]
assert yopp["pipelineStageId"] == "S_EXIST", "no GHL history before: an existing patient, in Existing Patient"
assert yara["phone"] == "4165550003" and yara["email"] == "yara@x.com", "phone and email from the patients report"

print("--- 3. Ann arrives (Arrived): Treatment Started, value = the appointment's procedures ($202 + $55)")
ox.apts[101]["status"] = "Arrived"
oryx_sync.poll_recent(ox, g)
assert stage("L_ANN") == "S_TREAT" and value("L_ANN") == 257.0, (stage("L_ANN"), value("L_ANN"))

print("--- 4. checked out complete: the value becomes what was completed ($202; the $55 wasn't done)")
ox.apts[101]["status"] = "CheckedoutCompleted"
ox.procs[9001]["status"] = "Completed"; ox.procs[9002]["status"] = "Not Completed"
oryx_sync.poll_recent(ox, g)
assert stage("L_ANN") == "S_TREAT" and value("L_ANN") == 202.0, (stage("L_ANN"), value("L_ANN"))
assert any(f.get("fieldValueArray") == ["11113 Preventative - $202.00"] for f in g.opps["L_ANN"]["customFields"]), \
    g.opps["L_ANN"]["customFields"]

print("--- 5. a card never moves back: Ann's next visit is booked -> still Treatment Started")
ox.book(104, 1, soon + timedelta(days=7), procs=[9005]); ox.proc(9005, 1, 90.0)
oryx_sync.poll_once(ox, g)
assert stage("L_ANN") == "S_TREAT", stage("L_ANN")

print("--- 6. a lead whose appointment disappears AFTER its start time -> No Show")
ox.patient(4, "Ben", "Missed", "4165550004", "ben@x.com")
g.lead("L_BEN", "C_BEN", "Ben", "Missed", "ben@x.com", "4165550004", stage="S_LEAD2")
earlier = now - timedelta(hours=2)
ox.book(105, 4, earlier, procs=[]); oryx_sync.poll_once(ox, g)
assert stage("L_BEN") == "S_BOOKED", stage("L_BEN")
del ox.apts[105]
oryx_sync.poll_once(ox, g)
assert stage("L_BEN") == "S_NOSHOW", stage("L_BEN")

print("--- 7. a lead whose appointment disappears BEFORE its start time (cancelled) -> card stays, not No Show")
ox.patient(5, "Cara", "Cancels", "4165550005", "cara@x.com")
g.lead("L_CARA", "C_CARA", "Cara", "Cancels", "cara@x.com", "4165550005")
ox.book(106, 5, soon + timedelta(days=3)); oryx_sync.poll_once(ox, g)
assert stage("L_CARA") == "S_BOOKED"
del ox.apts[106]
oryx_sync.poll_recent(ox, g)          # a quick look that misses it turns into a full look before deciding
assert stage("L_CARA") == "S_BOOKED" and "L_CARA" in g.opps, stage("L_CARA")

print("--- 8. Oryx's own No Show status (if the report ever sends it) -> No Show too")
ox.patient(6, "Dan", "Noshow", "4165550006", "dan@x.com")
g.lead("L_DAN", "C_DAN", "Dan", "Noshow", "dan@x.com", "4165550006")
ox.book(107, 6, now - timedelta(hours=1)); oryx_sync.poll_once(ox, g)
assert stage("L_DAN") == "S_BOOKED"
ox.apts[107]["status"] = "NoShow"
oryx_sync.poll_once(ox, g)
assert stage("L_DAN") == "S_NOSHOW", stage("L_DAN")

print("--- 9. a baseline regular who later gets a lead card is then followed")
xopp = [o for o in g.opps.values() if g.contacts.get(o["contactId"], {}).get("firstName") == "Xavier"]
assert not xopp
g.lead("L_XAV", "C_XAV", "Xavier", "Regular", "xav@x.com", "4165550002")
ox.apts[102]["status"] = "Confirmed"
oryx_sync.poll_once(ox, g)
assert stage("L_XAV") == "S_BOOKED", stage("L_XAV")

print("--- 9b. a lead a workflow moved to the 'No Answer (Follow-up)' pipeline books: same card, back to Booked")
config.GHL_FOLLOWUP_PIPELINE_IDS = ["P_NOANSWER"]
ox.patient(8, "Nora", "Noanswer", "4165550008", "nora@x.com")
g.lead("L_NORA", "C_NORA", "Nora", "Noanswer", "nora@x.com", "4165550008", stage="S_FIRSTCALL", pipeline="P_NOANSWER")
n_before = len(g.opps)
ox.book(108, 8, soon + timedelta(days=4)); oryx_sync.poll_once(ox, g)
assert len(g.opps) == n_before, "no second card"
assert g.opps["L_NORA"]["pipelineId"] == "P" and stage("L_NORA") == "S_BOOKED", g.opps["L_NORA"]
assert json.load(open(handlers.CONTACTS_FILE))["C_NORA"]["status"] == "new", "a lead, so a new patient"
config.GHL_FOLLOWUP_PIPELINE_IDS = []

print("--- 10. ORYX_PIPELINE off: nothing touches the cards; ORYX_BLOCKS off: our blocks are taken off the calendar")
config.ORYX_PIPELINE = False
before = json.dumps(g.opps, sort_keys=True)
ox.apts[103]["status"] = "Arrived"
oryx_sync.poll_once(ox, g)
assert json.dumps(g.opps, sort_keys=True) == before, "pipeline off: no card changed"
config.ORYX_BLOCKS = False
oryx_sync.poll_once(ox, g)
assert not g.blocks, g.blocks
assert not json.load(open(oryx_sync.STATE_FILE))["apts"]
config.ORYX_BLOCKS = True

print("--- 11. reading a patient's visits for the value never reads the chair schedule day by day, and long ranges share one read")
n_sched = len([c for c in ox.calls if "/operatory/schedule/" in c])
ox._ranges.clear()
ox.get_appointments("2026-01-01", "2027-06-01", pat_num=1)
assert len([c for c in ox.calls if "/operatory/schedule/" in c]) == n_sched
n_apt = len([c for c in ox.calls if "/report/appointments/" in c])
ox.get_appointments("2026-03-01", "2027-06-01", pat_num=2); ox.get_appointments("2026-06-01", "2027-05-01", pat_num=3)
assert len([c for c in ox.calls if "/report/appointments/" in c]) == n_apt, "inside the wide read: no new read"
ox.get_appointments("2025-06-01", "2027-06-01", pat_num=2)
assert len([c for c in ox.calls if "/report/appointments/" in c]) == n_apt + 1, "reaching further: one wider read"

print("--- 12. procedures: one read since the oldest date covers later dates; older than 60 days isn't read")
n_proc = lambda: len([c for c in ox.calls if "/report/procedures/" in c])
before = n_proc()
assert ox._procedures_on((now - timedelta(days=90)).strftime("%Y-%m-%d")) == {} and n_proc() == before
ox._proc_index = None
ox._procedures_on((now - timedelta(days=20)).strftime("%Y-%m-%d"))
assert n_proc() == before + 1 and ox._proc_index[1] == (now - timedelta(days=20)).strftime("%Y-%m-%d")
ox._procedures_on((now - timedelta(days=5)).strftime("%Y-%m-%d")); ox._procedures_on(now.strftime("%Y-%m-%d"))
assert n_proc() == before + 1, "later dates come from the same read"
ox._procedures_on((now - timedelta(days=40)).strftime("%Y-%m-%d"))
assert n_proc() == before + 2 and ox._proc_index[1] == (now - timedelta(days=40)).strftime("%Y-%m-%d")

print("--- 12b. a visit from before the switch-on, since the card was made, counts in the value (Oct 6 card: 3 visits)")
config.ORYX_PIPELINE = True
ox.patient(10, "Mark", "Visits", "4165550010", "mark@x.com")
g.lead("L_MARK", "C_MARK", "Mark", "Visits", "mark@x.com", "4165550010", stage="S_LEAD1")
g.opps["L_MARK"]["createdAt"] = (now - timedelta(days=25)).strftime("%Y-%m-%dT09:00:00.000Z")
for aid, days, prid, fee in ((120, 15, 9120, 437.0), (121, 12, 9121, 271.0)):
    ox.book(aid, 10, (now - timedelta(days=days)).replace(hour=10, minute=0), status="CheckedoutCompleted", procs=[prid])
    ox.proc(prid, 10, fee, status="Completed")
ox.book(122, 10, now - timedelta(hours=3), status="CheckedoutCompleted", procs=[9122]); ox.proc(9122, 10, 1060.0, status="Completed")
ox._proc_index = None; ox._ranges.clear()
oryx_sync.poll_once(ox, g)
assert stage("L_MARK") == "S_TREAT" and value("L_MARK") == 1768.0, (stage("L_MARK"), value("L_MARK"))

print("--- 12c. cards valued before the fix are valued again once at start-up (raised, never lowered)")
g.opps["L_MARK"]["monetaryValue"] = 1331.0            # what the old 14-day rule had set
st0 = json.load(open(oryx_sync.STATE_FILE)); st0.pop("revalued", None); json.dump(st0, open(oryx_sync.STATE_FILE, "w"))
ox._proc_index = None; ox._ranges.clear()
oryx_sync.poll_once(ox, g)
assert value("L_MARK") == 1768.0, value("L_MARK")
g.opps["L_MARK"]["monetaryValue"] = 1331.0
oryx_sync.poll_once(ox, g)
assert value("L_MARK") == 1331.0, "only once (the revaluation is done)"
g.opps["L_MARK"]["monetaryValue"] = 1768.0

print("--- 13. a wrong stage setting, corrected afterwards: the appointments are done again (cards not left behind)")
config.ORYX_PIPELINE = True
ox.patient(9, "Ola", "Fixlater", "4165550009", "ola@x.com")
g.lead("L_OLA", "C_OLA", "Ola", "Fixlater", "ola@x.com", "4165550009")
config.GHL_STAGE_ID_TREATMENT_STARTED = "S_WRONG"          # e.g. another clinic's stage id
_real_update = g.update_opportunity
def _strict(oid, **kw):
    if kw.get("stage_id") == "S_WRONG":
        raise http_error(400, {"message": "stageId must be one of the following values"})
    return _real_update(oid, **kw)
g.update_opportunity = _strict
ox.book(109, 9, now - timedelta(hours=1), status="CheckedoutCompleted"); oryx_sync.poll_once(ox, g)
assert stage("L_OLA") == "S_BOOKED", stage("L_OLA")
config.GHL_STAGE_ID_TREATMENT_STARTED = "S_TREAT"          # corrected in the settings (the server restarts)
oryx_sync.poll_once(ox, g)
assert stage("L_OLA") == "S_TREAT", stage("L_OLA")
g.update_opportunity = _real_update

print("--- 14. the start-up stage check names a stage setting that isn't in the clinic's pipeline")
import io, contextlib
config.GHL_STAGE_ID_TREATMENT_STARTED = "S_OTHER_CLINIC"
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    assert handlers.check_stage_settings(g) is False
assert "GHL_STAGE_ID_TREATMENT_STARTED = S_OTHER_CLINIC is NOT a stage" in buf.getvalue(), buf.getvalue()
config.GHL_STAGE_ID_TREATMENT_STARTED = "S_TREAT"
with contextlib.redirect_stdout(io.StringIO()):
    assert handlers.check_stage_settings(g) is True

print("--- 15. renamed status tags: the new name is written, the old 'od ...' name is still understood")
config.GHL_TAG_NEW_PATIENT = "sync new patient"
assert handlers._tagged_statuses(["sync new patient"]) == {"new"}
assert handlers._tagged_statuses(["OD New Patient"]) == {"new"}, "an old tag still counts"
calls = []
class _G:
    def add_contact_tags(self, cid, tags): calls.append(tags)
handlers.remember_status(_G(), "C1", "new", tags=["od new patient"])
assert calls == [], "already tagged (old name): nothing added"
handlers.remember_status(_G(), "C2", "new", tags=[])
assert calls == [["sync new patient"]], calls
del config.GHL_TAG_NEW_PATIENT

print("--- 16. VALUE_PATIENTS = all: an existing patient's card gets its visit's value, and stays in Existing Patient")
config.ORYX_PIPELINE = True
config.VALUE_PATIENTS = "all"
ox.patient(11, "Ed", "Regular", "4165550011", "ed@x.com")
ox.book(130, 11, now - timedelta(hours=2), status="Confirmed", procs=[9130]); ox.proc(9130, 11, 150.0)
oryx_sync.poll_once(ox, g)
ed = [o for o in g.opps.values() if g.contacts.get(o["contactId"], {}).get("firstName") == "Ed"][0]
assert ed["pipelineStageId"] == "S_EXIST" and float(ed["monetaryValue"] or 0) == 0.0
ox.apts[130]["status"] = "CheckedoutCompleted"; ox.procs[9130]["status"] = "Completed"
oryx_sync.poll_once(ox, g)
assert ed["pipelineStageId"] == "S_EXIST" and float(ed["monetaryValue"]) == 150.0, (ed["pipelineStageId"], ed["monetaryValue"])
print("    ... and with the default (new patients only) an existing patient's card stays at $0")
config.VALUE_PATIENTS = "new"
ox.patient(12, "Fay", "Regular", "4165550012", "fay@x.com")
ox.book(131, 12, now - timedelta(hours=2), status="Confirmed", procs=[9131]); ox.proc(9131, 12, 90.0)
oryx_sync.poll_once(ox, g)
ox.apts[131]["status"] = "CheckedoutCompleted"; ox.procs[9131]["status"] = "Completed"
oryx_sync.poll_once(ox, g)
fay = [o for o in g.opps.values() if g.contacts.get(o["contactId"], {}).get("firstName") == "Fay"][0]
assert fay["pipelineStageId"] == "S_EXIST" and float(fay["monetaryValue"] or 0) == 0.0, fay

print("--- 17. a lead seen before the switch-on (visit since the card was made) is moved to Treatment Started at start-up")
config.ORYX_PIPELINE = True
ox.patient(13, "Pia", "Seenbefore", "4165550013", "pia@x.com")
g.lead("L_PIA", "C_PIA", "Pia", "Seenbefore", "pia@x.com", "4165550013", stage="S_BOOKED")
g.opps["L_PIA"]["createdAt"] = (now - timedelta(days=9)).strftime("%Y-%m-%dT09:00:00.000Z")
ox.book(140, 13, (now - timedelta(days=5)).replace(hour=10, minute=0), status="CheckedoutCompleted", procs=[9140])
ox.proc(9140, 13, 266.0, status="Completed")
ox.book(141, 13, soon + timedelta(days=10), procs=[])        # her next visit, booked: what links her card
oryx_sync.poll_once(ox, g)
assert stage("L_PIA") == "S_BOOKED", stage("L_PIA")
st0 = json.load(open(oryx_sync.STATE_FILE)); st0.pop("revalued", None); json.dump(st0, open(oryx_sync.STATE_FILE, "w"))
ox._proc_index = None; ox._ranges.clear()
oryx_sync.poll_once(ox, g)
assert stage("L_PIA") == "S_TREAT" and value("L_PIA") == 266.0, (stage("L_PIA"), value("L_PIA"))
yara_opp = [o for o in g.opps.values() if g.contacts.get(o["contactId"], {}).get("firstName") == "Yara"][0]
assert yara_opp["pipelineStageId"] == "S_EXIST", "an existing patient keeps their stage"

print("--- 18. a patient whose Oryx record is older than their card (came back via the website form) is EXISTING")
config.ORYX_PIPELINE = True
ox.patient(14, "Pra", "Returning", "4165550014", "pra@x.com", created="2021-03-20T14:00:00Z")
g.lead("L_PRA", "C_PRA", "Pra", "Returning", "pra@x.com", "4165550014", stage="S_LEAD2")
g.opps["L_PRA"]["createdAt"] = (now - timedelta(days=8)).strftime("%Y-%m-%dT16:23:00.000Z")
ox._directory_at[1] = 0.0
ox.book(150, 14, now - timedelta(hours=3), status="CheckedoutCompleted", procs=[9150]); ox.proc(9150, 14, 266.0, status="Completed")
oryx_sync.poll_once(ox, g)
assert stage("L_PRA") == "S_EXIST", stage("L_PRA")
assert handlers.contact_status(g, "C_PRA") == "existing"
assert not any("new patient" in x or x == "od lead" for x in g.contacts["C_PRA"]["tags"]), g.contacts["C_PRA"]["tags"]
print("    ... a real new lead (Oryx record made AFTER the card) stays new and moves to Treatment Started")
ox.patient(15, "Nia", "Brandnew", "4165550015", "nia@x.com", created=now.strftime("%Y-%m-%dT08:00:00Z"))
g.lead("L_NIA", "C_NIA", "Nia", "Brandnew", "nia@x.com", "4165550015", stage="S_LEAD2")
g.opps["L_NIA"]["createdAt"] = (now - timedelta(days=3)).strftime("%Y-%m-%dT10:00:00.000Z")
ox._directory_at[1] = 0.0
ox.book(151, 15, now - timedelta(hours=2), status="CheckedoutCompleted", procs=[9151]); ox.proc(9151, 15, 120.0, status="Completed")
oryx_sync.poll_once(ox, g)
assert stage("L_NIA") == "S_TREAT", stage("L_NIA")
print("    ... and a card that was already moved to Treatment Started is put right at start-up")
ox.patient(16, "Rex", "Oldtimer", "4165550016", "rex@x.com", created="2020-01-10T10:00:00Z")
g.lead("L_REX", "C_REX", "Rex", "Oldtimer", "rex@x.com", "4165550016", stage="S_LEAD1")
g.opps["L_REX"]["createdAt"] = (now - timedelta(days=6)).strftime("%Y-%m-%dT10:00:00.000Z")
config.EXISTING_IF_PATIENT_BEFORE_CARD = False                # as before this rule existed
ox._directory_at[1] = 0.0
ox.book(152, 16, now - timedelta(hours=1), status="CheckedoutCompleted", procs=[9152]); ox.proc(9152, 16, 80.0, status="Completed")
oryx_sync.poll_once(ox, g)
assert stage("L_REX") == "S_TREAT"
config.EXISTING_IF_PATIENT_BEFORE_CARD = True
st0 = json.load(open(oryx_sync.STATE_FILE)); st0.pop("revalued", None); json.dump(st0, open(oryx_sync.STATE_FILE, "w"))
oryx_sync.poll_once(ox, g)
assert stage("L_REX") == "S_EXIST", stage("L_REX")

print("\nORYX PIPELINE TESTS PASSED")

"""Whole jobs (Dec 22): on a computer where the clinic gave its own Open Dental sign-in, Open Dental itself does the writes.
The whole way, with the real server code, relay and clinic program: a GHL booking becomes ONE job on the clinic's computer
(patient, time, chair and procedures together), and moves, confirmations, cancellations, procedures, birthdates and missing
phone numbers go the same way. Only GHL and Open Dental are stand-ins. No network.   Run: python test_whole_jobs.py
"""
import json
import os
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "agent"))
TMP = tempfile.mkdtemp()
import requests  # noqa: E402
import config  # noqa: E402

config.OPENDENTAL_DEVELOPER_KEY, config.OPENDENTAL_CUSTOMER_KEY = "DEV", "CUST"
config.OPENDENTAL_BASE_URL = "https://api.opendental.com/api/v1"
config.OPENDENTAL_ROUTE, config.AGENT_TOKEN = "agent", "tok-123"
config.OPENDENTAL_DEFAULT_PROC_CODE, config.OPENDENTAL_BREAK_SEND_TO_UNSCHEDULED = "D0150", True
config.GHL_STAGE_ID_NEW_APPOINTMENT, config.GHL_PIPELINE_ID, config.VALUE_MODE = "S_BOOKED", "P", "payments"
config.GHL_STAGE_ID_TREATMENT_STARTED, config.GHL_STAGE_ID_NO_SHOW = "S_TREAT", "S_NOSHOW"
config.CALENDAR_MAP = [{"ghl_calendar_id": "CAL1", "op": 1, "prov": 1}, {"ghl_calendar_id": "CAL2", "op": 2, "prov": 2}]
config.GHL_TIMEZONE, config.GHL_TIMEZONE_OFFSET = "", "+03:00"
import webhook_server as ws  # noqa: E402
import calendar_sync as cs  # noqa: E402
import handlers  # noqa: E402
import problems  # noqa: E402
import profound_agent as pa  # noqa: E402
import hidden_od  # noqa: E402
from pms.opendental import relay  # noqa: E402
from pms.opendental.client import OpenDentalClient  # noqa: E402

cs.BLOCKS_FILE = os.path.join(TMP, "block_map.json")
handlers.CONTACTS_FILE = os.path.join(TMP, "contacts.json")
handlers.MAP_FILE = os.path.join(TMP, "apt_map.json")
problems.FILE = os.path.join(TMP, "problems.json")
pa.HERE = TMP
relay.LONG_POLL_SECONDS = 1
failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


def http404():
    r = requests.Response(); r.status_code = 404
    return requests.HTTPError(response=r)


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


class Resp:
    def __init__(self, code, body, text=None):
        self.status_code, self._b = code, body
        self.text = json.dumps(body) if text is None else text
        self.headers = {"content-type": "application/json"}

    def json(self):
        return self._b

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code), response=self)


class Clinic:
    """The clinic's computer: Open Dental's data, its read-only answers, and ProfoundOD.exe's jobs."""
    def __init__(self):
        self.pats = {10: {"PatNum": 10, "FName": "Ann", "LName": "Existing", "Email": "a@x.com", "WirelessPhone": "5551110001",
                          "HmPhone": "", "WkPhone": "", "Birthdate": "1980-01-01"}}
        self.appts, self.procs, self.jobs, self.raw, self.n = {}, {}, [], [], 100
        self.answer = None            # an answer to give instead of doing the job
        self.http = ws.app.test_client()
        self.quick = {"D0150", "D1110"}

    # what the agent's requests.Session does
    def request(self, method, url, params=None, json=None, headers=None, timeout=None):
        base = "http://127.0.0.1:30223/api/v1"
        if url.startswith(base):
            path, params = url[len(base):], params or {}
            if method != "GET":
                self.raw.append((method, path))
                return Resp(500, {})
            if path == "/appointments":
                rows = [dict(a) for a in self.appts.values()]
                if params.get("PatNum"):
                    rows = [a for a in rows if str(a["PatNum"]) == str(params["PatNum"])]
                return Resp(200, rows if not int(params.get("Offset") or 0) else [])
            if path.startswith("/appointments/"):
                a = self.appts.get(int(path.rsplit("/", 1)[1]))
                return Resp(200, dict(a)) if a else Resp(404, {})
            if path.startswith("/patients/"):
                p = self.pats.get(int(path.rsplit("/", 1)[1]))
                return Resp(200, dict(p)) if p else Resp(404, {})
            if path == "/patients":
                return Resp(200, [dict(p) for p in self.pats.values()
                                  if (params.get("Email") and p["Email"] == params["Email"])
                                  or (params.get("Phone") and p["WirelessPhone"] == params["Phone"])])
            if path == "/procedurelogs":
                n = int(params.get("AptNum") or 0)
                return Resp(200, [{"AptNum": n, "procCode": c, "ProcStatus": "TP", "ProcNum": i} for i, c in
                                  enumerate(self.procs.get(n, []))])
            return Resp(200, [])
        r = self.http.open(url[len("http://srv"):].replace("/c/demo", ""), method=method, json=json, headers=headers,
                           query_string=params)
        return Resp(r.status_code, r.get_json(silent=True), text=r.get_data(as_text=True))

    def get(self, url, **kw):
        kw.pop("stream", None)
        return self.request("GET", url, **kw)

    def post(self, url, **kw):
        return self.request("POST", url, **kw)

    # what ProfoundOD.exe job does (the rules of ProfoundODJob.cs)
    def job(self, f):
        f = {k: v for k, v in f.items() if v not in (None, "")}
        self.jobs.append(f)
        a = self.answer
        if a is not None:
            self.answer = None
            return a(self, f) if callable(a) else dict({"apt": 0, "pat": 0, "changed": False, "why": ""}, **a)
        return self.do(f)

    def do(self, f):
        def ans(result, apt=0, pat=0, why=""):
            return {"result": result, "apt": apt, "pat": pat, "changed": result == "done", "why": why}
        do, apt = f["do"], int(f.get("apt") or 0)
        when = f"{f.get('date')} {f.get('time')}:00"
        if do in ("book", "new_patient"):
            pat = int(f.get("pat") or 0)
            if do == "new_patient":
                same = [p for p in self.pats.values() if (p["FName"], p["LName"]) == (f["first"], f["last"])
                        and (p["WirelessPhone"] == f.get("phone") or p["Email"] == f.get("email"))]
                pat = same[0]["PatNum"] if same else 0
            there = [a for a in self.appts.values() if a["PatNum"] == pat and a["AptDateTime"] == when
                     and a["Op"] == int(f["chair"]) and a["AptStatus"] == "Scheduled"]
            if there:
                return ans("already", there[0]["AptNum"], pat)
            if f.get("double") != "yes" and any(a["Op"] == int(f["chair"]) and a["AptDateTime"] == when and a["AptStatus"] == "Scheduled"
                                                for a in self.appts.values()):
                return ans("refused", why="that time is taken")
            if not pat:
                self.n += 1
                pat = self.n
                self.pats[pat] = {"PatNum": pat, "FName": f["first"], "LName": f["last"], "Email": f.get("email", ""),
                                  "WirelessPhone": f.get("phone", ""), "HmPhone": "", "WkPhone": "",
                                  "Birthdate": f.get("birthdate") or "0001-01-01"}
            self.n += 1
            self.appts[self.n] = {"AptNum": self.n, "PatNum": pat, "AptDateTime": when, "Op": int(f["chair"]),
                                  "Pattern": f["pattern"], "AptStatus": "Scheduled", "Confirmed": 19, "confirmed": "Unconfirmed",
                                  "IsNewPatient": f.get("new")}
            self.procs[self.n] = [c if c in self.quick else "EXAM" for c in f["codes"].split()]
            return ans("done", self.n, pat)
        if do == "details":
            p = self.pats[int(f["pat"])]
            for k, col in (("phone", "WirelessPhone"), ("email", "Email"), ("birthdate", "Birthdate")):
                if f.get(k):
                    p[col] = f[k]
            return ans("done", 0, p["PatNum"])
        a = self.appts.get(apt)
        if not a:
            return ans("refused", why="there's no appointment")
        if do == "move":
            if a["AptStatus"] == "UnschedList" and not f.get("chair"):
                return ans("refused", why="needs a chair")
            a.update(AptDateTime=when, AptStatus="Scheduled", Op=int(f.get("chair") or a["Op"]))
            if f.get("keep"):
                a["Confirmed"] = int(f["keep"])
            if f.get("pattern"):
                a["Pattern"] = f["pattern"]
        elif do == "confirm":
            a.update(Confirmed=21, confirmed=f["status"])
        elif do == "break":
            if a["AptStatus"] in ("Broken", "UnschedList"):
                return ans("already", apt, a["PatNum"])
            a["AptStatus"] = "UnschedList" if f["then"] == "unscheduled" else "Broken"
        elif do == "procedures":
            self.procs[apt] = f["codes"].split()
        return ans("done", apt, a["PatNum"])


class FromWorld:
    """The database reader (od_db.Reader), answered by the stand-in Open Dental above."""
    def __init__(self, world):
        self.w = world

    def answer(self, method, path, params=None, body=None):
        r = self.w.request(method, "http://127.0.0.1:30223/api/v1" + path, params=params or {}, json=body, headers={"Authorization": "ODFHIR DEV/CUST"})
        return r.status_code, r.json()

    def now(self):
        return pa.stamp(datetime.now())

    def _all(self, **params):
        rows, page = [], [1]
        while page:
            page = self.answer("GET", "/appointments", dict(params, Offset=len(rows)))[1]
            rows += page
        return rows

    def changed_since(self, since):
        return [(r["AptNum"], r["DateTStamp"]) for r in self._all(DateTStamp=since)], self.now()

    def window(self, a, b):
        return {r["AptNum"] for r in self._all(dateStart=a, dateEnd=b)}

    def exists(self, n):
        return self.answer("GET", f"/appointments/{n}")[0] == 200

    def operatories(self, p):
        return self.answer("GET", "/operatories")[1]

    def grants(self):
        return ["GRANT SELECT ON `opendental`.* TO `profound_ro`@`localhost`"]


clinic = Clinic()
os.makedirs(os.path.join(TMP, "od"))
for name in (hidden_od.EXE,) + hidden_od.SIGN_INS:
    open(os.path.join(TMP, "od", name), "w").write("x")
CFG = dict(pa.DEFAULTS, server="http://srv", clinic="demo", agent_token="tok-123", developer_key="DEV", customer_key="CUST")
agent = pa.Agent(CFG, http=clinic)
agent.hidden.job = clinic.job
agent.reader = FromWorld(clinic)


def poll():
    while not agent.stop.is_set():
        try:
            agent.jobs_once(wait=1)
        except Exception as e:
            print("poll:", type(e).__name__, e)
            time.sleep(0.2)


threading.Thread(target=poll, daemon=True).start()
time.sleep(0.5)
od, ghl = OpenDentalClient(), GHL()
real = [requests.get, requests.post, requests.put, requests.delete]
cloud = []
for m in ("get", "post", "put", "delete"):
    setattr(requests, m, lambda url, _m=m, **kw: cloud.append((_m, url)) or Resp(500, {}))


def day(n):
    return (datetime.now() + timedelta(days=n)).strftime("%Y-%m-%d")


def book(eid, contact, d, hour, cal="CAL1", minutes=30):
    end = datetime.strptime(f"{d} {hour}", "%Y-%m-%d %H:%M") + timedelta(minutes=minutes)
    ghl.events[eid] = ev(contact, cal, f"{d}T{hour}:00+03:00", end.strftime("%Y-%m-%dT%H:%M:%S+03:00"))
    cs.ghl_appointment_event(eid, ghl, od)


def jobs_of(do):
    return [j for j in clinic.jobs if j["do"] == do]


D = day(7)
ghl.contacts["CY"].update(phone="+15552223333", dateOfBirth="1990-05-06T00:00:00.000Z")
ghl.contacts["CX"].update(phone="+15551110001")

print("--- 1. the server knows how this computer writes")
check("a clinic with the program: whole jobs", relay.program_writes())

print("--- 2. a new patient books on the GHL calendar: one job, with everything")
book("E1", "CY", D, "09:00", minutes=45)
j = clinic.jobs[0] if clinic.jobs else {}
check("exactly one job, and no single change through the API", len(clinic.jobs) == 1 and clinic.raw == [])
check("it holds patient, time, chair, provider, length, New Patient and the procedure",
      (j.get("do"), j.get("first"), j.get("last"), j.get("phone"), j.get("email"), j.get("birthdate"), j.get("date"),
       j.get("time"), j.get("chair"), j.get("prov"), j.get("pattern"), j.get("new"), j.get("codes"))
      == ("new_patient", "Lee", "Lead", "5552223333", "l@x.com", "1990-05-06", D, "09:00", 1, 1, "X" * 9, "yes", "D0150"))
apt = cs._state()["ghl"].get("E1", {}).get("apt_num")
known = handlers.load_contacts().get("CY") or {}
check("the booking is linked to the appointment, the contact to the patient (a new one)",
      apt in clinic.appts and known.get("pat_num") == clinic.appts[apt]["PatNum"] and known.get("status") == "new")

print("--- 3. a known patient books: book, with their number")
clinic.jobs.clear()
book("E2", "CX", D, "10:00")
check("one booking job for patient 10, not marked new",
      len(clinic.jobs) == 1 and clinic.jobs[0]["do"] == "book" and clinic.jobs[0]["pat"] == 10 and clinic.jobs[0]["new"] == "no")
apt2 = cs._state()["ghl"]["E2"]["apt_num"]

print("--- 3b. (Dec 23) a new patient sharing a family member's phone: GHL has it on the other contact only, Open Dental gets it")
import scheduler  # noqa: E402
form = {"phone": "+15551110001", "email": "sam@x.com"}
check("kept only what the contact couldn't get", scheduler._typed_only(form, {"foreign": {"phone"}, "phone_kept": False, "email_kept": True}) == {"phone": "+15551110001"}
      and scheduler._typed_only(form, {"foreign": set(), "phone_kept": True, "email_kept": True}) == {}
      and scheduler._typed_only(form, {"phone_kept": False, "email_kept": False}) == form)
ghl.contacts["CS"] = {"firstName": "Sam", "lastName": "Sharing", "email": "sam@x.com", "phone": ""}
c_ = handlers.load_contacts()
c_["CS"] = {"gender": "Male", "typed": {"phone": "+15551110001", "email": "other@x.com"}}
handlers.save_contacts(c_)
clinic.jobs.clear()
book("ES", "CS", D, "07:00")
check("a patient of their own, with the phone typed on the form; what GHL has (the email) wins",
      [(x["do"], x.get("phone"), x.get("email"), x.get("first")) for x in clinic.jobs] == [("new_patient", "5551110001", "sam@x.com", "Sam")])
sam = handlers.load_contacts()["CS"]
check("linked to their own contact, and the typed phone is forgotten again", sam.get("pat_num") not in (None, 10) and "typed" not in sam)
clinic.jobs.clear()

print("--- 4. moved, confirmed and cancelled in GHL")
clinic.jobs.clear()
ghl.events["E2"].update(startTime=f"{D}T11:00:00+03:00", endTime=f"{D}T11:30:00+03:00")
cs.ghl_appointment_event("E2", ghl, od)
check("the move is one job and the appointment is at its new time", clinic.jobs[0]["do"] == "move"
      and clinic.jobs[0]["time"] == "11:00" and clinic.appts[apt2]["AptDateTime"] == f"{D} 11:00:00")
check("the program held it only during the move", agent.moves.moves == {} and apt2 in agent.pending_changed)
clinic.jobs.clear()
od.set_confirmed(apt2, "Confirmed")
check("confirmed", clinic.jobs == [{"do": "confirm", "apt": apt2, "status": "Confirmed"}])
clinic.jobs.clear()
ghl.events["E2"]["appointmentStatus"] = "cancelled"
cs.ghl_appointment_event("E2", ghl, od)
check("cancelled: broken as Cancelled, to the Unscheduled List", clinic.jobs[0]["do"] == "break"
      and (clinic.jobs[0]["type"], clinic.jobs[0]["then"]) == ("Cancelled", "unscheduled"))

print("--- 5. Open Dental isn't ready: the booking waits, then goes in once")
clinic.jobs.clear()
clinic.answer = {"result": "retry", "why": "no Open Dental is kept running"}
try:
    book("E3", "CX", D, "13:00")
    err = None
except Exception as e:
    err = e
check("treated as an outage (it waits; not \"Sync failed\")", err is not None and ws.od_unavailable(err) and cs._od_cannot_write(err))
check("on the Problems screen as waiting", "waiting:E3" in problems._load())
cs.ghl_appointment_event("E3", ghl, od)
check("written on the next try, and off the Problems screen",
      cs._state()["ghl"]["E3"]["apt_num"] in clinic.appts and "waiting:E3" not in problems._load())

print("--- 6. the answer got lost after Open Dental saved it: no second patient, no second appointment")
ghl.contacts["CZ"] = {"firstName": "Zoe", "lastName": "Lost", "email": "z@x.com", "phone": "+15554445555"}


def lost(c, f):
    c.do(f)
    return {"result": "retry", "apt": 0, "pat": 0, "changed": False, "why": "lost"}


clinic.answer = lost
pats, apts = len(clinic.pats), len(clinic.appts)
try:
    book("E4", "CZ", D, "14:00")
except requests.ConnectionError:
    pass
cs.ghl_appointment_event("E4", ghl, od)
check("one patient and one appointment", len(clinic.pats) == pats + 1 and len(clinic.appts) == apts + 1)
check("still known as a new patient that came through us", handlers.load_contacts()["CZ"]["status"] == "new")
check("the GHL booking stands", ghl.events["E4"]["appointmentStatus"] == "confirmed" and "E4" in cs._state()["ghl"])

print("--- 7. the patient was made but the appointment wasn't: the next step books it")
ghl.contacts["CH"] = {"firstName": "Hal", "lastName": "Half", "email": "h@x.com", "phone": "+15556667777"}


def half(c, f):
    c.n += 1
    c.pats[c.n] = {"PatNum": c.n, "FName": "Hal", "LName": "Half", "Email": "h@x.com", "WirelessPhone": "5556667777",
                   "HmPhone": "", "WkPhone": "", "Birthdate": "0001-01-01"}
    return {"result": "unfinished", "apt": 0, "pat": c.n, "changed": True, "why": "stopped"}


clinic.jobs.clear()
clinic.answer = half
book("E5", "CH", D, "15:00")
check("new_patient, then book for that patient", [x["do"] for x in clinic.jobs] == ["new_patient", "book"]
      and sum(p["LName"] == "Half" for p in clinic.pats.values()) == 1 and "E5" in cs._state()["ghl"])

print("--- 8. the time was taken in Open Dental at the last moment")
clinic.answer = {"result": "refused", "why": "that time is taken"}
try:
    book("E6", "CX", D, "16:00")
    err = None
except Exception as e:
    err = e
check("said as a refusal, not an outage", isinstance(err, requests.HTTPError) and not ws.od_unavailable(err)
      and "taken" in str(err))
clinic.appts[900] = {"AptNum": 900, "PatNum": 77, "AptDateTime": f"{D} 16:00:00", "Op": 1, "Pattern": "XXXXXX", "AptStatus": "Scheduled"}
cs.ghl_appointment_event("E6", ghl, od)
check("tried again: the slot is seen as taken and the GHL booking yields", ghl.events["E6"]["appointmentStatus"] == "cancelled")

print("--- 8a. (Dec 26) the front desk saves an appointment at that time while the program is adding the online one")


def desk_first(c, f):
    """The rules of ProfoundODJob.cs: the last look before Save sees it. A new patient is in Open Dental already by then."""
    pat = 0
    if f["do"] == "new_patient":
        c.n += 1
        pat = c.n
        c.pats[pat] = {"PatNum": pat, "FName": f["first"], "LName": f["last"], "Email": f.get("email", ""), "WirelessPhone": f.get("phone", ""),
                       "HmPhone": "", "WkPhone": "", "Birthdate": "0001-01-01"}
    return {"result": "taken", "apt": 0, "pat": pat, "changed": bool(pat), "why": "4:30 PM in Operatory 1 isn't free for 30 minutes any more"}


ghl.contacts["CT"] = {"firstName": "Tess", "lastName": "Taken", "email": "tess@x.com", "phone": "+15553330011"}
clinic.answer = desk_first
clinic.jobs.clear()
n = len(clinic.appts)
book("E6b", "CT", D, "17:00")
check("no error, one job only (nothing is tried again), no appointment", [x["do"] for x in clinic.jobs] == ["new_patient"] and len(clinic.appts) == n)
check("the GHL booking is cancelled and the clinic is told", ghl.events["E6b"]["appointmentStatus"] == "cancelled" and "E6b" not in cs._state()["ghl"]
      and cs.problems._load()["waited_taken:E6b"]["about"]["how"] == "just")


def by_hand(eid, contact, d, hour):
    """Somebody of the clinic books it on GHL's own calendar page."""
    end = datetime.strptime(f"{d} {hour}", "%Y-%m-%d %H:%M") + timedelta(minutes=30)
    ghl.events[eid] = dict(ev(contact, "CAL1", f"{d}T{hour}:00+03:00", end.strftime("%Y-%m-%dT%H:%M:%S+03:00")),
                           createdBy={"userId": "U1", "source": "calendar_page"})
    cs.ghl_appointment_event(eid, ghl, od)


for k_, c_ in (("CS1", "Sara"), ("CS2", "Stella")):
    ghl.contacts[k_] = {"firstName": c_, "lastName": "Staffbooked", "email": f"{k_}@x.com", "phone": "+155533300" + str(20 + len(c_))}
clinic.jobs.clear()
by_hand("E6s", "CS1", D, "16:00")
check("(Dec 29) booked by hand in GHL on a taken time: it goes in next to the other one, and the program is told it may",
      clinic.jobs[-1].get("double") == "yes" and "E6s" in cs._state()["ghl"] and ghl.events["E6s"]["appointmentStatus"] != "cancelled")
clinic.answer = desk_first
clinic.jobs.clear()
by_hand("E6t", "CS2", D, "17:00")
made = [x for x in clinic.jobs if x["do"] in ("new_patient", "book")]
check("...also when the time was taken while the program was adding it: tried once more right away, one patient record",
      [x.get("double") for x in made] == [None, "yes"] and "E6t" in cs._state()["ghl"] and "waited_taken:E6t" not in cs.problems._load()
      and sum(p_["FName"] == "Stella" for p_ in clinic.pats.values()) == 1)
for eid_ in ("E6s", "E6t"):
    clinic.appts.pop(cs._state()["ghl"][eid_]["apt_num"], None)
check("the agent passes this answer on", "taken" in hidden_od.RESULTS)
clinic.jobs.clear()
od.break_appointment(900, send_to_unscheduled_list=True, because="taken")
check("why an appointment is taken off goes along, for the screen message", clinic.jobs[-1].get("because") == "taken")
mark = open(os.path.join("agent", "odbridge", "ProfoundODMark.cs"), encoding="utf-8").read()
save = mark.index("PressButton(save);")
look = mark.rindex("JustTaken()", 0, save)
check("the program's last look comes after filling in, right before Save", mark.rindex("FillAppointment(found, true)", 0, save) < look and save - look < 900)
sql = mark[mark.index("static bool TakenBySomebodyElse"):]
sql = sql[:sql.index("return false;")]
check("it asks the database for other patients' real appointments in that chair", "AND Op=" in sql and "PatNum<>" in sql and "AptStatus IN (1,2,4)" in sql)

# (Dec 27) "it took too much time in almost there phase": 10 s for a window that never came, and more
steps = mark[mark.index("for (int round = 0; round <"):mark.index("List<string> left = NewAppointments(before[1]);")]
check("a taken time is noticed before a patient is added or picked, and before anything is filled in",
      steps.index('if (bookMode && !pressed && JustTaken()) newPatStopped = newPatMode;') < min(steps.index("AddNewTestPatient("), steps.index("SelectTestPatient("))
      and "!timeTaken && newPatMode && !pressed" in steps and "!timeTaken && pressMode && !newPatMode && !pressed" in steps
      and steps.rindex("JustTaken()", 0, steps.index("FillAppointment(found, true)")) > steps.index('StartsWith("Edit Appointment")'))
check("then it ends quickly: no long wait for another window, no reading of the closed one, no fixed pause",
      "if (editSaved || timeTaken)" in steps and "timeTaken ? 2 : 10" in steps and "if (bookMode && !Details && !timeTaken) Describe(" in steps
      and "else if (timeTaken) Until(" in steps and "Sleep(1500);\n                    Say(\"OK   Closed" not in steps)

print("--- 8c. (Dec 27) a chair where the clinic allows double booking")
ghl.contacts["CD"] = {"firstName": "Dana", "lastName": "Double", "email": "dana@x.com", "phone": "+15553330022"}
clinic.appts[901] = {"AptNum": 901, "PatNum": 77, "AptDateTime": f"{D} 08:00:00", "Op": 1, "Pattern": "XXXXXX", "AptStatus": "Scheduled"}
config.DOUBLE_BOOK_OPS = [1]
clinic.jobs.clear()
book("E6c", "CD", D, "08:00")
link = cs._state()["ghl"].get("E6c") or {}
check("the online booking is written next to the one that's there, and both stay", clinic.jobs[-1].get("double") == "yes"
      and clinic.appts.get(link.get("apt_num"), {}).get("AptDateTime") == f"{D} 08:00:00" and clinic.appts[901]["AptStatus"] == "Scheduled"
      and ghl.events["E6c"]["appointmentStatus"] != "cancelled")
clinic.jobs.clear()
od.update_appointment(link["apt_num"], f"{D} 08:30:00")
check("a move there says it too", clinic.jobs[-1]["do"] == "move" and clinic.jobs[-1].get("double") == "yes")
config.DOUBLE_BOOK_OPS = [2]
od.update_appointment(link["apt_num"], f"{D} 08:00:00")
check("(Dec 29) onto a taken time in a chair that doesn't allow it: the move says it may too", clinic.jobs[-1]["do"] == "move" and clinic.jobs[-1].get("double") == "yes")
od.update_appointment(link["apt_num"], f"{D} 08:30:00")
check("...but not to a free time", clinic.jobs[-1]["do"] == "move" and "double" not in clinic.jobs[-1])
od.update_appointment(link["apt_num"], f"{D} 07:30:00", pattern="X" * 12)
check("...the new length counts", clinic.jobs[-1].get("double") == "yes")
had = dict(clinic.appts[link["apt_num"]])
od.update_appointment(link["apt_num"], had["AptDateTime"], op=2)
check("(Dec 29) to another chair: the program is told which, and that chair's switch counts", clinic.jobs[-1]["do"] == "move" and str(clinic.jobs[-1].get("chair")) == "2"
      and clinic.jobs[-1].get("double") == "yes" and clinic.appts[link["apt_num"]]["Op"] == 2)
od.update_appointment(link["apt_num"], f"{D} 06:30:00", op=1)
od.update_appointment(link["apt_num"], f"{D} 06:00:00", op=2)
check("...at a free time too: it's the new chair's switch that is asked", clinic.jobs[-1].get("double") == "yes")
od.update_appointment(link["apt_num"], had["AptDateTime"], op=1)
od.update_appointment(link["apt_num"], had["AptDateTime"])
check("...and no chair is named when it stays in its own", not clinic.jobs[-1].get("chair"))
del config.DOUBLE_BOOK_OPS
move_cs = open(os.path.join("agent", "odbridge", "ProfoundODMove.cs"), encoding="utf-8").read()
check("a new one next to another is made at the chair's edge, which Open Dental keeps free, never in the middle",
      "bookDouble ? g.NewSpotX(chair)" in mark and "if (bookDouble) p[0] = g.NewSpotX(" in move_cs and "ApptsAllowOverlap" in mark)
check("blockouts still count", mark.count("bookDouble ? markDay.BlockedByChair") == 1 and move_cs.count("bookDouble ? to.BlockedByChair") == 1)
every = {n: open(os.path.join("agent", "odbridge", f"ProfoundOD{n}.cs"), encoding="utf-8").read() for n in ("Break", "Confirm", "Move", "Procs")}
check("an appointment that shares its time is only touched once Open Dental's title names its patient",
      all("PointFor(g, view, moveFrom" not in t for t in every.values()) and sum(t.count(" = PointOf(") for t in every.values()) == 5
      and "NamesPatient(FullTitle(main), bookLF)" in move_cs and "can't be told apart" in move_cs)

print("--- 8b. (Dec 23) a booking Open Dental refuses every time: on the Problems screen with the patient, until it's in")
import queue  # noqa: E402

ghl.contacts["CR"] = {"firstName": "Rita", "lastName": "Refused", "email": "r@x.com", "phone": "+15553330000"}
ws.RETRY_DELAY_SECONDS = 0.05
q = queue.Queue()
make, make_ghl = ws.pms.make_client, ws.GHLClient
ws.pms.make_client, ws.GHLClient = (lambda: od), (lambda: ghl)
enq, ws.enqueue = ws.enqueue, lambda kind, key, attempt=1: q.put((kind, key, attempt))
threading.Thread(target=ws.worker, args=(q,), daemon=True).start()


def refuse(c, f):
    c.answer = refuse                      # every time
    return {"result": "refused", "apt": 0, "pat": 0, "changed": False, "why": "no such chair"}


end8 = datetime.strptime(f"{D} 18:30", "%Y-%m-%d %H:%M")
ghl.events["E8"] = ev("CR", "CAL1", f"{D}T18:30:00+03:00", (end8 + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%S+03:00"))
clinic.answer = refuse
q.put(("ghl_appt", "E8", 1))
t8 = time.time()
while "failed:ghl_appt:E8" not in problems._load() and time.time() - t8 < 10:
    time.sleep(0.05)
p8 = problems._load().get("failed:ghl_appt:E8") or {}
import problem_help  # noqa: E402
h8 = problem_help.explain(p8, now=f"{D} 10:00")
check("it says who and how to reach them, when, why and what to do", (p8.get("patient") or {}).get("name") == "Rita Refused"
      and "+15553330000" in p8["patient"].get("detail", "") and "6:30 PM" in h8["what"] and "online booking" in h8["what"]
      and "chair" in h8["why"] and "Appointment Views" in h8["todo"] and p8["about"].get("contact") == "CR")
check("...the patient's name isn't in the text (some roles don't see names)", "Rita" not in p8.get("text", "") and "555333" not in p8.get("text", ""))
clinic.answer = None
cs.catch_up_ghl(od, ghl)
check("the catch-up writes it once it can be, and the problem goes away by itself",
      "E8" in cs._state()["ghl"] and "failed:ghl_appt:E8" not in problems._load())
clinic.answer = refuse
ghl.events["E9"] = dict(ghl.events["E8"], id="E9", startTime=f"{D}T19:30:00+03:00", endTime=f"{D}T20:00:00+03:00")
q.put(("ghl_appt", "E9", 1))
t8 = time.time()
while "failed:ghl_appt:E9" not in problems._load() and time.time() - t8 < 10:
    time.sleep(0.05)
clinic.answer = None
ghl.events["E9"]["appointmentStatus"] = "cancelled"
q.put(("ghl_appt", "E9", 1))
q.join()
check("cancelled in GHL instead: nothing left to fix, so it goes away too", "failed:ghl_appt:E9" not in problems._load())
ws.pms.make_client, ws.GHLClient, ws.enqueue = make, make_ghl, enq

print("--- 9. a move that stopped halfway goes on where it stopped")
a3 = cs._state()["ghl"]["E3"]["apt_num"]
clinic.appts[a3].update(Confirmed=21)


def halfmove(c, f):
    c.appts[a3].update(AptStatus="UnschedList", Op=0, Confirmed=19)
    return {"result": "unfinished", "apt": a3, "pat": 10, "changed": True, "why": "stopped"}


clinic.jobs.clear()
clinic.answer = halfmove
try:
    od.update_appointment(a3, f"{D} 17:00:00")
except requests.HTTPError:
    pass
check("held, and the server still reads it as it was", od.get_appointment(a3)["AptStatus"] == "Scheduled" and agent.moves.held(a3))
od.update_appointment(a3, f"{D} 17:00:00")
check("the second try gets the chair and the confirmation it had",
      (clinic.jobs[-1].get("chair"), clinic.jobs[-1].get("keep")) == (1, 21) and clinic.appts[a3]["Confirmed"] == 21
      and clinic.appts[a3]["AptStatus"] == "Scheduled" and not agent.moves.held(a3))
clinic.answer = halfmove
try:
    od.update_appointment(a3, f"{D} 18:00:00")
except requests.HTTPError:
    pass
agent.pending_changed.clear()
od.break_appointment(a3, break_type="Cancelled")
check("cancelled in GHL while it was stuck: over, and told", not agent.moves.held(a3) and a3 in agent.pending_changed)

print("--- 10. procedures, birthdate, phone and email")
clinic.jobs.clear()
od.attach_procedure(10, apt, "D1110")
check("one more procedure = the whole new list", clinic.jobs[0]["codes"] == "D0150 D1110")
clinic.pats[10].update(WirelessPhone="", Email="", Birthdate="0001-01-01")
check("a missing birthdate is filled in", od.set_birthdate_if_missing(10, "1980-01-01") and clinic.pats[10]["Birthdate"] == "1980-01-01")
clinic.jobs.clear()
ws_ghl = dict(ghl.contacts["CX"])
handlers._fill_missing_in_od("CX", ghl, od)
check("a phone and email added in GHL fill the empty ones", clinic.pats[10]["WirelessPhone"] == "5551110001"
      and clinic.pats[10]["Email"] == "a@x.com" and len(clinic.jobs) == 1)
ghl.contacts["CX"].update(phone="+15559998888", email="new@x.com")
handlers._fill_missing_in_od("CX", ghl, od)
check("what's there is never replaced", len(clinic.jobs) == 1 and clinic.pats[10]["WirelessPhone"] == "5551110001")
clinic.pats[10].update(Email="")
ghl.contacts["CX"].update(firstName="Bob")
handlers._fill_missing_in_od("CX", ghl, od)
check("not when the contact now has someone else's name", len(clinic.jobs) == 1)
ghl.contacts["CX"] = ws_ghl

print("--- 11. a card booked from the pipeline (date on the card)")
clinic.jobs.clear()
ghl.contacts["CP"] = {"firstName": "Pia", "lastName": "Card", "email": "p@x.com", "phone": "+15557778888", "tags": ["Sync to Open Dental"]}
config.OPENDENTAL_DEFAULT_PROV_NUM, config.OPENDENTAL_DEFAULT_OPERATORY = 1, 2
opp = {"id": "O1", "contactId": "CP", "pipelineStageId": "S_LEAD1", "status": "open", "customFields": []}
ghl.opps["O1"] = opp
m = handlers.load_map()
handlers._book_from_ghl(opp, ghl.contacts["CP"], "O1", "CP", f"{D} 09:00:00", od, ghl, m, handlers.get_field_ids(ghl))
e = next((v for v in handlers.load_map().values() if v.get("opp_id") == "O1"), {})
check("one job, and the card's entry says it was booked from GHL", [x["do"] for x in clinic.jobs] == ["new_patient"]
      and e.get("origin") == "ghl" and e.get("patient_status") == "new")

print("--- 11b. (Dec 23) a job never asks this computer's clock whether a time is over")
import re  # noqa: E402

cs_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "agent", "odbridge")
src = {n: open(os.path.join(cs_dir, f"ProfoundOD{n}.cs"), encoding="utf-8").read() for n in ("Job", "Move", "Procs", "Break", "Confirm")}
new_pat = open(os.path.join(cs_dir, "ProfoundODNewPat.cs"), encoding="utf-8").read()
check("Break: only a line as tall as the whole toolbar is a button's side, not an upright line inside an icon (today's "
      "appointments couldn't be cancelled at 100% screen size)", "tall[x] < whole - 1" in src["Break"]
      and "ButtonsBetween(ToolbarEdges(main, bar), br.Left, br.Right)" in src["Break"])
check("...and today's or a past one is still only broken once the sizes prove which button is Break",
      "if (breakProve && !BreakIsSeventh(bounds))" in src["Break"])
check("no appointment's time is compared with the clock (the computer can be in another time zone, or was off)",
      not any(re.search(r"(when|moveTo|moveFrom)\s*[<>]=?\s*DateTime\.(Now|Today)|moveTo\.Date\s*<\s*DateTime\.Today", t) for t in src.values()))
check("booking, moving and procedures only ask that the day is within reach",
      all("DayInReach(" in src[n] for n in ("Job", "Move", "Procs")))

started = new_pat[new_pat.index("static bool AddPtStarted"):]
started = started[:started.index("static extern")]
check("Add Pt is never pressed a second time once Open Dental has written the new patient, or when that can't be told",
      new_pat.index("if (there && AddPtStarted(win))") < new_pat.index('Cursor(parts["textLName"])')
      and "if (!Answers(win)) return true;" in started and "catch (Exception) { return true; }" in started
      and "PatNum>" in started)

print("--- 11c. (Dec 23) which steps took the time: in the program's own log, not sent to the server")
import logging  # noqa: E402
heard = []


class Ear(logging.Handler):
    def emit(self, r):
        heard.append(r.getMessage())


ear = Ear()
pa.log.addHandler(ear)
pa.log.setLevel(logging.INFO)
real_job, agent.hidden.job = agent.hidden.job, lambda f: {"result": "done", "apt": 5, "pat": 6, "changed": True, "why": "", "slow": "9.5 N4. Pressed Add Pt"}
sent = agent.run_program_job({"id": 1, "json": {"do": "book"}, "timeout": 30}, time.time())
agent.hidden.job = real_job
pa.log.removeHandler(ear)
check("in the log", any("seconds per step: 9.5 N4. Pressed Add Pt" in h for h in heard))
check("not in the answer", json.loads(sent["text"]) == {"result": "done", "apt": 5, "pat": 6, "changed": True, "why": ""})

print("--- 12. safety")
r = agent.run_job({"id": "9", "method": "PUT", "path": "/appointments/5", "json": {"AptDateTime": "x"}})
check("a single change is not done through the API on this computer", "error" in r and clinic.raw == [])
n = len(clinic.jobs)
r = agent.run_program_job({"id": "9", "timeout": 5, "json": {"do": "move", "apt": apt, "date": D, "time": "08:00"}}, time.time() - 60)
check("a job the server gave up on isn't done late", "error" in r and len(clinic.jobs) == n)
agent.hidden.lock.acquire()
agent.stop.set()
r = agent.run_program_job({"id": "9", "timeout": 60, "json": {"do": "confirm", "apt": apt, "status": "x"}}, time.time())
check("none starts while the program restarts for an update", "restarting" in r.get("error", "") and len(clinic.jobs) == n)
agent.hidden.lock.release()
time.sleep(1.5)
got = {}


def waits():
    try:
        relay.program_job({"do": "confirm"})
    except Exception as ex:
        got["e"], got["at"] = ex, time.time()


t = threading.Thread(target=waits, daemon=True)
t.start()
time.sleep(0.3)
relay.take_jobs(wait=1)
t0 = time.time()
ws.app.test_client().post("/agent/back", json={"why": "started"}, headers={"X-Agent-Token": "tok-123"})
t.join(3)
check("the computer restarted during a job: the server hears at once, not after minutes",
      isinstance(got.get("e"), requests.ConnectionError) and got["at"] - t0 < 2)
check("nothing ever went to Open Dental's cloud", cloud == [])
os.remove(os.path.join(TMP, "od", hidden_od.SIGN_INS[1]))
r = agent.run_program_job({"id": "9", "timeout": 60, "json": {"do": "confirm", "apt": apt, "status": "x"}}, time.time()) if not agent.stop.clear() else {}
check("no Open Dental sign-in on the computer yet: the change waits, it isn't lost or done another way",
      json.loads(r["text"])["result"] == "retry" and len(clinic.jobs) == n)
agent.stop.set()
config.OPENDENTAL_ROUTE = "cloud"
check("a clinic on Open Dental's cloud (no program): its API, as always", not relay.program_writes())

print()
print("ALL WHOLE JOB CHECKS PASSED" if not failed else f"{failed} FAILED")
sys.exit(1 if failed else 0)

"""Offline check of the Oryx support (no network).  Run: python test_oryx.py"""
import os, tempfile, json
from datetime import datetime, timedelta
import requests
import config, handlers, calendar_sync as cs
import oryx_client, oryx_sync

tmp = tempfile.mkdtemp()
cs.BLOCKS_FILE = os.path.join(tmp, "block_map.json")
handlers.CONTACTS_FILE = os.path.join(tmp, "contacts.json")
handlers.MAP_FILE = os.path.join(tmp, "apt_map.json")
oryx_sync.STATE_FILE = os.path.join(tmp, "oryx_state.json")
config.CALENDAR_MAP = [{"ghl_calendar_id": "CAL1", "op": "Op 1", "prov": 1}]
config.GHL_TIMEZONE = ""
config.GHL_TIMEZONE_OFFSET = "+03:00"
config.ORYX_OFFICE, config.ORYX_USERNAME, config.ORYX_PASSWORD = "demo", "u", "p"


class Resp:
    def __init__(self, data, code=200): self._d, self.status_code = data, code
    def json(self): return self._d
    @property
    def text(self): return json.dumps(self._d)
    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(response=self)


class Fake(oryx_client.OryxClient):
    def __init__(self):
        super().__init__()
        self.calls, self.rows, self.expire_once, self.patients = [], [], False, []
    def _send(self, method, path, **kw):
        self.calls.append((method, path, kw.get("headers", {}).get("Cookie"), kw.get("params")))
        if path.endswith("/login/"): return Resp({"message": "TOK%d" % len([c for c in self.calls if c[1].endswith('/login/')])})
        if self.expire_once:
            self.expire_once = False; return Resp({}, 401)
        if "new-patients" in path or "/report/patients/" in path: return Resp(self.patients)
        if "/operatory/schedule/" in path: return Resp(getattr(self, "schedule", []))
        if "/api/kois/appointment/all/" in path:
            return Resp(*getattr(self, "kois", ([],)))
        return Resp(self.rows)


print("--- 1. login, cookie, and a fresh login when the session expires")
o = Fake(); o.rows = []
o.get_appointments("2026-10-22", "2026-10-30")
assert o.calls[0][1].endswith("/login/") and o.calls[1][2] == "EXSessionId=TOK1", o.calls
o.expire_once = True; o.get_appointments("2026-10-22", "2026-10-30")
assert o.calls[-1][2] == "EXSessionId=TOK2", "logged in again after the 401"
assert o.get_appointments("2026-10-22", "2026-10-30", offset=100) == []

print("--- 2. appointment rows in different plausible shapes become Open Dental-style rows")
o.rows = {"data": [
    {"appointmentId": 11, "startTime": "2026-10-22T14:00:00Z", "endTime": "2026-10-22T15:30:00Z", "operatoryName": "Op 1",
     "status": "Scheduled", "patient": {"id": 7, "firstName": "Ann", "lastName": "Lee"}},
    {"id": 12, "date": "2026-10-23", "startTime": "09:30", "duration": 45, "operatory": "Op 1", "status": "Cancelled",
     "patientId": 8, "firstName": "Bob", "lastName": "Ray"},
    {"id": 13, "startTime": "not a time"},                       # unreadable: skipped, never a crash
]}
a = o.get_appointments("2026-10-22", "2026-10-30")
assert [x["AptNum"] for x in a] == ["11", "12"], a
assert a[0]["AptDateTime"] == "2026-10-22 17:00:00" and len(a[0]["Pattern"]) == 18 and a[0]["Op"] == "Op 1", a[0]   # 14:00Z = 17:00 clinic time, 90 min
assert a[1]["AptDateTime"] == "2026-10-23 09:30:00" and len(a[1]["Pattern"]) == 9 and a[1]["AptStatus"] == "Broken", a[1]
assert o.get_patient("7") == {"FName": "Ann", "LName": "Lee"} and cs._od_span(a[0])[1] - cs._od_span(a[0])[0] == timedelta(minutes=90)
config.ORYX_FIELDS = {"op": ["chairX"]}
assert oryx_client._pick({"chairX": "C9", "operatory": "Z"}, "op") == "C9"; del config.ORYX_FIELDS

print("--- 3. new Oryx appointments become blocked GHL slots, moves follow, removals free the time")
class GHL:
    def __init__(self): self.blocks, self.k, self.calls, self.contacts = {}, 0, [], []
    def create_block_slot(self, cal, s, e, title="x", user_id=None):
        self.k += 1; self.blocks["B%d" % self.k] = (cal, s, e); self.calls.append(("block", s)); return {"id": "B%d" % self.k}
    def update_block_slot(self, bid, cal, s, e, title="x", user_id=None): self.blocks[bid] = (cal, s, e); self.calls.append(("reblock", s))
    def delete_calendar_event(self, bid): self.blocks.pop(bid, None); self.calls.append(("unblock", bid))
    def upsert_contact(self, first, last, phone, email, tags=None, extra=None):
        self.contacts.append((first, last, phone, email, tags)); return {"contact": {"id": "C%d" % len(self.contacts)}}
g = GHL()
day = (datetime.now() + timedelta(days=3)).strftime("%Y-%m-%d")
o.rows = [{"appointmentId": 21, "startTime": f"{day}T10:00:00", "duration": 30, "operatory": "Op 1", "status": "Scheduled", "patientId": 7, "firstName": "Ann", "lastName": "Lee"},
          {"appointmentId": 22, "startTime": f"{day}T11:00:00", "duration": 30, "operatory": "Op 9", "status": "Scheduled"}]   # no GHL calendar for Op 9
assert oryx_sync.poll_once(o, g) == 2
assert len(g.blocks) == 1 and list(g.blocks.values())[0][0] == "CAL1", g.blocks
assert oryx_sync.poll_once(o, g) == 0, "nothing changed -> nothing sent to GHL"
o.rows[0]["startTime"] = f"{day}T10:30:00"
assert oryx_sync.poll_once(o, g) == 1 and g.calls[-1][0] == "reblock"
o.rows = [o.rows[1]]
assert oryx_sync.poll_once(o, g) == 1 and g.calls[-1][0] == "unblock" and not g.blocks, "gone from Oryx -> slot removed"

print("--- 4. an empty answer never wipes a busy calendar")
o.rows = [{"appointmentId": 30 + i, "startTime": f"{day}T{9 + i:02d}:00:00", "duration": 30, "operatory": "Op 1", "status": "Scheduled"} for i in range(6)]
oryx_sync.poll_once(o, g); n = len(g.blocks); assert n == 6
o.rows = []
assert oryx_sync.poll_once(o, g) == 0 and len(g.blocks) == n

print("--- 5. new patients become GHL contacts once")
o.patients = [{"patientId": 90, "firstName": "Cy", "lastName": "Dale", "cellPhone": "(416) 555-0123", "email": "Cy@X.com"},
              {"patientId": 91, "firstName": "No", "lastName": "Contact"}]
assert oryx_sync.sync_new_patients(o, g) == 1
assert g.contacts == [("Cy", "Dale", "+14165550123", "cy@x.com", ["Oryx patient"])], g.contacts
assert oryx_sync.sync_new_patients(o, g) == 0, "not added twice"

print("--- 6. the booking form reads its busy times from Oryx")
import scheduler
config.PMS = "oryx"
scheduler._clients_cache.clear(); scheduler._clients_cache.update({"od": o, "ghl": type("G", (), {"get_calendar_events": lambda self, *a: []})()})
o.rows = [{"appointmentId": 50, "startTime": f"{day}T10:00:00", "duration": 60, "operatory": "Op 1", "status": "Scheduled"}]
d = datetime.strptime(day, "%Y-%m-%d").date()
busy = scheduler._busy(d, d, fresh=True)
assert len(busy["CAL1"]) == 1 and busy["CAL1"][0][0] == datetime.strptime(f"{day} 10:00", "%Y-%m-%d %H:%M")
assert scheduler._oryx()

print("--- 7. a nudge makes the loop look at Oryx at once, not at the next timer turn")
import threading, time as _t
config.ORYX_POLL_SECONDS = 600           # a timer this slow would never show a change in the test
o.rows = []; oryx_sync._wake.clear()
g2 = GHL(); n0 = len(o.calls)
stop7 = threading.Event()
th = threading.Thread(target=oryx_sync.run_forever, args=(o, g2, stop7), daemon=True); th.start(); _t.sleep(0.5)
o.rows = [{"appointmentId": 77, "startTime": f"{day}T15:00:00", "duration": 30, "operatory": "Op 1", "status": "Scheduled"}]
assert not g2.blocks, "the slow timer hasn't looked yet"
t0 = _t.time(); oryx_sync.nudge()
while not g2.blocks and _t.time() - t0 < 5: _t.sleep(0.05)
assert g2.blocks and _t.time() - t0 < 2, "copied into GHL right after the nudge"

def _stop(ev, thread):
    ev.set(); oryx_sync._wake.set(); thread.join(5); oryx_sync._wake.clear(); oryx_sync._want_full.clear()
    assert not thread.is_alive()
_stop(stop7, th)

print("--- 8. quick looks cover the next 14 days; an appointment moved further out is MOVED, never deleted")
class Dated(Fake):
    """Like Oryx: only answers with the appointments inside the dates asked for."""
    def get_appointments(self, date_start=None, date_end=None, offset=0):
        self.asked = getattr(self, "asked", []) + [(date_start, date_end)]
        return [a for a in super().get_appointments(date_start, date_end, offset) if date_start <= a["AptDateTime"][:10] <= date_end]

import tempfile as _tf
oryx_sync.STATE_FILE = os.path.join(_tf.mkdtemp(), "oryx_state.json")
d3 = (datetime.now() + timedelta(days=3)).strftime("%Y-%m-%d")
d40 = (datetime.now() + timedelta(days=40)).strftime("%Y-%m-%d")
od8, g8 = Dated(), GHL()
od8.rows = [{"appointmentId": 81, "startTime": f"{d3}T10:00:00", "duration": 30, "operatory": "Op 1", "status": "Scheduled"},
            {"appointmentId": 82, "startTime": f"{d3}T11:00:00", "duration": 30, "operatory": "Op 1", "status": "Scheduled"}]
assert oryx_sync.poll_once(od8, g8) == 2 and len(g8.blocks) == 2
od8.asked = []
assert oryx_sync.poll_recent(od8, g8) == 0
(s14, e14), = od8.asked
assert (datetime.strptime(e14, "%Y-%m-%d") - datetime.strptime(s14, "%Y-%m-%d")).days == 15, od8.asked   # 14 + 1 spare day
od8.rows[0]["startTime"] = f"{d40}T10:00:00"       # moved 5 weeks out: outside the quick look
od8.asked = []
assert oryx_sync.poll_recent(od8, g8) == 1, "the move is copied"
assert len(od8.asked) == 2, "the quick look turned into a full one before deciding"
assert len(g8.blocks) == 2 and any(v[1].startswith(d40) for v in g8.blocks.values()), g8.blocks
assert g8.calls[-1][0] == "reblock" and not [c for c in g8.calls if c[0] == "unblock"], "moved, not deleted"

print("--- 9. an appointment really deleted in Oryx frees its time on the next quick look")
od8.rows = [od8.rows[0]]                            # 82 is gone
assert oryx_sync.poll_recent(od8, g8) == 1 and g8.calls[-1][0] == "unblock" and len(g8.blocks) == 1

print("--- 10. appointments in the past are forgotten, and their GHL slot is left alone")
st = oryx_sync._state(); st["apts"]["OLD"] = "2020-01-01 09:00:00|XXXX|Op 1|Scheduled|1"; oryx_sync._save(oryx_sync.STATE_FILE, st)
n_calls = len(g8.calls)
oryx_sync.poll_once(od8, g8)
assert "OLD" not in oryx_sync._state()["apts"] and len(g8.calls) == n_calls, "no GHL call for the past"

print("--- 11. the loop: a full look first, then quick looks every few seconds")
oryx_sync.STATE_FILE = os.path.join(_tf.mkdtemp(), "oryx_state.json")
config.ORYX_POLL_SECONDS = 2; config.ORYX_FULL_SECONDS = 600
od11, g11 = Dated(), GHL(); od11.rows = []; oryx_sync._wake.clear()
stop11 = threading.Event()
th11 = threading.Thread(target=oryx_sync.run_forever, args=(od11, g11, stop11), daemon=True); th11.start()
_t.sleep(0.4)
od11.rows = [{"appointmentId": 99, "startTime": f"{d3}T13:00:00", "duration": 30, "operatory": "Op 1", "status": "Scheduled"}]
t0 = _t.time()
while not g11.blocks and _t.time() - t0 < 6: _t.sleep(0.05)
assert g11.blocks, "a new Oryx appointment reaches GHL within a few seconds, without any nudge"
spans = [(datetime.strptime(e, "%Y-%m-%d") - datetime.strptime(s_, "%Y-%m-%d")).days for s_, e in od11.asked]
assert spans[0] == int(getattr(config, "SCHEDULER_WINDOW_DAYS", 60)) + 1 and 15 in spans[1:], spans

_stop(stop11, th11)

print("--- 12. the Oryx adapter: read-only, polled, and its old module names still work")
import pms, pms.oryx.sync, pms.oryx.client
caps = pms.capabilities("oryx")
assert caps.label == "Oryx" and not caps.writes_appointments and not caps.pushes_events
assert oryx_sync is pms.oryx.sync and oryx_client is pms.oryx.client
assert pms.capabilities("opendental").writes_appointments and pms.capabilities("opendental").pushes_events
try:
    pms.capabilities("dentrix"); raise SystemError("an unknown PMS must be refused")
except ValueError as e:
    assert "Unknown PMS" in str(e)

print("--- 13. a nudge (an Oryx event, the form opened) looks at the WHOLE window: a change 4 weeks out is copied at once")
oryx_sync.STATE_FILE = os.path.join(_tf.mkdtemp(), "oryx_state.json")
config.ORYX_POLL_SECONDS = 600; config.ORYX_FULL_SECONDS = 600; oryx_sync.NUDGE_FULL_MIN_SECONDS = 0
od13, g13 = Dated(), GHL(); od13.rows = []; oryx_sync._wake.clear(); oryx_sync._want_full.clear()
stop13 = threading.Event()
th13 = threading.Thread(target=oryx_sync.run_forever, args=(od13, g13, stop13), daemon=True); th13.start(); _t.sleep(0.4)
d28 = (datetime.now() + timedelta(days=28)).strftime("%Y-%m-%d")
od13.rows = [{"appointmentId": 131, "startTime": f"{d28}T09:00:00", "duration": 30, "operatory": "Op 1", "status": "Scheduled"}]
t0 = _t.time(); oryx_sync.nudge()
while not g13.blocks and _t.time() - t0 < 5: _t.sleep(0.05)
assert g13.blocks and _t.time() - t0 < 2, "copied right after the nudge, although it is past the quick look"
oryx_sync.NUDGE_FULL_MIN_SECONDS = 15
_stop(stop13, th13)

print("--- 14. whether Oryx's end date is included or not, an appointment on the last quick day doesn't force full looks")
class Exclusive(Dated):
    def get_appointments(self, date_start=None, date_end=None, offset=0):
        self.asked = getattr(self, "asked", []) + [(date_start, date_end)]
        return [a for a in Fake.get_appointments(self, date_start, date_end, offset) if date_start <= a["AptDateTime"][:10] < date_end]
oryx_sync.STATE_FILE = os.path.join(_tf.mkdtemp(), "oryx_state.json")
d14 = (datetime.now(cs._tz()) + timedelta(days=14)).strftime("%Y-%m-%d")
od14, g14 = Exclusive(), GHL()
od14.rows = [{"appointmentId": 141, "startTime": f"{d14}T09:00:00", "duration": 30, "operatory": "Op 1", "status": "Scheduled"}]
oryx_sync.poll_once(od14, g14); od14.asked = []
for _ in range(3):
    assert oryx_sync.poll_recent(od14, g14) == 0
assert len(od14.asked) == 3, f"each quick look stayed quick: {od14.asked}"
assert len(g14.blocks) == 1, "and the day-14 appointment keeps its block"

print("--- 15. the practice system's name is read forgivingly; an unknown one is refused clearly")
for v, want in (("Open Dental", "opendental"), ("open_dental", "opendental"), ("OD", "opendental"), ("", "opendental"),
                ("null", "opendental"), ('" oryx "', "oryx"), ("Oryx", "oryx"), ("Dentrix", "dentrix")):
    assert pms.name(v) == want, (v, pms.name(v))
print("--- 16. ORYX_OFFICE can be the bare name or the whole Oryx address; a wrong name gives a clear message")
from pms.oryx.client import office_name, office_host
for v in ("abc123", "ABC123.myoryx.com", "https://abc123.myoryx.com/login?x=1", " http://abc123.myoryx.com/ "):
    assert office_name(v) == "abc123" and office_host(v) == "abc123.myoryx.com", (v, office_host(v))
assert office_host("https://abc123.myoryx.ca/kois/index.html#/schedule") == "abc123.myoryx.ca", "Canadian server kept"
assert office_host("abc123", domain="myoryx.ca") == "abc123.myoryx.ca", "bare name + ORYX_DOMAIN"
config.ORYX_OFFICE = "https://abc123.myoryx.ca/kois/index.html#/schedule"
assert oryx_client.OryxClient().base == "https://abc123.myoryx.ca"
_real = requests.request
def _nodns(*a, **k): raise requests.exceptions.ConnectionError("Failed to resolve 'x' ([Errno 11001] getaddrinfo failed)")
requests.request = _nodns
config.ORYX_API = True        # switched off everywhere else (Dec 30)
try:
    oryx_client.OryxClient()._send("GET", "/x"); raise AssertionError("should fail")
except ConnectionError as e:
    assert "was not found" in str(e) and "abc123.myoryx.ca" in str(e)
finally:
    requests.request = _real
    del config.ORYX_API
config.ORYX_OFFICE = "demo"

print("--- 17. the real v2 shape: date and times as objects, no chair field (the provider stands in), newPatient flag")
v2 = {"id": 900, "patientId": 77, "date": {"year": 2026, "month": 11, "day": 2},
      "startTime": {"hour": 12, "minute": 0, "second": 0, "millis": 0},
      "endTime": {"hour": 12, "minute": 40, "second": 0, "millis": 0},
      "tag1": "", "tag2": "", "newPatient": True, "status": "Confirmed", "providers": [13], "procedures": [1, 2],
      "patient": {"id": 77, "firstName": "Test", "lastName": "Person", "dob": {"year": 1990, "month": 1, "day": 1}}}
c17 = oryx_client.OryxClient()
n17 = c17._normalise(v2)
assert n17 and n17["AptNum"] == "900" and n17["AptDateTime"] == "2026-11-02 12:00:00", n17
assert len(n17["Pattern"]) == 8, "40 minutes = 8 five-minute slots"
assert n17["Op"] == "Provider 13" and n17["PatNum"] == "77" and n17["AptStatus"] == "Scheduled"
assert n17["IsNewPatient"] == "true" and handlers._is_new_patient(n17) is True
assert c17.get_patient("77") == {"FName": "Test", "LName": "Person"}
v2b = dict(v2, operatoryId=4, newPatient=False)
n17b = c17._normalise(v2b)
assert n17b["Op"] == "4" and n17b["IsNewPatient"] == "false", "a real chair field wins over the provider"
from pms.oryx.probe import redact
r17 = json.dumps(redact(v2))
assert "Test" not in r17 and "Person" not in r17 and "1990" not in r17 and "Confirmed" in r17, r17
print("--- 18. answers that aren't one JSON document (JSON lines, a tab-separated table) are still read")
from pms.oryx.client import _decode
class _R:
    def __init__(self, text): self.text = text
    def json(self): return json.loads(self.text)
assert _decode(_R('{"a": 1}')) == {"a": 1}
assert _decode(_R('{"a": 1}\n{"a": 2}\n')) == [{"a": 1}, {"a": 2}]
assert _decode(_R("id\tFirst Name\n5\tX\n")) == [{"id": "5", "First Name": "X"}]
assert "<hidden" in json.dumps(redact({"First Name": "X"}))
print("--- 19. the chair is worked out from the operatory schedule (who works where, when); unclear -> the provider")
def _slot(op, prov, h1, h2): return {"id": op * 10 + prov, "operatoryId": op, "providerId": prov, "dayOfWeek": 1,
                                     "startTime": {"hour": h1, "minute": 0}, "endTime": {"hour": h2, "minute": 0}}
o19 = Fake(); o19.schedule = [_slot(1, 3, 11, 19), _slot(2, 13, 8, 12), _slot(4, 13, 13, 17), _slot(5, 7, 9, 17), _slot(6, 7, 9, 17)]
def _v2(i, prov, h): return dict(v2, id=i, providers=[prov], startTime={"hour": h, "minute": 30}, endTime={"hour": h + 1, "minute": 0})
o19.rows = [_v2(1, 3, 12), _v2(2, 13, 9), _v2(3, 13, 14), _v2(4, 13, 12), _v2(5, 7, 10), _v2(6, 99, 10)]
ops = {a["AptNum"]: a["Op"] for a in o19.get_appointments("2026-11-02", "2026-11-03")}
assert ops == {"1": "1", "2": "2", "3": "4", "4": "Provider 13", "5": "Provider 7", "6": "Provider 99"}, ops
n_sched = len([c for c in o19.calls if "/operatory/schedule/" in c[1]])
o19.get_appointments("2026-11-02", "2026-11-03")
assert len([c for c in o19.calls if "/operatory/schedule/" in c[1]]) == n_sched == 1, "the schedule is read once an hour per day"
config.ORYX_CHAIR_FROM_SCHEDULE = False
assert Fake()._schedule_for("2026-11-02") is None; del config.ORYX_CHAIR_FROM_SCHEDULE

print("--- 20. new patients come from the patients report, with phone and email two levels down; inactive skipped")
o20 = Fake(); g20 = GHL()
o20.patients = [{"patient": {"id": 501, "inactive": False, "patientInfo": {"firstName": "Eve", "lastName": "Moss",
                 "homePhone": "", "mobilePhone": "905-555-0199", "email": "Eve@Y.ca"}}, "age": 30, "address": {}},
                {"patient": {"id": 502, "inactive": True, "patientInfo": {"firstName": "Old", "lastName": "One",
                 "mobilePhone": "9055550100"}}}]
np20 = o20.new_patients("2026-10-01", "2026-10-29")
assert np20 == [{"id": "501", "first": "Eve", "last": "Moss", "phone": "905-555-0199", "email": "Eve@Y.ca"}], np20
assert any("/api/dso/v1/report/patients/2026-10-01" in c[1] for c in o20.calls)
oryx_sync.STATE_FILE = os.path.join(_tf.mkdtemp(), "oryx_state.json")
assert oryx_sync.sync_new_patients(o20, g20) == 1 and g20.contacts[0][:4] == ("Eve", "Moss", "+19055550199", "eve@y.ca")
print("--- 21. both kinds of calendar: each appointment blocks its chair AND each of its providers' calendars")
saved_map = config.CALENDAR_MAP
config.CALENDAR_MAP = [{"op": "2", "name": "Operatory 2", "ghl_calendar_id": "CH2"},
                       {"op": "Provider 1", "name": "Operatory 2", "ghl_calendar_id": "CH2"},
                       {"provider": "1", "name": "Dr. Mohamad", "ghl_calendar_id": "PR1"},
                       {"provider": "13", "name": "Sandra", "ghl_calendar_id": "PR13"}]
oryx_sync.STATE_FILE = os.path.join(_tf.mkdtemp(), "oryx_state.json")
cs.BLOCKS_FILE = os.path.join(_tf.mkdtemp(), "block_map.json")
o21, g21 = Fake(), GHL()
d21 = (datetime.now(cs._tz()) + timedelta(days=3))
def _r(i, provs, h, op=None):
    r = {"id": i, "patientId": 5, "date": {"year": d21.year, "month": d21.month, "day": d21.day},
         "startTime": {"hour": h, "minute": 0}, "endTime": {"hour": h, "minute": 30}, "status": "Confirmed",
         "providers": provs, "patient": {"id": 5, "firstName": "T", "lastName": "P"}}
    if op: r["operatoryId"] = op
    return r
o21.rows = [_r(1, [1], 9, op=2), _r(2, [1, 13], 10)]
oryx_sync.poll_once(o21, g21)
cals = sorted(c for c, s, e in g21.blocks.values())
assert cals == ["CH2", "CH2", "PR1", "PR1", "PR13"], cals
assert cs.calendar_for_op("provider:13")["ghl_calendar_id"] == "PR13" and cs.calendar_for_op("13") is None
assert cs._operatory_name("provider:13", None) == "Sandra" and cs._operatory_name("provider:99", None) == "Provider 99"
print("    ... a provider taken off the appointment frees only that provider's calendar")
o21.rows = [_r(1, [1], 9, op=2), _r(2, [1], 10)]
oryx_sync.poll_once(o21, g21)
assert sorted(c for c, s, e in g21.blocks.values()) == ["CH2", "CH2", "PR1", "PR1"], g21.blocks
print("    ... a moved appointment moves its chair and provider blocks together")
o21.rows = [_r(1, [1], 11, op=2), _r(2, [1], 10)]
oryx_sync.poll_once(o21, g21)
starts = sorted((c, s[11:16]) for c, s, e in g21.blocks.values())
assert starts == [("CH2", "10:00"), ("CH2", "11:00"), ("PR1", "10:00"), ("PR1", "11:00")], starts
print("    ... a cancelled / deleted appointment frees every calendar it was on")
o21.rows = [_r(2, [1], 10)]
oryx_sync.poll_once(o21, g21)
assert sorted(c for c, s, e in g21.blocks.values()) == ["CH2", "PR1"], g21.blocks
print("    ... the booking form never books into a provider calendar, and sees a provider's busy times")
import scheduler
assert scheduler._free_calendar({}, d21, d21 + timedelta(minutes=30))["ghl_calendar_id"] == "CH2"
assert scheduler._free_calendar({"CH2": [(d21 - timedelta(hours=1), d21 + timedelta(hours=1))]}, d21,
                                d21 + timedelta(minutes=30)) is None, "provider calendars are not chairs"
config.CALENDAR_MAP = saved_map
print("--- 22. a single calendar: every chair (and any chair the program can't place) blocks the one GHL calendar")
saved_map = config.CALENDAR_MAP
config.CALENDAR_MAP = [{"op": "1", "name": "Operatory 1", "ghl_calendar_id": "ONE"},
                       {"op": "16", "name": "Operatory 6", "ghl_calendar_id": "ONE"},
                       {"op": "*", "name": "Clinic calendar", "ghl_calendar_id": "ONE"}]
oryx_sync.STATE_FILE = os.path.join(_tf.mkdtemp(), "oryx_state.json")
cs.BLOCKS_FILE = os.path.join(_tf.mkdtemp(), "block_map.json")
o22, g22 = Fake(), GHL()
o22.rows = [_r(1, [3], 9, op=1), _r(2, [7], 9, op=16), _r(3, [1], 9)]      # three chairs at once, one unplaced
oryx_sync.poll_once(o22, g22)
assert sorted(c for c, s, e in g22.blocks.values()) == ["ONE", "ONE", "ONE"], g22.blocks
assert cs.calendar_for_op("Provider 1")["op"] == "*" and cs.calendar_for_op("1")["name"] == "Operatory 1"
assert cs._operatory_name("16", None) == "Operatory 6" and cs._operatory_name("Provider 1", None) == "Provider 1", \
    "the catch-all's name is not used as a chair name"
print("    ... the booking form: busy once for each appointment, the GHL calendar read once")
class _G22:
    def __init__(self): self.reads = 0
    def get_calendar_events(self, cid, a, b): self.reads += 1; return []
g22b = _G22()
scheduler._busy_cache.clear()
_orig_clients = scheduler._clients
scheduler._clients = lambda: (o22, g22b)
try:
    day = d21.date()
    b22 = scheduler._busy(day, day, fresh=True)
    assert list(b22) == ["ONE"] and len(b22["ONE"]) == 3, b22
    assert g22b.reads == 1, g22b.reads
    nine = d21.replace(hour=9, minute=0, second=0, microsecond=0, tzinfo=None)
    assert scheduler._free_calendar(b22, nine, nine + timedelta(minutes=30)) is None, "9:00 is taken"
    assert scheduler._free_calendar(b22, nine + timedelta(hours=2), nine + timedelta(hours=2, minutes=30))["ghl_calendar_id"] == "ONE"
finally:
    scheduler._clients = _orig_clients
    scheduler._busy_cache.clear()
config.CALENDAR_MAP = saved_map
print("--- 23. ORYX_SYNC_PATIENTS = False: busy blocks only, no contacts are made")
config.ORYX_SYNC_PATIENTS = False
oryx_sync.STATE_FILE = os.path.join(_tf.mkdtemp(), "oryx_state.json")
o23, g23 = Fake(), GHL(); o23.rows = []
o23.patients = [{"patient": {"id": 601, "patientInfo": {"firstName": "A", "lastName": "B", "mobilePhone": "4165550100"}}}]
stop23 = threading.Event()
th23 = threading.Thread(target=oryx_sync.run_forever, args=(o23, g23, stop23), daemon=True); th23.start(); _t.sleep(0.5)
_stop(stop23, th23)
assert g23.contacts == [] and any("/report/appointments/" in c[1] for c in o23.calls), "blocks still read, no contacts"
del config.ORYX_SYNC_PATIENTS
print("--- 24. a first run copies the nearest days first, and saves its progress as it goes")
oryx_sync.STATE_FILE = os.path.join(_tf.mkdtemp(), "oryx_state.json")
cs.BLOCKS_FILE = os.path.join(_tf.mkdtemp(), "block_map.json")
o24, g24 = Fake(), GHL()
base24 = datetime.now(cs._tz()) + timedelta(days=1)
o24.rows = [{"appointmentId": 2400 + i, "startTime": (base24 + timedelta(days=(i * 7) % 40)).strftime("%Y-%m-%dT09:00:00"),
             "duration": 30, "operatory": "Op 1", "status": "Scheduled"} for i in range(45)]
saves = []
_orig_save = oryx_sync._save
oryx_sync._save = lambda path, data: (saves.append(len(data.get("apts", {}))), _orig_save(path, data))
try:
    assert oryx_sync.poll_once(o24, g24) == 45
finally:
    oryx_sync._save = _orig_save
starts = [s for kind, s in g24.calls if kind == "block"]
assert starts == sorted(starts), "blocks were made in date order"
assert saves[:2] == [20, 40], saves
print("--- 25. an appointment skipped for having no calendar is blocked once CALENDAR_MAP gets one; a renamed chair is retitled")
saved_map = config.CALENDAR_MAP
config.CALENDAR_MAP = [{"op": "1", "name": "Operatory 1", "ghl_calendar_id": "ONE"}]
oryx_sync.STATE_FILE = os.path.join(_tf.mkdtemp(), "oryx_state.json")
cs.BLOCKS_FILE = os.path.join(_tf.mkdtemp(), "block_map.json")
o25, g25 = Fake(), GHL()
o25.rows = [_r(1, [3], 9, op=1), _r(2, [1], 10)]          # #2 can't be placed: "Provider 1"
oryx_sync.poll_once(o25, g25)
assert len(g25.blocks) == 1, g25.blocks
config.CALENDAR_MAP.append({"op": "*", "ghl_calendar_id": "ONE"})      # the catch-all is added (and the server restarts)
assert oryx_sync.poll_once(o25, g25) == 1 and len(g25.blocks) == 2, "the skipped appointment is blocked now"
assert oryx_sync.poll_once(o25, g25) == 0, "and nothing else is redone"
config.CALENDAR_MAP[0]["name"] = "Chair A"
assert oryx_sync.poll_once(o25, g25) == 1, "a renamed chair redoes its appointments (new title)"
config.CALENDAR_MAP = saved_map
print("--- 26. a hygiene visit with the dentist's exam: the hygienist's one chair wins over the dentist's two")
from pms.oryx.client import chair_from_schedule as _cfs
_sch = [_slot(2, 1, 9, 18), _slot(3, 1, 9, 19), _slot(16, 7, 9, 19), _slot(4, 6, 9, 19)]
_nine = datetime(2026, 11, 5, 9, 0)
assert _cfs(_sch, ["1", "7"], _nine) == "16", "dentist (2 chairs) + hygienist (1 chair) -> the hygienist's chair"
assert _cfs(_sch, ["7", "1"], _nine) == "16", "whatever the order"
assert _cfs(_sch, ["1"], _nine) is None, "the dentist alone: still can't tell"
assert _cfs(_sch, ["7", "6"], _nine) is None, "two providers certain of different chairs: can't tell"
assert _cfs(_sch, ["7"], _nine) == "16"
print("--- 26. every status in Oryx's list: the ones that free the chair, and the ones that hold it")
from pms.oryx.client import _status
for free in ("Cancelled", "CancelledShortNotice", "Cancelled Short Notice", "NoShow", "No Show", "Rescheduled"):
    assert _status(free) == "Broken", free
for hold in ("Unconfirmed", "Preconfirmed", "Confirmed", "Arrived", "ReadyToBeSeated", "Seated", "ReadyForDoctor",
             "InTreatment", "ReadyForCheckout", "Call", "LeftMessage", "RunningLate", "SentEmailOrText"):
    assert _status(hold) == "Scheduled", hold
for done in ("CheckedoutCompleted", "CheckedoutNotCompleted"):
    assert _status(done) == "Complete", done
print("--- 27. Oryx saying 'too many requests' / 'unavailable': the loop slows down step by step, honours Retry-After")
def _err(code, retry=None):
    r = requests.Response(); r.status_code = code
    if retry: r.headers["Retry-After"] = str(retry)
    return requests.HTTPError(response=r)
assert oryx_sync._backoff_seconds(_err(429), 1) == 30 and oryx_sync._backoff_seconds(_err(503), 2) == 60
assert oryx_sync._backoff_seconds(_err(429), 9) == 600, "capped at the last step"
assert oryx_sync._backoff_seconds(_err(429, retry=900), 1) == 900, "Retry-After wins when longer"
assert oryx_sync._backoff_seconds(_err(401), 1) is None and oryx_sync._backoff_seconds(ValueError("x"), 1) is None
print("--- 28. the REAL chair comes from the Oryx calendar's own list; the schedule guess only when it can't be read")
from pms.oryx.client import real_chairs_from
assert real_chairs_from([{"result": {"success": True}, "appointment": {"id": 149334, "apptInfo": {"operatoryId": 2}}},
                         {"appointment": {"id": 5, "apptInfo": {}}}, {"x": 1}]) == {"149334": "2"}
o28 = Fake(); o28.schedule = [_slot(2, 1, 9, 18), _slot(3, 1, 9, 19)]
o28.rows = [_v2(1, 1, 9), _v2(2, 13, 10)]
o28.kois = ([{"appointment": {"id": 1, "apptInfo": {"operatoryId": 16}}}],)
def _kois_calls(o): return len([c for c in o.calls if "/api/kois/appointment/all/2026-11-02" in c[1]])
ops = {a["AptNum"]: a["Op"] for a in o28.get_appointments("2026-11-02", "2026-11-02")}
assert ops == {"1": "16", "2": "Provider 13"}, ops          # 1: real chair (the schedule says 2 or 3); 2: not listed yet
assert _kois_calls(o28) == 1, "one read for the day, not one per appointment"
o28.get_appointments("2026-11-02", "2026-11-02")
assert _kois_calls(o28) == 1, "kept: a missing appointment doesn't re-read within 20 seconds"
print("    ... an appointment that wasn't in the list yet gets its real chair on a later read")
o28.kois = ([{"appointment": {"id": 1, "apptInfo": {"operatoryId": 16}}}, {"appointment": {"id": 2, "apptInfo": {"operatoryId": 4}}}],)
t, m = o28._chairs["2026-11-02"]; o28._chairs["2026-11-02"] = (t - 30, m)
ops = {a["AptNum"]: a["Op"] for a in o28.get_appointments("2026-11-02", "2026-11-02")}
assert ops == {"1": "16", "2": "4"} and _kois_calls(o28) == 2, (ops, _kois_calls(o28))
print("    ... the list refused (Oryx changed it / no access): the schedule guess, and no retry for 30 minutes")
o28b = Fake(); o28b.schedule = o28.schedule; o28b.rows = [_v2(1, 1, 9)]; o28b.kois = ({"error": "forbidden"}, 403)
_logged = []
_orig_log = handlers.log
handlers.log = lambda msg: _logged.append(msg)
try:
    assert o28b.get_appointments("2026-11-02", "2026-11-02")[0]["Op"] == "Provider 1"
    o28b.get_appointments("2026-11-02", "2026-11-02")
finally:
    handlers.log = _orig_log
assert _kois_calls(o28b) == 2 and len(_logged) == 1 and "real chairs" in _logged[0], (_kois_calls(o28b), _logged)   # (Dec 5: a 403 gets one fresh sign-in, then no more for 30 min)
print("    ... ORYX_REAL_CHAIRS = False: never read; a long range (adding up visits) never reads it either")
config.ORYX_REAL_CHAIRS = False
o28c = Fake(); o28c.rows = [_v2(1, 1, 9)]; o28c.kois = o28.kois
o28c.get_appointments("2026-11-02", "2026-11-02"); assert _kois_calls(o28c) == 0
del config.ORYX_REAL_CHAIRS
o28d = Fake(); o28d.rows = [_v2(1, 1, 9)]; o28d.kois = o28.kois
o28d.get_appointments("2026-06-01", "2026-11-02")
assert not [c for c in o28d.calls if "/api/kois/" in c[1]], "no chair reads for a long range"
print("\nORYX TESTS PASSED")
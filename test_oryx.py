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
        if "new-patients" in path: return Resp(self.patients)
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
print("\nORYX TESTS PASSED")

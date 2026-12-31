"""Oryx read through the clinic's computer (pms/oryx/window.py), without the Oryx API:   python test_oryx_window_client.py
The clinic's side is the real agent/oryx_window.py with a pretend Oryx behind it; the relay is the real one."""
import json
import os
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.chdir(tempfile.mkdtemp())
os.environ.pop("PORT", None)
import config  # noqa: E402
import requests  # noqa: E402

config.PMS, config.AGENT_TOKEN = "oryx", "TOKEN"
config.ORYX_OFFICE = config.ORYX_USERNAME = config.ORYX_PASSWORD = ""
config.ORYX_PIPELINE, config.GHL_TIMEZONE = True, "America/Toronto"
import calendar_sync as cs  # noqa: E402
import clinic_time  # noqa: E402
import handlers  # noqa: E402
import pms  # noqa: E402
from agent.oryx_window import NotReady, OryxWindow  # noqa: E402
from pms.opendental import relay  # noqa: E402
from pms.oryx import client as oc  # noqa: E402
from pms.oryx import sync  # noqa: E402

failed = 0


def check(name, ok, more=""):
    global failed
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"   {more}"))
    failed += 0 if ok else 1


web = []
real_request = requests.request
requests.request = lambda *a, **k: (web.append(a), (_ for _ in ()).throw(requests.exceptions.ConnectionError("no web in tests")))[1]
said = []
handlers.log = sync.log = lambda t: said.append(str(t))

print("--- the Oryx API is off")
config.ORYX_OFFICE, config.ORYX_USERNAME, config.ORYX_PASSWORD = "abc.myoryx.ca", "u", "p"
for what in (lambda c: c.get_appointments("2026-12-29", "2026-12-30"), lambda c: c._login(), lambda c: c._get("/api/dso/v1/x"),
             lambda c: c.new_patients("2026-12-29", "2026-12-30")):
    try:
        what(oc.OryxClient()); got = None
    except Exception as e:
        got = e
    check("nothing is asked of the API, and it says why", isinstance(got, oc.ApiOff) and not web, (got, web))
check("a clinic whose API is off is left alone for long, not tried every 5 seconds", (sync._backoff_seconds(oc.ApiOff("x"), 1) or 0) >= 600)
config.ORYX_API = True
try:
    oc.OryxClient()._login()
except Exception:
    pass
check("only ORYX_API = True opens it (tests)", len(web) == 1)
del config.ORYX_API; web.clear()
config.ORYX_OFFICE = config.ORYX_USERNAME = config.ORYX_PASSWORD = ""

print("--- the clinic's computer")
TODAY = clinic_time.today()
day = lambda n: (TODAY + timedelta(days=n)).isoformat()
SCHEDULE, ASKED, STATE = {}, [], {"in": True, "bad": set(), "slow": 0.0}


def appt(n, d, hhmm="09:00", mins=30, chair=5, pat=1000, status="Confirmed", v=0, procs=(), new=False, created="2026-12-20T10:00:00", first="Ann", last="Test"):
    h, m = map(int, hhmm.split(":"))
    end = h * 60 + m + mins
    y, mo, dd = map(int, d.split("-"))
    return {"id": n, "v": v, "date": [y, mo, dd], "start": [h, m], "end": [end // 60, end % 60], "chair": chair, "patient": pat, "status": status,
            "new": new, "online": False, "background": False, "providers": [13],
            "procs": [{"id": 9000 + i, "code": c, "category": "Exam", "status": s, "fee": f} for i, (c, s, f) in enumerate(procs)],
            "who": None if pat is None else {"id": pat, "first": first, "last": last, "mobile": "+19055550100", "home": "", "email": "a@x.ca",
                                             "dob": [1990, 1, 5], "created": created, "source": ["Google search", "Friend or family"], "inactive": False}}


def put(*rows):
    SCHEDULE.clear()
    for r in rows:
        SCHEDULE.setdefault("%04d-%02d-%02d" % tuple(r["date"]), []).append(r)


def oryx(question, wait=None):
    ASKED.append(question)
    what, _, arg = question.partition(" ")
    time.sleep(STATE["slow"])
    if not STATE["in"]:
        raise NotReady("Oryx needs a sign-in on the clinic's computer")
    if arg in STATE["bad"]:
        raise NotReady("Oryx didn't answer in time")
    if what == "patient":
        return json.dumps([r for d in sorted(SCHEDULE) for r in SCHEDULE[d] if str(r["patient"]) == arg])
    if what == "chairs":
        return json.dumps([{"id": 5, "name": "Hygiene 1", "order": 1, "deleted": False}, {"id": 9, "name": "Old", "order": 2, "deleted": True}])
    return json.dumps(SCHEDULE.get(arg, []))


computer = OryxWindow("abc.myoryx.ca", command=["none"])
computer.ask = oryx
CARRIED = []
off = threading.Event()


def work():
    while not off.is_set():
        for job in relay.take_jobs(0.2):
            def one(j=job):
                a = computer.answer(j)
                CARRIED.append(a)
                relay.give_results([a])
            threading.Thread(target=one, daemon=True).start()


pms_client = pms.make_client()
t0 = time.time()
try:
    pms_client.get_appointments(day(0), day(1)); got = None
except Exception as e:
    got = e
check("the computer was never heard from: said at once, like an outage", isinstance(got, requests.ConnectionError) and time.time() - t0 < 2, got)
check("... in words about Oryx", "Oryx" in str(got) and "Open Dental" not in str(got), got)
threading.Thread(target=work, daemon=True).start(); time.sleep(0.3)
from pms.oryx.window import OryxWindowClient  # noqa: E402
check("a clinic with the program: read through it, no Oryx sign-in kept here", isinstance(pms_client, OryxWindowClient)
      and pms.make_client() is pms_client and not hasattr(pms_client, "pw"))

print("--- the day list in the shape the sync knows")
put(appt(1, day(0), "09:00", 45, chair=5, status="Arrived", procs=[("01103", "Scheduled", 191), ("02000", "Not Completed", 50)], new=True),
    appt(2, day(0), "10:00", pat=None, status="Unconfirmed"), appt(3, day(1), status="Cancelled"), appt(4, day(1), status="CancelledShortNotice"),
    appt(5, day(1), status="Rescheduled"), appt(6, day(0), "11:00", status="NoShow", pat=1001), appt(7, day(1), "12:00", status="CheckedoutCompleted", pat=1002,
         procs=[("01103", "Completed", 100), ("02000", "Scheduled", 40)]), appt(8, day(2)))
c = OryxWindowClient()
rows = {a["AptNum"]: a for a in c.get_appointments(day(0), day(1))}
check("those that hold a chair, and nothing else (as the list before)", sorted(rows) == ["1", "2", "6", "7"], sorted(rows))
a = rows.get("1") or {}
check("time, length, the real chair, the patient", (a.get("AptDateTime"), len(a.get("Pattern", "")), a.get("Op"), a.get("PatNum"), a.get("Providers"))
      == (day(0) + " 09:00:00", 9, "5", "1000", ["13"]), a)
check("Oryx's status, and arrived", a.get("OryxStatus") == "Arrived" and a.get("confirmed") == "Arrived" and a.get("AptStatus") == "Scheduled" and a.get("IsNewPatient") == "true", a)
check("a no-show, a checked-out visit", rows["6"]["AptStatus"] == "Broken" and rows["7"]["AptStatus"] == "Complete")
check("no patient: the chair is still taken", rows["2"]["PatNum"] is None and rows["2"]["Op"] == "5")
check("a later page is empty", c.get_appointments(day(0), day(1), offset=100) == [])
check("the fee before checkout: what is planned for it", [(p["ProcCode"], p["ProcFee"]) for p in c.get_procedures_for_appointment("1")] == [("01103", 191.0)])
check("... after checkout: only what was done", [(p["ProcCode"], p["ProcFee"]) for p in c.get_procedures_for_appointment("7")] == [("01103", 100.0)])
check("today's no-show is known", [p["ProcCode"] for p in c.get_patient_procedures(1001)] == ["D9986"])
p = c.get_patient(1000)
check("the patient", (p.get("FName"), p.get("LName"), p.get("WirelessPhone"), p.get("Email"), p.get("Birthdate"), p.get("PatientSource"))
      == ("Ann", "Test", "+19055550100", "a@x.ca", "1990-01-05", "Google search, Friend or family"), p)
check("known at once", c.knows_patient("1000") and not c.knows_patient("555"))
check("when they were added, in the clinic's time", c.patient_created_at(1000) == "2026-12-20T10:00:00" and c.patient_source_of(1000).startswith("Google"))
check("new patients: from the appointments it has read", [x["id"] for x in c.new_patients("2026-12-20", day(0))] == ["1000", "1001", "1002"]
      and c.new_patients("2026-12-21", day(0)) == [], c.new_patients("2026-12-20", day(0)))
check("chair names", c.get_operatories() == [{"OperatoryNum": "5", "OpName": "Hygiene 1"}])
check("the API was never used", not web)

print("--- not asking Oryx more than needed")
c = OryxWindowClient(); ASKED.clear(); CARRIED.clear()
c.get_appointments(day(0), day(60)); n = len(ASKED)
c.get_appointments(day(0), day(60))
check("61 days: asked once each, then remembered", n == 61 and len(ASKED) == 61, (n, len(ASKED)))
later = lambda s: c._days.update({k: dict(v, at=v["at"] - s) for k, v in c._days.items()})
from pms.oryx import window as ow_  # noqa: E402
real_now = clinic_time.now
def clock(hour): clinic_time.now = lambda *a: datetime.combine(TODAY, datetime.min.time()) + timedelta(hours=hour)
def after(seconds):
    """How many days, and which, are asked again when all were read so long ago."""
    c._days.update({k: dict(v, at=time.time() - seconds) for k, v in c._days.items()}); ASKED.clear(); c.get_appointments(day(0), day(60)); return [int((datetime.fromisoformat(a[4:]).date() - TODAY).days) for a in sorted(ASKED)]
clock(10)
check("while the clinic is open, as hard as is practical (Patrice, Dec 31: 'if its going to be instantly by looking too hard, then do it'): today every 3 seconds",
      after(2) == [] and after(3.5) == [0], ASKED)
check("... tomorrow every 5, the rest of the week every 10, the second week every 20, later days every minute",
      after(5.5) == [0, 1] and after(10.5) == list(range(7)) and after(20.5) == list(range(15)) and len(after(50)) == 15 and len(after(61)) == 61, ASKED)
clock(23)
check("at night, when nobody works in Oryx: seldom", after(25) == [] and after(31) == [0, 1] and after(121) == list(range(15)) and len(after(601)) == 61, ASKED)
def cost():
    """One minute of looking by day: (questions, megabytes); about 7 KB an appointment (Dec 29)."""
    size = lambda n: 7.2 * (68 if n == 0 else 34 if n <= 14 else 12); w = OryxWindowClient(); clock(10); ages = [w._age(TODAY + timedelta(days=n), TODAY, False) for n in range(61)]
    return sum(60 / a for a in ages), sum(60 / a * size(n) for n, a in enumerate(ages)) / 1000
check("... which the clinic's internet can carry: under 150 questions and 35 MB a minute", cost()[0] < 150 and cost()[1] < 35, cost())
config.ORYX_SLOWER = 3; clock(10); check("Oryx complains: one setting slows it all down", after(8) == [] and after(10) == [0], ASKED); del config.ORYX_SLOWER
clock(10); after(0); ASKED.clear()
later(4); ASKED.clear(); CARRIED.clear(); c.get_appointments(day(0), day(60)); c._days[day(1)]["at"] = 0; c.get_appointments(day(0), day(60))
check("4 seconds later: only what is due", sorted(ASKED) == [f"day {day(0)}", f"day {day(1)}"], ASKED)
check("... and nothing changed: no rows travel", all(json.loads(x["text"]) == {"same": True} for x in CARRIED) and len(CARRIED) == 2, CARRIED)
check("... with the same answer", len(c.get_appointments(day(0), day(1))) == 4)
later(1000); ASKED.clear(); c.get_appointments(day(0), day(60)); check("after a long while: all of it", len(ASKED) == 61, len(ASKED))
later(4); ASKED.clear(); c.get_appointments(day(40), day(40)); check("a single far day (someone books it): not older than 3 seconds", ASKED == [f"day {day(40)}"], ASKED)
ASKED.clear(); c.expect_fresh(day(40), day(40)); STATE["slow"] = 0.2
ts = [threading.Thread(target=c.get_appointments, args=(day(40), day(40))) for _ in range(6)]
[t.start() for t in ts]; [t.join(5) for t in ts]; STATE["slow"] = 0
check("the moment of booking: read again, once for all who ask", ASKED == [f"day {day(40)}"], ASKED)
ASKED.clear(); c.expect_fresh(day(0), day(60)); c.get_appointments(day(0), day(60))
check("the open form's watcher (every 5 s, all days) doesn't make it read everything", len(ASKED) <= 2, len(ASKED))
import scheduler  # noqa: E402
freshened = []
orig, scheduler._read_busy = scheduler._read_busy, lambda f, l: {}
scheduler._clients_cache.update(od=type("O", (), {"expect_fresh": lambda s, a, b: freshened.append((a, b))})(), ghl=object())
scheduler._busy(TODAY, TODAY, fresh=True); scheduler._busy(TODAY, TODAY)
check("the booking form says when it must be fresh", freshened == [(day(0), day(0))], freshened)
scheduler._read_busy = orig; scheduler._clients_cache.clear()

sync_every = sync._pace(); check("the sync itself keeps up with that", sync_every == (2, 60), sync_every)
config.ORYX_POLL_SECONDS, config.ORYX_FULL_SECONDS = 15, 300; check("... unless the clinic's own settings say otherwise", sync._pace() == (15, 300)); del config.ORYX_POLL_SECONDS, config.ORYX_FULL_SECONDS

print("--- something is wrong: never fewer appointments than there are")
later(1000); STATE["bad"].add(day(9))
try:
    c.get_appointments(day(0), day(14)); got = None
except Exception as e:
    got = e
check("one day can't be read: the whole look fails", isinstance(got, requests.ConnectionError) and "Open Dental" not in str(got), got)
STATE["bad"].clear(); STATE["in"] = False; later(1000)
try:
    c.get_appointments(day(0), day(1)); got = None
except Exception as e:
    got = e
check("signed out: said in plain words", "needs a sign-in" in str(got), got)
check("... tried again soon, but not every 5 seconds", 10 <= (sync._backoff_seconds(got, 1) or 0) <= 60 and (sync._backoff_seconds(got, 50) or 0) <= 60)
STATE["in"] = True
for bad in ("2026-13-45", "x"):
    try:
        c.get_appointments(bad, bad); got = None
    except ValueError as e:
        got = e
    check(f"a date that isn't one is refused ({bad})", got is not None)
try:
    c.get_appointments("2026-01-01", day(60)); got = None
except oc.ApiOff as e:
    got = e
check("years of everybody's appointments: refused, not hundreds of days read one by one", got is not None)
for what in (lambda: c._get("/api/dso/v1/x"), lambda: c._login(), lambda: c.procedures_changed_since("2026-01-01")):
    try:
        what(); got = None
    except oc.ApiOff as e:
        got = e
    check("what only the API has: refused", got is not None)

print("--- one patient, any time")
put(appt(20, "2026-11-20", status="CheckedoutCompleted", procs=[("01103", "Completed", 120)]), appt(21, day(3)), appt(22, day(4), pat=1001))
ASKED.clear()
mine = c.get_appointments("2026-01-01", day(400), pat_num=1000)
check("their visits only, with one question", [a["AptNum"] for a in mine] == ["20", "21"] and ASKED == ["patient 1000"], (mine, ASKED))
check("the value of an earlier visit", [p["ProcFee"] for p in c.get_procedures_for_appointment("20")] == [120.0])
check("only between the dates", [a["AptNum"] for a in c.get_appointments(day(0), day(3), pat_num=1000)] == ["21"])

print("--- the sync")
done = []
cs.od_block_event = lambda key, od, ghl: done.append(("block", key, od.get_appointment(key)["AptDateTime"][:10]))
cs.od_block_deleted = lambda key, ghl: done.append(("unblock", key))
handlers.od_appointment_event = lambda key, od, ghl, contact_id=None: (done.append(("card", key)), handlers.save_map(dict(handlers.load_map(), **{key: {}})))
handlers.od_appointment_deleted = lambda key, ghl, why="": done.append(("card gone", key))
handlers._mark_no_show = lambda *a: done.append(("no show", a[0]))
sync._revalue_cards_once = lambda *a: 0
sync._patient_sync_contact = sync._carded_contact = lambda *a: None
cs.calendar_for_op = lambda op: None
ghl = object()
base = [appt(30 + i, day(2 + i), pat=2000 + i) for i in range(6)]
put(*base); c = OryxWindowClient(); sync.poll_once(c, ghl); done.clear()
extra = [appt(40, day(5), "15:00", pat=3000), appt(41, day(5), "16:00", pat=None)]
put(*base, *extra); later(1000); sync.poll_once(c, ghl)
check("a new booking: its time and its card; one without a patient: only its time", sorted(done) == sorted([("block", "40", day(5)), ("block", "41", day(5)), ("card", "40")]), done)
check("... and nobody is looked for as its patient", not any("patient list yet" in s for s in said), said[-3:])
done.clear(); moved = appt(40, day(45), "15:00", pat=3000, v=1)
put(*base, extra[1], moved)
c._days.update({day(5): dict(c._days[day(5)], at=0)})          # its old day is read again; the far one was read a minute ago
sync.poll_recent(c, ghl)
check("moved far ahead, that day read a minute ago: not taken for a cancellation", ("card gone", "40") not in done and ("unblock", "40") not in done, done)
sync.poll_recent(c, ghl)
check("... and its new day is followed right after", ("block", "40", day(45)) in done and ("card gone", "40") not in done, done)
done.clear(); put(*base, extra[1], dict(moved, status="Cancelled")); later(1000); sync.poll_once(c, ghl)
check("cancelled: its time is free and the card knows", ("unblock", "40") in done and ("card gone", "40") in done, done)
done.clear(); put(*base); later(1000); sync.poll_once(c, ghl); check("one without a patient is gone: its time is free", done == [("unblock", "41")], done)
done.clear(); put(*base[1:]); real_ask = computer.ask


def no_patient(q, wait=None):
    if q.startswith("patient"):
        raise NotReady("Oryx didn't answer in time")
    return real_ask(q)


computer.ask = no_patient; later(1000); sync.poll_once(c, ghl)
check("gone, but Oryx can't confirm it: nothing is removed yet", done == [], done)
computer.ask = real_ask; later(1000); sync.poll_once(c, ghl); check("... until it can", ("unblock", "30") in done, done)

print("--- the booking form while no computer can read Oryx (Patrice, Dec 30: the last known times, as for Open Dental)")
class NoGHL:
    def get_calendar_events(self, *a): return []


config.CALENDAR_MAP, config.NON_BLOCKING_APT_STATUSES = [{"ghl_calendar_id": "cal", "op": "5"}], getattr(config, "NON_BLOCKING_APT_STATUSES", ["Broken", "UnschedList"])
put(appt(50, day(3), "10:00", 60, pat=5000, first="Zelda", last="Quill"), appt(51, day(3), "14:00", chair=6)); done.clear()
scheduler._clients_cache.update(od=OryxWindowClient(), ghl=NoGHL())
D3 = TODAY + timedelta(days=3)
at = lambda b: [(a.strftime("%H:%M"), z.strftime("%H:%M")) for a, z in b["cal"]]
check("while it's on, the whole booking window is kept every 10 minutes", scheduler.remember_ahead() is True)
kept = open(scheduler.LAST_FILE, encoding="utf-8").read()
check("... without anything about a patient", not any(x in kept for x in ("Zelda", "Quill", "5000", "a@x.ca", "905555")), kept[:200])
STATE["in"] = False; scheduler._clients_cache["od"] = OryxWindowClient()
check("Oryx is signed out, or nobody is signed in to Windows: the last known times", at(scheduler._busy(D3, D3)) == [("10:00", "11:00")], scheduler._busy(D3, D3))
check("... also at the moment of booking", at(scheduler._busy(D3, D3, fresh=True)) == [("10:00", "11:00")])
real_oryx, scheduler._oryx = scheduler._oryx, lambda: False
try:
    scheduler._busy(D3, D3, fresh=True); got = None
except scheduler.ScheduleUnreadable as e:
    got = e
scheduler._oryx = real_oryx
check("Open Dental that can't be read while its computer is on: as before, no old times", got is not None)
STATE["in"] = True; put(appt(50, day(3), "10:00", 60), appt(52, day(3), "12:00", 30))
check("it can be read again: what's really there, at once", at(scheduler._busy(D3, D3, fresh=True)) == [("10:00", "11:00"), ("12:00", "12:30")])
real_online, relay.agent_online = relay.agent_online, lambda now=None: False
check("the computer is off: the last known times", scheduler._computer_off() and at(scheduler._busy(D3, D3, fresh=True)) == [("10:00", "11:00"), ("12:00", "12:30")])
far = TODAY + timedelta(days=200)
b = scheduler._busy(far, far, fresh=True)["cal"]
check("a day it never read: no times that day", len(b) == 1 and (b[0][1] - b[0][0]).days == 1, b)
check("nothing is kept over what's known while it's off", scheduler.remember_ahead() is False)
relay.agent_online = real_online; scheduler._clients_cache.clear(); scheduler._busy_cache.clear(); put(*base[1:])

print("--- the server around it")
import launcher  # noqa: E402
need = {n: "x" for n in launcher.PER_CLINIC_REQUIRED}
check("a clinic with the program needs no Oryx sign-in on the server", launcher.missing_settings(dict(need, CFG_PMS="oryx", AGENT_TOKEN="T")) == [])
check("without it: as before", "ORYX_PASSWORD" in launcher.missing_settings(dict(need, CFG_PMS="oryx")))
r = relay.run_for_helper("GET", f"/oryx/day/{day(3)}", {}, None, 20)
check("a dashboard helper's question goes to the clinic's computer", r.get("status") == 200 and [x["id"] for x in json.loads(r["text"])["rows"]] == [31], r)
posted = []
real_post, requests.post = requests.post, lambda url, **k: (posted.append((url, k["json"]["path"])), type("R", (), {"status_code": 200, "json": lambda s: r})())[1]
os.environ.update(PORT="0", CLINIC_ID="ox1", FRONT_DOOR_PORT="9999")
OryxWindowClient().get_appointments(day(2), day(2))
check("... handed to the clinic's sync, which has the computer", posted == [("http://127.0.0.1:9999/c/ox1/agent/relay", f"/oryx/day/{day(2)}")], posted)
requests.post = real_post; [os.environ.pop(k) for k in ("PORT", "CLINIC_ID", "FRONT_DOOR_PORT")]
import webhook_server as ws  # noqa: E402
nudged, queued = [], []
pms.nudge, ws.enqueue, ws.CONNECT_ONLY, ws._back_at[0] = (lambda *a: nudged.append(1)), (lambda *a, **k: queued.append(a)), False, 0.0
cl = ws.app.test_client()
b = cl.post("/agent/back", json={"why": "Oryx is ready"}, headers={"X-Agent-Token": "TOKEN"})
check("Oryx is ready again: looked at now, nothing about Open Dental is queued", b.status_code == 200 and nudged == [1] and queued == [], (b.status_code, nudged, queued))
check("... only with the clinic's own token", cl.post("/agent/back", json={}, headers={"X-Agent-Token": "x"}).status_code == 401)
off.set(); time.sleep(0.3); relay._state["last_seen"] = time.time() - 100
t0 = time.time()
try:
    OryxWindowClient().get_appointments(day(0), day(20)); got = None
except Exception as e:
    got = e
check("the computer is off: said at once", isinstance(got, requests.ConnectionError) and time.time() - t0 < 2 and "computer" in str(got), got)
check("no patient's name in the server's log", not any(x in s for s in said for x in ("Ann", "a@x.ca", "9055550100")), [s for s in said if "Ann" in s][:2])
check("the API was never used, from start to end", not web, web)
requests.request = real_request
print("ALL ORYX WINDOW CLIENT TESTS PASSED" if not failed else f"{failed} FAILED")
sys.stdout.flush(); os._exit(1 if failed else 0)

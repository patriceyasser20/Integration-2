"""Bookings into Oryx, the whole way (Dec 31): a GHL booking -> the server's own queue -> the relay -> the clinic program ->
the job in Oryx's page, and back. Only GHL and Oryx's page are stand-ins (the page's own part: test_oryx_write.py). No network.
python test_oryx_booking.py"""
import copy
import json
import os
import re
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
TMP = tempfile.mkdtemp(); os.chdir(TMP)
os.environ.pop("PORT", None)
import requests  # noqa: E402
import config  # noqa: E402

config.PMS, config.AGENT_TOKEN, config.ORYX_WRITES = "oryx", "TOKEN", "test"
config.ORYX_OFFICE = config.ORYX_USERNAME = config.ORYX_PASSWORD = ""
config.ORYX_PIPELINE, config.GHL_TIMEZONE, config.ORYX_SYNC_PATIENTS = False, "America/Toronto", False
config.GHL_STAGE_ID_NEW_APPOINTMENT, config.GHL_PIPELINE_ID, config.WEBHOOK_SECRET = "S_BOOKED", "P", "s3cret"
config.CALENDAR_MAP = [{"ghl_calendar_id": "CAL4", "op": "4"}, {"ghl_calendar_id": "CAL5", "op": "5", "prov": "13"}, {"ghl_calendar_id": "CALX", "op": "*"},
                       {"ghl_calendar_id": "CALP", "provider": "6"}, {"ghl_calendar_id": "CAL7", "op": "7"}]
config.DOUBLE_BOOK_OPS, config.PREVENT_DOUBLE_BOOKING = ["7"], True
import webhook_server as ws  # noqa: E402
import calendar_sync as cs  # noqa: E402
import clinic_notify  # noqa: E402
import clinic_time  # noqa: E402
import handlers  # noqa: E402
import pms  # noqa: E402
import problem_help  # noqa: E402
import problems  # noqa: E402
import scheduler  # noqa: E402
from agent.oryx_window import NotReady, OryxWindow  # noqa: E402
from pms.opendental import relay  # noqa: E402
from pms.oryx import client as oc, sync  # noqa: E402
from pms.oryx.window import OryxWindowClient  # noqa: E402

failed = 0


def check(name, ok, more=""):
    global failed
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"   {str(more)[:700]}"))
    failed += 0 if ok else 1


said = []
for m in (handlers, sync, ws, cs, scheduler):
    m.log = lambda t: said.append(str(t))
TODAY = clinic_time.today()
D = lambda n: (TODAY + timedelta(days=n)).isoformat()
nums = lambda d: [int(x) for x in d.split("-")]
mins = lambda t: t[0] * 60 + t[1]
clock = lambda n: [n // 60, n % 60]
OFF = ("Cancelled", "CancelledShortNotice", "Rescheduled")


class Page:
    """Oryx's page part, answering as oryx_page.js does."""

    def __init__(self):
        self.a, self.p, self.jobs, self.n = {}, {}, [], 500
        self.off = self.lose = self.after = self.before = self.old = self.mute = None

    def person(self, n, first, last, phone="", email="", created="2020-01-01T10:00:00"):
        self.p[n] = {"id": n, "first": first, "last": last, "mobile": phone, "home": "", "email": email, "dob": None, "created": created, "source": [], "inactive": False}

    def put(self, n, pat, d, start, length=60, chair=4, status="Unconfirmed", provs=(6,)):
        self.a[n] = {"id": n, "v": 0, "date": nums(d), "start": clock(start), "end": clock(start + length), "chair": chair, "patient": pat, "status": status, "new": False, "online": False,
                     "background": False, "providers": list(provs), "procs": []}
        return self.a[n]

    def row(self, n): return copy.deepcopy(dict(self.a[n], who=self.p.get(self.a[n]["patient"])))
    def on(self, d): return [n for n in self.a if self.a[n]["date"] == nums(d)]
    def live(self): return sorted(n for n in self.a if self.a[n]["status"] not in OFF)
    def where(self, n): return ("%04d-%02d-%02d" % tuple(self.a[n]["date"]), "%02d:%02d" % tuple(self.a[n]["start"]), self.a[n]["chair"], self.a[n]["status"])

    def ask(self, q, wait=None):
        if self.off:
            raise NotReady(self.off)
        what, _, arg = q.partition(" ")
        if what == "day":
            out = json.dumps([self.row(n) for n in self.on(arg)])
            if self.before:
                self.before(arg)
            return out
        if what == "patient":
            return json.dumps([self.row(n) for n in self.a if str(self.a[n]["patient"]) == arg])
        if what == "do":
            from urllib.parse import unquote
            j = json.loads(unquote(arg)); self.jobs.append(j)
            if self.old:
                raise ValueError("not a question the window knows")
            r = getattr(self, "do_" + j["job"])(dict(j))
            if self.lose:
                self.lose -= 1
                raise NotReady("Oryx didn't answer in time")
            return json.dumps(r)
        return "[]"

    def clash(self, d, s, e, chair, me):
        return any(n != me and self.a[n]["chair"] == chair and self.a[n]["status"] not in OFF and mins(self.a[n]["start"]) < e and mins(self.a[n]["end"]) > s for n in self.on(d))

    def mine(self, first, last): return first.strip().lower() == "profound" and re.match(r"(test|run.*)$", last.strip().lower())

    def do_patient(self, j):
        if not self.mine(j["first"], j["last"]): return {"ok": False, "why": "notours"}
        for n, p in self.p.items():
            if (p["first"].lower(), p["last"].lower()) == (j["first"].lower(), j["last"].lower()) and (j["phone"] and j["phone"][-10:] == p["mobile"][-10:] or j["email"] and j["email"] == p["email"]):
                return {"ok": True, "what": "found", "patient": n, "created": p["created"], "reach": None}
        if j.get("look"): return {"ok": False, "why": "gone"}
        self.n += 1; self.person(self.n, j["first"], j["last"], j["phone"], j["email"], datetime.now().isoformat()); self.p[self.n]["sex"] = j.get("sex")
        return {"ok": True, "what": "created", "patient": self.n, "created": "", "reach": None}

    def do_book(self, j):
        p = self.p.get(j["patient"]); s = int(j["start"][:2]) * 60 + int(j["start"][3:])
        if not p: return {"ok": False, "why": "gone"}
        if not self.mine(p["first"], p["last"]): return {"ok": False, "why": "notours"}
        for n in self.on(j["date"]):
            if self.a[n]["patient"] == j["patient"] and mins(self.a[n]["start"]) == s and self.a[n]["status"] not in OFF: return {"ok": True, "what": "already", "appt": self.row(n)}
        if not j.get("beside") and self.clash(j["date"], s, s + j["mins"], j["chair"], 0): return {"ok": False, "why": "taken"}
        self.n += 1; n = self.n; self.put(n, j["patient"], j["date"], s, j["mins"], j["chair"], j["status"], [j["provider"]])
        left = [c for c in j.get("codes") or [] if c not in ("01103", "02144")]
        self.a[n].update(note=j.get("note"), procs=[{"id": 1, "code": c, "category": "Exam", "status": "Scheduled", "fee": 191.0} for c in j.get("codes") or [] if c not in left])
        if self.after: self.after(); self.after = None
        if not j.get("beside") and self.clash(j["date"], s, s + j["mins"], j["chair"], n):
            r = self.row(n); self.a[n].update(status="Cancelled", v=1); return {"ok": False, "why": "taken", "undone": True, "appt": r}
        return {"ok": True, "what": "booked", "appt": self.row(n), **({"left": left} if left else {}), **({"noted": not self.mute} if j.get("note") else {})}

    def touch(self, n):
        a = self.a.get(n); p = a and self.p.get(a["patient"])
        return "gone" if not a else "" if p and self.mine(p["first"], p["last"]) else "notours"

    def do_move(self, j):
        why = self.touch(j["id"]); n = j["id"]; s = int(j["start"][:2]) * 60 + int(j["start"][3:])
        if why: return {"ok": False, "why": why}
        a = self.a[n]
        if a["status"] in OFF: return {"ok": False, "why": "gone"}
        if (a["date"], mins(a["start"]), mins(a["end"]), a["chair"]) == (nums(j["date"]), s, s + j["mins"], j["chair"]): return {"ok": True, "what": "already", "appt": self.row(n)}
        if a["status"] not in ("Unconfirmed", "Confirmed"): return {"ok": False, "why": "started"}
        w = j.get("was")
        if w and (a["date"], "%02d:%02d" % tuple(a["start"]), a["chair"]) != (nums(w["date"]), w["start"], w["chair"]): return {"ok": False, "why": "changed", "appt": self.row(n)}
        if not j.get("beside") and self.clash(j["date"], s, s + j["mins"], j["chair"], n): return {"ok": False, "why": "taken"}
        a.update(date=nums(j["date"]), start=clock(s), end=clock(s + j["mins"]), chair=j["chair"], v=a["v"] + 1)
        return {"ok": True, "what": "moved", "appt": self.row(n)}

    def do_status(self, j):
        why = self.touch(j["id"]); n = j["id"]
        if why: return {"ok": False, "why": why}
        a = self.a[n]
        if a["status"] == j["to"] or j["to"] == "Cancelled" and a["status"] in OFF: return {"ok": True, "what": "already", "appt": self.row(n)}
        if a["status"] in OFF: return {"ok": False, "why": "gone"}
        if a["status"] not in ("Unconfirmed", "Confirmed"): return {"ok": True, "what": "already", "appt": self.row(n)} if j["to"] == "Confirmed" else {"ok": False, "why": "started"}
        a.update(status=j["to"], v=a["v"] + 1)
        return {"ok": True, "what": j["to"].lower(), "appt": self.row(n)}


def http404():
    r = requests.Response(); r.status_code = 404
    return requests.HTTPError("404 not found", response=r)


class GHL:
    def __init__(self):
        self.ev, self.blocks, self.calls, self.k, self.opps = {}, {}, [], 0, {}
        self.contacts = {"CT": {"id": "CT", "firstName": "Profound", "lastName": "Test", "phone": "+14165550196", "email": "pt@example.com", "tags": ["online booking"], "dateAdded": "2026-12-01T10:00:00Z"},
                         "CR": {"id": "CR", "firstName": "Marguerite", "lastName": "Oleander", "phone": "+14165550111", "email": "mo@example.com"},
                         "CN": {"id": "CN", "firstName": "Profound", "lastName": "Run Nine", "phone": "+14165550199", "email": "rn@example.com", "tags": ["online booking"], "dateAdded": "2026-12-30T10:00:00Z"}}

    def book(self, eid, cid, cal, d, start, length=60, status="confirmed", **more):
        s = datetime.fromisoformat(d) + timedelta(minutes=start)
        self.ev[eid] = dict({"contactId": cid, "calendarId": cal, "startTime": cs._iso(s), "endTime": cs._iso(s + timedelta(minutes=length)), "appointmentStatus": status, "title": "Exam"}, **more)

    def when(self, eid): return cs._fmt(cs._local(self.ev[eid]["startTime"]))[:16]
    def get_calendar_appointment(self, eid):
        self.calls.append(("get", eid))
        if eid not in self.ev: raise http404()
        return dict(self.ev[eid])
    def set_calendar_appointment_status(self, eid, st): self.ev[eid]["appointmentStatus"] = st; self.calls.append(("status", eid, st))
    def update_calendar_appointment_time(self, eid, cal, s, e, user_id=None): self.ev[eid].update(calendarId=cal, startTime=s, endTime=e); self.calls.append(("time", eid))
    def get_calendar_events(self, cal, lo, hi, *a, **k):
        return [dict(v, id=i) for i, v in self.ev.items() if v["calendarId"] == cal and lo <= datetime.fromisoformat(v["startTime"]).timestamp() * 1000 < hi]
    def get_blocked_slots(self, cal, *a, **k): return [dict(v, id=i) for i, v in self.blocks.items() if v["calendarId"] == cal]
    def create_block_slot(self, cal, s, e, title="", user_id=None):
        self.k += 1; self.blocks[f"B{self.k}"] = {"calendarId": cal, "startTime": s, "endTime": e, "title": title}; return {"id": f"B{self.k}"}
    def update_block_slot(self, b, cal, s, e, title="", user_id=None): self.blocks[b].update(calendarId=cal, startTime=s, endTime=e, title=title)
    def delete_calendar_event(self, i):
        self.calls.append(("delete", i)); self.ev.pop(i, None); self.blocks.pop(i, None)
    def get_contact(self, c): return dict(self.contacts[c])
    def update_contact_name(self, c, first, last): self.calls.append(("rename", c, first, last)); self.contacts[c].update(firstName=first, lastName=last)
    def add_contact_tags(self, *a): pass
    def remove_contact_tags(self, *a): pass
    def get_custom_field_ids(self, *a): return {}
    def search_opportunities_by_contact(self, *a, **k): return []
    def get_pipeline_stage_ids(self, *a): return ["S_LEAD", "S_BOOKED"]
    def create_opportunity(self, **k): self.calls.append(("card", k["contact_id"])); return {"opportunity": {"id": "O1"}}
    def _names_match(self, c, f, l): return True


page, g = Page(), GHL()
computer = OryxWindow("abc.myoryx.ca", command=["none"]); computer.ask = lambda q, wait=None: page.ask(q, wait)
up = threading.Event(); up.set()


def work():
    while True:
        if not up.is_set():
            time.sleep(0.05); continue
        for job in relay.take_jobs(0.1, who="PC1"):
            threading.Thread(target=lambda j=job: relay.give_results([computer.answer(j)]), daemon=True).start()


threading.Thread(target=work, daemon=True).start()
ws.GHLClient = lambda: g
ws.RETRY_DELAY_SECONDS, ws.OD_OUTAGE_DELAYS, relay.LONG_POLL_SECONDS = 0.05, (0.2, 0.2, 0.2), 1
relay.seen(who="PC1", host="PC", version="0.7.18", oryx="in")
import queue  # noqa: E402
od = pms.make_client()


def fresh():
    """A new day: nothing noted anywhere."""
    global page
    if threading.active_count() > 3: idle()          # what the last test left in the queue belongs to it
    page = Page(); page.person(18474, "Profound", "Test", "+14165550196", "pt@example.com"); page.person(20, "Marguerite", "Oleander", "+14165550111", "mo@example.com")
    page.put(90, 20, D(3), 15 * 60, chair=4, provs=[11]); page.put(91, 20, D(30), 15 * 60, chair=4, provs=[11])
    g.__init__(); said.clear()
    for f in os.listdir(TMP):
        os.remove(os.path.join(TMP, f)) if os.path.isfile(os.path.join(TMP, f)) else None
    od.__init__(); relay._reset_for_tests(); relay.seen(who="PC1", host="PC", version="0.7.18", oryx="in")
    ws._waiting_writes.clear(); ws._back_at[0] = 0.0
    from pms.oryx import bookings
    bookings._not_ours.clear(); bookings._answers.clear()


def idle(seconds=8):
    end = time.time() + seconds
    while time.time() < end:
        if not ws.work.unfinished_tasks and not ws.slow_work.unfinished_tasks:
            return True
        time.sleep(0.02)
    return False


def event(eid): ws.enqueue("ghl_appt", eid); idle()
poll = lambda: sync.poll_once(od, g)
jobs = lambda *k: [j for j in page.jobs if not k or j["job"] in k]
probs = lambda: {k: v for k, v in problems._load().items() if isinstance(v, dict) and not v.get("resolved")}
link = lambda e: cs._state()["ghl"].get(e) or {}
ours = lambda: [n for n in page.live() if n not in (90, 91)]
aside = lambda s: od._days.update({k: dict(v, at=v["at"] - s) for k, v in od._days.items()})
fresh()
threading.Thread(target=ws.worker, args=(ws.work,), daemon=True).start()
threading.Thread(target=ws.worker, args=(ws.slow_work,), daemon=True).start()

print("--- a booking")
g.book("E1", "CT", "CAL4", D(3), 9 * 60); event("E1")
check("the test patient's booking is in Oryx: day, time, length, chair, unconfirmed", len(ours()) == 1 and page.where(ours()[0]) == (D(3), "09:00", 4, "Unconfirmed") and page.a[ours()[0]]["end"] == [10, 0], (page.jobs, said[-5:]))
n = ours()[0] if ours() else 0
check("on the patient Oryx already has", page.a.get(n, {}).get("patient") == 18474 and len(page.p) == 2 and [j for j in jobs("patient")] and all(j.get("look") for j in jobs("patient")), page.jobs)
check("with the provider who works in that chair that day", page.a.get(n, {}).get("providers") == [11], page.a.get(n))
check("the booking and the appointment belong together", str(link("E1").get("apt_num")) == str(n) and link("E1").get("ours") is True, link("E1"))
check("the clinic's patient already: existing, not a new one", (handlers.load_contacts().get("CT") or {}).get("status") == "existing", handlers.load_contacts())
check("no problem, no card (the pipeline is off at this clinic)", not probs() and not [c for c in g.calls if c[0] == "card"], (probs(), g.calls))
before = len(page.jobs); poll()
check("the reader sees it: no gray time next to its own booking", not [b for b in g.blocks.values() if cs._local(b["startTime"]).hour == 9] and len(page.jobs) == before, g.blocks)
event("E1"); check("the same event again: nothing", len(jobs("book")) == 1 and len(ours()) == 1)
check("nothing about Open Dental in the log's facts is needed; no phone or email in it", not any("4165550196" in s or "pt@" in s for s in said), said)

fresh(); g.book("E2", "CN", "CAL5", D(3), 11 * 60, 30); contacts = {"CN": {"gender": "Female", "status": "lead"}}; handlers.save_contacts(contacts); event("E2")
n = ours()[0] if ours() else 0
check("somebody new: created in Oryx, then booked", n and page.p[page.a[n]["patient"]]["last"] == "Run Nine" and page.where(n) == (D(3), "11:00", 5, "Unconfirmed") and page.a[n]["end"] == [11, 30], (page.jobs, said[-4:]))
check("... with the sex from the form, and the calendar's own provider", n and page.p[page.a[n]["patient"]]["sex"] == "Female" and page.a[n]["providers"] == [13], page.jobs)
check("... a new patient", handlers.load_contacts()["CN"].get("status") == "new" and jobs("book")[0].get("new") is True, handlers.load_contacts())

print("--- the treatment and a note")
config.SCHEDULER_TYPES = [{"id": "np", "name": "New Patient Exam", "minutes": 60, "codes": ["01103"]}, {"id": "im", "name": "Dental Implants", "minutes": 30}, {"id": "x", "name": "Odd", "minutes": 30, "codes": ["01103", "99999", "not a code!"]}]
def one(title, **k): fresh(); g.book("E1", "CT", "CAL4", D(3), 9 * 60, **k); g.ev["E1"]["title"] = title; event("E1"); return page.a[ours()[0]] if ours() else {}
a = one("New Patient Exam"); check("a service with a code: the treatment and the note", [p["code"] for p in a["procs"]] == ["01103"] and a["note"] == "Booked online: New Patient Exam", a)
a = one("Dental Implants"); check("a service without a code: only the note, never Open Dental's default code", a["procs"] == [] and a["note"] == "Booked online: Dental Implants" and not jobs("book")[0].get("codes"), page.jobs)
a = one("Odd"); check("a code Oryx doesn't have, and one that isn't a code: booked with the rest, and the log says which", [p["code"] for p in a["procs"]] == ["01103"] and jobs("book")[0]["codes"] == ["01103", "99999"] and any("99999" in s and "not a code!" in s for s in said), (page.jobs, said[-4:]))
fresh(); page.mute = True; g.book("E1", "CT", "CAL4", D(3), 9 * 60); event("E1"); check("the note didn't get there: booked and linked all the same, and the log says so", len(ours()) == 1 and link("E1") and not probs() and any("without its note" in s for s in said), said[-3:])
a = one("Profound Test 4165550196"); check("a title that isn't a service (GHL's own booking page puts names in it): not repeated", a["note"] == "Booked online", a)
a = one("New Patient Exam", createdBy={"source": "calendar_page", "userId": "u"}); check("booked by the clinic in GHL: said so", a["note"] == "Booked in GHL: New Patient Exam", a)
fresh(); real_labels = cs._procedure_labels; cs._procedure_labels = lambda *k: ["02144 Four X-rays - $64.00"]; g.book("E1", "CT", "CAL4", D(3), 9 * 60); event("E1"); cs._procedure_labels = real_labels
check("picked in GHL's own list of procedures: that one, without the price", page.a[ours()[0]]["note"] == "Booked online: 02144 Four X-rays" and jobs("book")[0]["codes"] == ["02144"], page.jobs)
config.SCHEDULER_TYPES = []

print("--- everybody else: exactly as today")
fresh(); g.book("R1", "CR", "CAL4", D(3), 9 * 60); event("R1")
check("a real patient's booking isn't sent to Oryx (Patrice: only the test patient)", not page.jobs and not ours() and not probs() and g.ev["R1"]["appointmentStatus"] == "confirmed", (page.jobs, probs()))
page.put(70, 20, D(3), 9 * 60, chair=4); aside(1000); poll()
check("the front desk enters it, and it's linked, as before", str(link("R1").get("apt_num")) == "70" and not link("R1").get("ours"), link("R1"))
g.ev["R1"]["appointmentStatus"] = "cancelled"; event("R1"); check("cancelled in GHL: Oryx keeps it, as before", page.a[70]["status"] == "Unconfirmed" and not page.jobs and not probs(), page.jobs)
g.book("R1", "CR", "CAL4", D(4), 13 * 60); event("R1"); check("moved in GHL: Oryx keeps it", page.where(70)[1] == "09:00" and not page.jobs)
g.ev.pop("R1"); event("R1"); check("deleted in GHL: Oryx keeps it", page.where(70)[3] == "Unconfirmed" and not page.jobs and link("R1"))
text = lambda name: clinic_notify._message([{"name": name, "type": "Exam", "minutes": 60, "when": "x", "phone": "", "email": "", "dob": "", "gender": ""}])[1]
check("the clinic's email: add a real patient by hand; the test patient goes in by itself", "NOT in Oryx yet" in text("Marguerite Oleander") and "automatically" in text("Profound Test"), text("Profound Test"))
check("... a family with a real patient in it: by hand", "NOT in Oryx yet" in clinic_notify._message([{"name": x, "type": "E", "minutes": 5, "when": "x", "phone": "", "email": ""} for x in ("Profound Test", "Ann Real")])[1])
fresh(); config.ORYX_WRITES = ""; g.book("E1", "CT", "CAL4", D(3), 9 * 60); event("E1")
check("the switch is off: nobody's booking is sent", not page.jobs and not ours()); config.ORYX_WRITES = "test"
for bad in ("true", "all", True, "on"):
    config.ORYX_WRITES = bad; check(f"only the word test switches it on: {bad!r}", pms.writing() is None)
config.ORYX_WRITES = "test"
config.PMS = "opendental"; check("nothing of it at an Open Dental clinic", pms.writing() is None); config.PMS = "oryx"

print("--- the time is taken")
fresh(); page.put(71, 20, D(3), 9 * 60 + 30, chair=4); g.book("E1", "CT", "CAL4", D(3), 9 * 60); event("E1")
check("by the front desk before it got there: not saved, the GHL booking is cancelled", ours() == [71] and g.ev["E1"]["appointmentStatus"] == "cancelled", (ours(), g.ev))
p = list(probs().values()); h = problem_help.explain(p[0], pms="Oryx") if p else {}
check("... and the clinic is told to call them", len(p) == 1 and p[0]["kind"] == "waited_taken" and "call the patient" in h["todo"], p)
check("... in Oryx's words", "Open Dental" not in json.dumps(h) and "Unscheduled" not in json.dumps(h), h)
fresh(); page.after = lambda: page.put(72, 20, D(3), 9 * 60 + 30, chair=4); g.book("E1", "CT", "CAL4", D(3), 9 * 60); event("E1")
check("at that very moment: the front desk's stays, ours is gone", ours() == [72] and g.ev["E1"]["appointmentStatus"] == "cancelled" and len(probs()) == 1, (ours(), probs()))
fresh(); page.put(73, 20, D(3), 9 * 60, chair=7); g.book("E1", "CT", "CAL7", D(3), 9 * 60); event("E1")
check("a chair that allows two at once: next to it", len(ours()) == 2 and jobs("book")[0].get("beside") is True and not probs(), (page.jobs, probs()))
fresh(); page.put(74, 20, D(3), 9 * 60, chair=4); g.book("E1", "CT", "CAL4", D(3), 9 * 60, createdBy={"source": "calendar_page", "userId": "u"}); event("E1")
check("booked by the clinic itself in GHL onto a taken time: it goes in, and the Problems page says both are there", len(ours()) == 2 and [v["kind"] for v in probs().values()] == ["double_booked"], (ours(), probs()))
fresh(); page.put(75, 18474, D(3), 9 * 60 + 30, chair=5); g.book("E1", "CT", "CAL4", D(3), 9 * 60); event("E1")
check("the same patient is there already then: no second one", ours() == [75] and not jobs("book") and g.ev["E1"]["appointmentStatus"] == "cancelled", (ours(), page.jobs))

print("--- the computer is off, answers get lost")
fresh(); page.off = "Oryx needs a sign-in on the clinic's computer"; g.book("E1", "CT", "CAL4", D(3), 9 * 60); ws.enqueue("ghl_appt", "E1"); time.sleep(0.15)
p = probs().get("waiting:E1") or {}; h = problem_help.explain(p, pms="Oryx") if p else {}
check("Oryx is signed out: it waits, on the Problems page, in Oryx's words", p.get("kind") == "waiting" and "Open Dental" not in json.dumps(h) and "Open Dental" not in str(p.get("text")), (probs(), h))
page.off = None; time.sleep(1.0); idle()
check("... and goes in when it's back; nothing is left on that page", len(ours()) == 1 and not probs(), (ours(), probs(), said[-4:]))
fresh(); page.lose = 0; g.book("E1", "CT", "CAL4", D(3), 9 * 60)
real_do = page.do_book
def lost(j): page.lose = 1; r = real_do(j); page.do_book = real_do; return r
page.do_book = lost; event("E1"); time.sleep(0.6); idle()
check("saved, but the answer got lost: one appointment, linked", len(ours()) == 1 and str(link("E1").get("apt_num")) == str(ours()[0]) and not probs(), (ours(), link("E1"), probs(), said[-5:]))
fresh(); up.clear(); time.sleep(0.4); relay._state["last_seen"] = time.time() - 100; g.book("E1", "CT", "CAL4", D(3), 9 * 60); event("E1")
check("the computer is off: it waits for it", ("ghl_appt", "E1") in ws._waiting_writes and "waiting:E1" in probs() and not ours(), (ws._waiting_writes, probs()))
real_nudge, pms.nudge = pms.nudge, lambda *a: None
relay.seen(who="PC1", host="PC", version="0.7.18", oryx="in"); up.set(); ws.CONNECT_ONLY = False; ws.computer_back("test"); time.sleep(0.2); idle()
check("it's back: written at once, once", len(ours()) == 1 and not probs() and not ws._waiting_writes, (ours(), probs(), ws._waiting_writes))
pms.nudge = real_nudge
fresh(); page.old = True; g.book("E1", "CT", "CAL4", D(3), 9 * 60); ws.enqueue("ghl_appt", "E1"); time.sleep(0.3)
check("a program too old for this: it waits, and says why", "waiting:E1" in probs() and any("newer version" in s for s in said), (probs(), said[-3:]))
page.old = None; time.sleep(1.0); idle()

print("--- the booking form hears Oryx's answer (Patrice, Dec 31: the patient is told right there)")
app = ws.app.test_client(); made = []
config.SCHEDULER_TYPES = [{"id": "ex", "name": "Exam", "minutes": 60}]
config.SCHEDULER_HOURS = {d: [("08:00", "18:00")] for d in range(7)}; config.SCHEDULER_MIN_NOTICE_HOURS = 0
for n_ in ("_too_many", "_not_set_up"): setattr(scheduler, n_, lambda *a, **k: False)
scheduler._write_booking_fields = scheduler._write_fields = scheduler._bcc_note = lambda *a, **k: made.append("told the clinic")
clinic_notify.send_in_background = lambda b, **k: made.append(("clinic email", [x["name"] for x in b]))
scheduler._family_in_background = lambda rows: made.append(("family", len(rows)))
g_contacts = {("Profound", "Test"): "CT", ("Profound", "Run Nine"): "CN", ("Marguerite", "Oleander"): "CR"}
scheduler._contact = lambda ghl, f, shares=None, info=None: g_contacts[(f["first"], f["last"])]
def made_in_ghl(ghl, cal, cid, s, e, title, f, info=None):
    eid = f"F{len(g.ev) + 1}{g.k}"; g.k += 1; g.ev[eid] = {"contactId": cid, "calendarId": cal["ghl_calendar_id"], "startTime": cs._iso(s), "endTime": cs._iso(e), "appointmentStatus": "confirmed", "title": title}
    return eid
scheduler._create_appointment = made_in_ghl
GHL.add_contact_note = lambda s, *a: made.append("note")
CAL4 = [{"ghl_calendar_id": "CAL4", "op": "4"}]
def form(*people, day=D(3)):
    scheduler._clients_cache.update(od=od, ghl=g); scheduler._busy_cache.clear(); made.clear(); keep_, config.CALENDAR_MAP = config.CALENDAR_MAP, CAL4 if len(people) == 1 else keep_all
    try:
        t0 = time.time()
        r = app.post("/scheduler/book_many", json={"appointments": [{"type": "ex", "date": day, "time": t_, "first_name": f, "last_name": l, "birth_date": "1990-01-01", "phone": "+14165550196", "email": "x@example.com",
                                                                      "gender": "Male", "existing": "yes"} for f, l, t_ in people]})
        return r.status_code, r.get_json(), time.time() - t0
    finally:
        config.CALENDAR_MAP = keep_
keep_all = [{"ghl_calendar_id": "CAL4", "op": "4"}, {"ghl_calendar_id": "CAL5", "op": "5", "prov": "13"}]
fresh(); code, j, took = form(("Profound", "Test", "09:00"))
check("free: booked, and in Oryx before the patient reads it", code == 200 and j["appointments"][0]["ok"] and len(ours()) == 1 and took < 4, (code, j, took, said[-4:]))
fresh(); poll(); page.put(80, 20, D(3), 9 * 60, chair=4); code, j, took = form(("Profound", "Test", "09:00"))
check("the front desk saved it a moment before the click: the patient is told", code == 409 and j["taken"] and "just booked" in j["error"] and not g.ev, (code, j, g.ev))
fresh(); poll(); real_contact = scheduler._contact
def slow_contact(*a, **k): page.put(81, 20, D(3), 9 * 60, chair=4); return real_contact(*a, **k)
scheduler._contact = slow_contact; code, j, took = form(("Marguerite", "Oleander", "09:00")); scheduler._contact = real_contact
check("... or while the form was working: told too, for every patient, with nothing made in GHL", code == 409 and j["taken"] and j["index"] == 0 and not g.ev, (code, j, g.ev))
fresh(); poll(); page.after = lambda: page.put(82, 20, D(3), 9 * 60 + 30, chair=4); code, j, took = form(("Profound", "Test", "09:00"))
check("both saved at the same moment: the patient is told on the form, the front desk's stays", code == 409 and j["taken"] and j["index"] == 0 and "just booked" in j["error"] and ours() == [82], (code, j, ours()))
check("... so nobody has to call them: no Problems entry, no email to the clinic, no note", not probs() and made == [], (probs(), made))
check("... and their booking is off the GHL calendar", [e["appointmentStatus"] for e in g.ev.values()] == ["cancelled"], g.ev)
fresh(); page.put(83, 18474, D(3), 9 * 60, chair=5); code, j, took = form(("Profound", "Test", "09:00"))
check("they have an appointment then already: said as such", code == 409 and "already have an appointment" in j["error"] and ours() == [83], (code, j))
fresh(); page.off = "Oryx needs a sign-in on the clinic's computer"; od._days.clear()
keep_known = scheduler._known_apts; scheduler._known_apts = lambda a, b: ([], []); code, j, took = form(("Profound", "Test", "09:00"))
check("Oryx can't be reached: booked at once, it goes in later, as before", code == 200 and j["appointments"][0]["ok"] and took < 4 and any(k.startswith("waiting:") for k in probs()), (code, j, took, probs())); page.off = None; scheduler._known_apts = keep_known; time.sleep(1); idle()
fresh(); poll(); slow = page.do_book; page.do_book = lambda j_: (time.sleep(3), slow(j_))[1]; keep_w, scheduler.ORYX_ANSWER_SECONDS = scheduler.ORYX_ANSWER_SECONDS, 1; code, j, took = form(("Profound", "Test", "09:00"))
check("Oryx takes too long: the patient doesn't wait for it", code == 200 and took < 2.8, (code, took)); scheduler.ORYX_ANSWER_SECONDS = keep_w; idle(); page.do_book = slow
fresh(); poll(); t0 = time.time(); code, j, took = form(("Marguerite", "Oleander", "10:00")); check("a real patient's booking isn't held up by any of it", code == 200 and took < 1.5 and not page.jobs, (code, took))
fresh(); poll(); page.after = lambda: page.put(84, 20, D(3), 9 * 60 + 30, chair=4)
code, j, took = form(("Profound", "Test", "09:00"), ("Profound", "Run Nine", "11:00")); rows_ = (j or {}).get("appointments") or []
check("two patients, one time lost: that one is marked, the other is booked", code == 200 and [r["ok"] for r in rows_] == [False, True] and "just booked" in rows_[0]["error"] and "ghl" not in rows_[0], (code, j))
check("... the clinic is emailed about the booked one only", ("clinic email", ["Profound Run Nine"]) in made and ("family", 1) in made and made.count("note") == 1, made)

print("--- moved, confirmed, cancelled in GHL")
def booked(eid="E1", cal="CAL4", d=3, start=9 * 60):
    fresh(); g.book(eid, "CT", cal, D(d), start, status="new"); event(eid); poll(); page.jobs.clear(); return ours()[0]
n = booked(); g.book("E1", "CT", "CAL4", D(30), 11 * 60, 90, status="new"); event("E1")
check("moved in GHL, and longer: Oryx follows", page.where(n)[:3] == (D(30), "11:00", 4) and page.a[n]["end"] == [12, 30], page.where(n))
poll(); poll(); check("... and the reader, which remembers far days for 15 minutes, doesn't move it back", g.when("E1") == D(30) + " 11:00" and page.where(n)[1] == "11:00" and not [c for c in g.calls if c[0] in ("time", "delete")], (g.when("E1"), g.calls))
n = booked(); stop = [True]
def late(d):                       # that day is being read while the move goes in: the reading that arrives after it is older
    if d == D(3) and stop: stop.pop(); g.book("E1", "CT", "CAL4", D(3), 13 * 60, status="new"); ws.enqueue("ghl_appt", "E1"); time.sleep(0.6)
page.before = late; aside(1000); poll(); page.before = None; idle(); od.get_appointments(D(3), D(3)); cs.od_block_event(str(n), od, g); early = g.when("E1"); poll(); aside(1000); poll()
check("a reading begun before the move and finished after it changes nothing", early == g.when("E1") == D(3) + " 13:00" and page.where(n)[1] == "13:00" and "E1" in g.ev, (g.when("E1"), page.where(n), said[-6:]))
n = booked(); g.book("E1", "CT", "CAL5", D(3), 9 * 60, status="new"); event("E1"); check("onto another chair's calendar: that chair", page.where(n)[:3] == (D(3), "09:00", 5) and link("E1")["calendar_id"] == "CAL5", page.where(n))
n = booked(); page.put(76, 20, D(3), 13 * 60, chair=4); g.book("E1", "CT", "CAL4", D(3), 13 * 60, status="new"); event("E1")
check("the clinic moves it onto a taken time: it goes there, both stay, and the Problems page says so", page.where(n)[1] == "13:00" and 76 in ours() and [v["kind"] for v in probs().values()] == ["double_booked"], (page.where(n), probs()))
n = booked(); page.a[n].update(start=[10, 0], end=[11, 0], v=1); aside(1000); poll(); check("moved in Oryx: GHL follows", g.when("E1") == D(3) + " 10:00", g.when("E1"))
page.jobs.clear(); event("E1"); check("... and GHL's echo of that changes nothing", not page.jobs, page.jobs)
n = booked(); page.a[n].update(start=[10, 0], end=[11, 0], v=1); g.book("E1", "CT", "CAL4", D(3), 14 * 60, status="new"); event("E1")
check("moved in both at once: Oryx's place counts, GHL shows it, nobody is bothered", page.where(n)[1] == "10:00" and g.when("E1") == D(3) + " 10:00" and not probs(), (page.where(n), g.when("E1"), probs(), said[-4:]))
n = booked(); g.ev["E1"]["appointmentStatus"] = "confirmed"; event("E1"); check("confirmed in GHL: confirmed in Oryx", page.where(n)[3] == "Confirmed", page.where(n))
n = booked(); g.ev["E1"]["appointmentStatus"] = "cancelled"; event("E1")
check("cancelled in GHL: cancelled in Oryx", page.where(n)[3] == "Cancelled" and not link("E1") and not probs(), (page.where(n), probs()))
check("... with a reason for the front desk", jobs("status")[-1].get("reason") == "Cancelled in GHL", page.jobs)
aside(1000); poll(); check("... and the reader finds nothing more to do", not [c for c in g.calls if c[0] == "delete"], g.calls)
n = booked(); g.ev.pop("E1"); event("E1"); check("deleted in GHL: cancelled in Oryx", page.where(n)[3] == "Cancelled", page.where(n))
n = booked(); page.a[n].update(status="Cancelled", v=1); aside(1000); poll(); check("cancelled in Oryx: gone from GHL", "E1" not in g.ev, g.ev)
n = booked(); page.a[n]["status"] = "Arrived"; g.ev["E1"]["appointmentStatus"] = "cancelled"; event("E1")
p = list(probs().values()); h = problem_help.explain(p[0], pms="Oryx") if p else {}
check("cancelled in GHL while the patient is already there: Oryx keeps it, and the clinic is told", page.where(n)[3] == "Arrived" and len(p) == 1 and "already" in h["why"] and "Open Dental" not in json.dumps(h), (page.where(n), p, h))
n = booked(); g.ev["E1"]["appointmentStatus"] = "noshow"; event("E1"); check("No Show in GHL: never a cancellation in Oryx", page.where(n)[3] == "Unconfirmed" and not jobs("status") and not probs(), (page.jobs, probs()))
n = booked(); g.ev["E1"]["appointmentStatus"] = "showed"; event("E1"); check("Showed in GHL: Oryx's own status stays", page.where(n)[3] == "Unconfirmed" and not jobs("status") and not probs(), (page.jobs, probs()))

print("--- the server was restarted: it remembers its notes, not Oryx")
def restart(): od.__init__(); od._written.clear()
n = booked(); restart(); g.ev["E1"]["appointmentStatus"] = "cancelled"; event("E1"); check("a cancellation right after it", page.where(n)[3] == "Cancelled", page.where(n))
n = booked(); restart(); from pms.oryx import bookings; bookings.catch_up(od, g)
check("the check of all bookings before anything is read: never 'gone from Oryx'", "E1" in g.ev and link("E1") and not [c for c in g.calls if c[0] == "delete"], (g.calls, said[-4:]))
n = booked(); restart(); g.book("E1", "CT", "CAL4", D(3), 13 * 60, status="new"); ws.enqueue("ghl_appt", "E1"); time.sleep(0.1); poll(); time.sleep(0.8); idle(); poll()
check("a move right after it goes through once Oryx has been read", page.where(n)[1] == "13:00" and g.when("E1") == D(3) + " 13:00", (page.where(n), g.when("E1"), said[-5:]))
n = booked(); restart(); g.book("E9", "CT", "CAL5", D(4), 9 * 60); event("E9")
check("the patient's next booking: the same patient, whose name in GHL stays", len(page.p) == 2 and len(ours()) == 2 and not [c for c in g.calls if c[0] == "rename"], (page.p, g.calls, said[-4:]))

print("--- what GHL never told us about: looked at every 15 minutes")
fresh(); g.book("E1", "CT", "CAL4", D(3), 9 * 60); g.book("R1", "CR", "CAL4", D(5), 9 * 60); poll(); said.clear(); g.calls.clear(); ws.enqueue("ghl_catchup", "timer"); idle()
check("a test booking that was missed goes in", len(ours()) == 1 and link("E1"), (ours(), said[-3:]))
check("a real one stays as it is, and nobody's name is in the log", not link("R1") and not any("Oleander" in s for s in said), said)
g.calls.clear(); ws.enqueue("ghl_catchup", "timer"); idle(); check("... and it isn't asked about again and again", ("get", "R1") not in g.calls, g.calls)
g.ev["E1"]["appointmentStatus"] = "cancelled"; ws.enqueue("ghl_catchup", "timer"); idle(); check("a cancellation that was missed", not ours(), page.a)

print("--- a calendar that isn't one chair's")
for cal in ("CALX", "CALP"):
    fresh(); g.book("E1", "CT", cal, D(3), 9 * 60); event("E1"); p = list(probs().values()); h = problem_help.explain(p[0], pms="Oryx") if p else {}
    check(f"{cal}: not guessed; the clinic adds it, and Profound sees why", not page.jobs and len(p) == 1 and "chair" in h["why"], (page.jobs, p))
fresh(); page.a.clear(); g.book("E1", "CT", "CAL4", D(3), 9 * 60); event("E1"); p = list(probs().values()); h = problem_help.explain(p[0], pms="Oryx") if p else {}
check("no provider known for that chair: not guessed either", not jobs("book") and len(p) == 1 and "provider" in h["why"], (page.jobs, p))
fresh(); page.put(77, 20, D(9), 9 * 60, chair=4, provs=[12]); page.a.pop(90); poll(); g.book("E1", "CT", "CAL4", D(3), 9 * 60); event("E1")
check("nobody works in that chair that day yet: whoever does on the other days", ours() and page.a[max(ours())]["providers"][0] in (11, 12), page.a)

print("--- a clinic with the pipeline on")
fresh(); config.ORYX_PIPELINE = cs.CARDS = True; poll(); g.calls.clear()
moves = []; real_move, handlers.move_forward = handlers.move_forward, lambda ghl, opp, stage, **k: (moves.append((opp["id"], stage)), True)[1]
g.opps["O7"] = {"id": "O7", "contactId": "CN", "pipelineStageId": "S_LEAD", "monetaryValue": 0, "status": "open", "customFields": []}
g.search_opportunities_by_contact = lambda cid, *a, **k: [o for o in g.opps.values() if o["contactId"] == cid]
g.get_opportunity = lambda o: g.opps[o]
handlers.save_contacts({"CN": {"status": "lead"}}); g.book("E2", "CN", "CAL4", D(3), 11 * 60); event("E2")
check("a lead who books: their card moves to Appointment Booked, no second card", ("O7", "S_BOOKED") in moves and not [c for c in g.calls if c[0] == "card"], (moves, g.calls))
handlers.move_forward = real_move; config.ORYX_PIPELINE = cs.CARDS = False
del g.search_opportunities_by_contact, g.get_opportunity

print("--- the check that is run by hand on the real Oryx (tools/oryx_booking_check.py)")
fresh(); page.a.clear(); page.put(92, 20, D(1), 9 * 60, chair=4, provs=[11]); page.put(93, 20, D(1), 9 * 60, chair=5, provs=[12]); page.put(94, 18474, "2027-11-25", 540, chair=4, status="Cancelled")
from tools import oryx_booking_check as bc  # noqa: E402
config.SCHEDULER_TYPES = [{"id": "test", "name": "Test", "minutes": 60, "codes": ["01103"]}]
keep = (config.CALENDAR_MAP, config.DOUBLE_BOOK_OPS, os.getcwd()); config.CALENDAR_MAP = [{"ghl_calendar_id": "CAL-1", "op": "4"}, {"ghl_calendar_id": "CAL-2", "op": "5"}]
def ask_(method, path, body=None):
    r = computer.answer({"id": 1, "method": method, "path": path, "json": body}); return json.loads(r["text"]) if r.get("status") == 200 else {"error": str(r)}
out = []; good = bc.steps(ask_, 18474, "2027-11-25", 4, 5, say=out.append)
check("all its steps are right, and nothing is left behind", good and sum(" OK " in x for x in out) == 9 and page.live() == [92, 93], out)
check("... with the treatment and the note", jobs("book")[0].get("codes") == ["01103"] and jobs("book")[0].get("note") == "Booked online: Test", jobs("book"))
check("... and no phone or email in what it prints", not re.search(r"0196|@", " ".join(out)), out)
fresh(); page.put(92, 20, D(1), 9 * 60, chair=4, provs=[11]); page.put(94, 18474, "2027-11-25", 540, chair=4, status="Cancelled"); real_move = page.do_move; page.do_move = lambda j: {"ok": False, "why": "refused"}
out = []; good = bc.steps(ask_, 18474, "2027-11-25", 4, 5, say=out.append); check("something is wrong: it stops, and cancels what it booked", not good and any("WRONG" in x for x in out) and not [n for n in page.live() if page.a[n]["patient"] == 18474], (out, page.a))
fresh(); page.mute = True; page.put(92, 20, D(1), 9 * 60, chair=4, provs=[11]); page.put(94, 18474, "2027-11-25", 540, chair=4, status="Cancelled"); out = []
check("the note isn't there: WRONG too, and nothing is left behind", not bc.steps(ask_, 18474, "2027-11-25", 4, 5, say=out.append) and any("WRONG" in x for x in out) and not [n for n in page.live() if page.a[n]["patient"] == 18474], out)
fresh(); page.put(95, 20, "2027-11-25", 540, status="Cancelled"); out = []; check("not the test patient: nothing is tried", not bc.steps(ask_, 20, "2027-11-25", 4, 5, say=out.append) and not page.jobs, out)
config.CALENDAR_MAP, config.DOUBLE_BOOK_OPS, _ = keep; config.SCHEDULER_TYPES = []

print("--- the server around it")
cl = ws.app.test_client(); q = []; real_enqueue, ws.enqueue = ws.enqueue, lambda *a, **k: q.append(a)
r = cl.post("/ghl?secret=s3cret", json={"calendar": {"appointmentId": "E1"}}); ws.WEBHOOK_SECRET = "s3cret"; r = cl.post("/ghl?secret=s3cret", json={"calendar": {"appointmentId": "E1"}})
check("GHL's message about a booking is followed", ("ghl_appt", "E1") in q, (r.status_code, q)); q.clear()
cl.post("/ghl?secret=s3cret", json={"opportunity_id": "O1", "contact_id": "CT"}); check("cards and contacts: as today, nothing is written", q == [], q)
config.ORYX_WRITES = ""; cl.post("/ghl?secret=s3cret", json={"calendar": {"appointmentId": "E1"}}); check("switched off: as today", q == [], q); config.ORYX_WRITES = "test"
ws.enqueue = real_enqueue
src = open(os.path.join(HERE, "scheduler.py"), encoding="utf-8").read()
check("both ways of booking on the form hand it on", src.count("if event_id and _enqueue and _into_pms():") == 2 and scheduler._into_pms() is True)
config.ORYX_WRITES = ""; check("... not with the switch off", scheduler._into_pms() is False); config.ORYX_WRITES = "test"
check("the form itself works as before: Oryx's free times", scheduler._oryx() is True)
fresh(); relay._reset_for_tests(); up.clear(); time.sleep(0.4); relay.seen(who="PC1", host="A", oryx="in"); relay.seen(who="PC2", host="B", oryx="in"); got = []
t = threading.Thread(target=lambda: got.append(relay.clinic_job({"job": "book"}, timeout=1)) if 0 else got.append(_try()), daemon=True)
def _try():
    try: return relay.clinic_job({"job": "book"}, timeout=1)
    except Exception as e: return e
real_extra, relay.EXTRA_WAIT_SECONDS = relay.EXTRA_WAIT_SECONDS, 0.5
t.start(); taken = relay.take_jobs(1, who="PC1"); fleet = relay._computers(); fleet.all["PC1"]["last"] -= 1000; fleet.since -= 1000; relay._whose_turn()
check("the computer that took a booking is gone: the next one is never handed the same booking blindly", [j["path"] for j in taken] == ["/oryx/do"] and relay.in_charge("PC2") and relay.take_jobs(0.2, who="PC2") == [], (taken, got))
t.join(4); check("... it's not known, so it's tried again later", isinstance(got[0] if got else None, requests.ConnectionError), got)
relay.EXTRA_WAIT_SECONDS = real_extra
print("ALL ORYX BOOKING TESTS PASSED" if not failed else f"{failed} FAILED")
sys.stdout.flush(); os._exit(1 if failed else 0)

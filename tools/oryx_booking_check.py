"""Tries the whole booking path on the real Oryx, on the TEST PATIENT ONLY: the server's own booking code (calendar_sync.py,
pms/oryx/bookings.py), the clinic program's part and the hidden Oryx window, all on THIS computer. GHL is a pretend one in this
program's memory: nothing is sent to GHL, the live server isn't touched, and the clinic doesn't have to be started.

    python tools/oryx_booking_check.py abc.myoryx.ca --patient 18474
    options: --date 2027-11-25   the day it uses, far away and empty (the day after it too)
             --chair 4 --other-chair 5
             --code 01103        the treatment it books (one of the clinic's own buttons in Oryx)

Stops at the first thing that isn't as it should be, and cancels what it booked. Build the window first: agent\\oryx\\build.cmd,
and stop the installed program meanwhile (PowerShell as administrator): Stop-Service ProfoundAgent
"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))   # the program's files: one folder up from tools/
import os
import sys
import tempfile
import threading
import time
from datetime import date, datetime, timedelta

from tools import oryx_write_check as base


class PretendGHL:
    """What the booking code asks of GHL, kept in memory."""

    def __init__(self, contacts):
        self.contacts, self.events = contacts, {}

    def book(self, eid, contact, cal, day, hhmm, minutes=60, status="new"):
        import calendar_sync as cs
        s = datetime.fromisoformat(f"{day} {hhmm}")
        self.events[eid] = {"contactId": contact, "calendarId": cal, "startTime": cs._iso(s), "endTime": cs._iso(s + timedelta(minutes=minutes)),
                            "appointmentStatus": status, "title": "Test"}

    def when(self, eid):
        import calendar_sync as cs
        return cs._fmt(cs._local(self.events[eid]["startTime"]))[:16]

    def get_calendar_appointment(self, eid):
        import requests
        if eid not in self.events:
            r = requests.Response()
            r.status_code = 404
            raise requests.HTTPError("not found", response=r)
        return dict(self.events[eid])

    def set_calendar_appointment_status(self, eid, status):
        self.events[eid]["appointmentStatus"] = status

    def update_calendar_appointment_time(self, eid, cal, start, end, user_id=None):
        self.events[eid].update(calendarId=cal, startTime=start, endTime=end)

    def get_contact(self, cid):
        return dict(self.contacts[cid])

    def get_custom_field_ids(self, *a):
        return {}

    def search_opportunities_by_contact(self, *a, **k):
        return []

    def get_calendar_events(self, *a, **k):
        return []

    get_blocked_slots = get_calendar_events

    def add_contact_tags(self, *a):
        pass

    remove_contact_tags = update_contact_name = delete_calendar_event = add_contact_tags


def steps(ask, patient, day, chair, other, say=print, code="01103"):
    """ask(method, path, body): the clinic program's answer, as in oryx_write_check. True when every step was right."""
    import calendar_sync as cs
    import clinic_time
    import pms
    from pms.oryx import bookings
    Wrong, n, sent = base.Wrong, [0], []
    next_day = (date.fromisoformat(day) + timedelta(days=1)).isoformat()

    def rows():
        r = ask("GET", f"/oryx/patient/{patient}")
        if "rows" not in r:
            raise Wrong(r.get("error") or "no answer")
        return r["rows"]

    def where(apt):
        """Read from Oryx itself, not from what the server remembers."""
        r = next((r for r in rows() if r["id"] == int(apt)), None)
        return None if not r else ("%04d-%02d-%02d" % tuple(r["date"]), "%02d:%02d" % tuple(r["start"]), r["chair"], r["status"])
    def treated(apt):
        return [p["code"] for r in rows() if r["id"] == int(apt) for p in r["procs"]] == [code]
    every = rows()
    who = next((r["who"] for r in every if r.get("who")), None)
    if not who:
        say("The test patient has no earlier appointment to take the phone and email from. Nothing was tried.")
        return False
    if any(r["status"] not in ("Cancelled", "CancelledShortNotice", "Rescheduled") and "%04d-%02d-%02d" % tuple(r["date"]) in (day, next_day) for r in every):
        say(f"The test patient still has an appointment on {day} or {next_day}. Cancel it in Oryx first, or use another --date.")
        return False
    if not bookings.mine(who["first"], who["last"]):
        say("That isn't the test patient. Nothing was tried.")
        return False
    od = pms.make_client()
    real_do = od._do
    noted = []

    def do(job):
        sent.append(job)
        a = real_do(job)
        noted.append(a.get("noted") is True and a.get("what") == "booked")
        return a
    od._do = do
    ghl = PretendGHL({"TEST": {"id": "TEST", "firstName": who["first"], "lastName": who["last"], "phone": who["mobile"] or who["home"], "email": who["email"]},
                      "OTHER": {"id": "OTHER", "firstName": "Nobody", "lastName": "Atall", "phone": "+14165550100", "email": "nobody@example.com"}})
    apt = [None]

    def step(name, act, right):
        n[0] += 1
        t0 = time.time()
        try:
            act()
            ok, more = right(), ""
        except Exception as e:
            ok, more = False, f"{type(e).__name__}: {str(e)[:200]}"
        say(f"{n[0]:2}. {'OK   ' if ok else 'WRONG'} {name} ({time.time() - t0:.1f} s)")
        if not ok:
            raise Wrong(more or f"Oryx has it at {where(apt[0]) if apt[0] else 'no place'}")
    event = lambda e: bookings.event(e, ghl, od)
    link = lambda e: cs._state()["ghl"].get(e) or {}
    good = False
    try:
        today = clinic_time.today()

        def book():
            od.get_appointments(today.isoformat(), (today + timedelta(days=13)).isoformat())      # who works in which chair
            ghl.book("A", "TEST", "CAL-1", day, "09:00")
            event("A")
            apt[0] = link("A").get("apt_num")
        step(f"booked in GHL: it's in Oryx, unconfirmed, with {code} and a note", book,
             lambda: apt[0] and where(apt[0]) == (day, "09:00", chair, "Unconfirmed") and treated(apt[0]) and any(noted))
        count = len([j for j in sent if j["job"] == "book"])
        step("GHL tells it again: no second one", lambda: event("A"), lambda: len([j for j in sent if j["job"] == "book"]) == count)
        before = len(sent)

        def somebody():
            ghl.book("B", "OTHER", "CAL-1", next_day, "09:00")
            event("B")
        step("another person's booking: nothing is sent to Oryx", somebody, lambda: len(sent) == before and not link("B"))

        def twice():
            ghl.book("C", "TEST", "CAL-1", day, "09:30")
            event("C")
        step("the test patient again at 9:30: not added, the GHL booking is cancelled", twice,
             lambda: ghl.events["C"]["appointmentStatus"] == "cancelled" and len([j for j in sent if j["job"] == "book"]) == count)

        def move():
            ghl.book("A", "TEST", "CAL-2", next_day, "11:00", 90)
            event("A")
        step("moved in GHL to the next day, another chair, 90 minutes: Oryx follows", move, lambda: where(apt[0]) == (next_day, "11:00", other, "Unconfirmed"))

        def desk():
            r = ask("POST", "/oryx/do", {"job": "move", "id": int(apt[0]), "date": day, "start": "14:00", "mins": 60, "chair": chair})
            if not r.get("ok"):
                raise Wrong(str(r.get("error") or r.get("why")))
            od.expect_fresh(day, next_day)
            od.get_appointments(day, next_day)               # the reader's look
            cs.od_block_event(apt[0], od, ghl)
        step("moved in Oryx: GHL follows", desk, lambda: ghl.when("A") == f"{day} 14:00" and ghl.events["A"]["calendarId"] == "CAL-1")
        jobs = len(sent)
        step("GHL tells about that: nothing changes in Oryx", lambda: event("A"), lambda: len(sent) == jobs and where(apt[0])[1] == "14:00")

        def confirm():
            ghl.events["A"]["appointmentStatus"] = "confirmed"
            event("A")
        step("confirmed in GHL: confirmed in Oryx", confirm, lambda: where(apt[0]) == (day, "14:00", chair, "Confirmed"))

        def cancel():
            ghl.events["A"]["appointmentStatus"] = "cancelled"
            event("A")
        step("cancelled in GHL: cancelled in Oryx", cancel, lambda: where(apt[0])[3] == "Cancelled" and not link("A"))
        good = True
    except Wrong as e:
        say(f"    {e}")
    finally:
        od._do = real_do
        try:
            left = [r["id"] for r in rows() if r["status"] not in ("Cancelled", "CancelledShortNotice", "Rescheduled")
                    and "%04d-%02d-%02d" % tuple(r["date"]) in (day, next_day)]
        except Exception:
            left = [apt[0]] if apt[0] and not good else []
        for x in left:
            got = ask("POST", "/oryx/do", {"job": "status", "id": int(x), "to": "Cancelled", "reason": "Test"})
            say("    The test appointment was cancelled." if got.get("ok") else f"    THE TEST APPOINTMENT #{x} IS STILL THERE: cancel it in Oryx.")
            good = False
    say("\nEverything was as it should be." if good else "\nNot everything was right, see above. Nothing else was tried.")
    return good


def prepare(chair, other, code="01103"):
    """The settings of a made-up clinic, only in this program's memory; its notes go to a temporary folder."""
    import config
    config.PMS, config.AGENT_TOKEN, config.ORYX_WRITES = "oryx", "only-on-this-computer", "test"
    config.ORYX_PIPELINE, config.GHL_TIMEZONE, config.CALENDAR_MAP = False, "America/Toronto", [
        {"ghl_calendar_id": "CAL-1", "op": str(chair)}, {"ghl_calendar_id": "CAL-2", "op": str(other)}]
    config.SCHEDULER_TYPES = [{"id": "test", "name": "Test", "minutes": 60, "codes": [code]}]
    config.DOUBLE_BOOK_OPS, config.DOUBLE_BOOK_CHAIRS, config.PREVENT_DOUBLE_BOOKING = [], [str(chair), str(other)], True
    os.chdir(tempfile.mkdtemp(prefix="oryx-check-"))
    import calendar_sync as cs
    cs.BLOCK_TITLE, cs.PMS_NAME, cs.CARDS = "Busy (Oryx)", "Oryx", False


def run(office, patient, day, chair, other, code="01103"):
    prepare(chair, other, code)
    import calendar_sync as cs
    import handlers
    from pms.opendental import relay
    from pms.oryx import bookings
    handlers.log = cs.log = bookings.log = lambda *_: None            # only the steps are printed

    def work(ask, window, stop):
        def carry():
            while not stop.is_set():
                for job in relay.take_jobs(1, who="here"):
                    threading.Thread(target=lambda j=job: relay.give_results([window.answer(j)]), daemon=True).start()
        relay.seen(who="here", host="here", oryx="in")
        threading.Thread(target=carry, daemon=True).start()
        time.sleep(0.5)
        return steps(ask, patient, day, chair, other, code=code)
    return base.with_window(office, work)


def main():
    a = base.arguments("Tries the whole booking path on the real Oryx, on the test patient only. GHL is a pretend one.")
    return 1 if a is None else 0 if run(a.office.lower(), a.patient, a.date, a.chair, a.other_chair, a.code) else 1


if __name__ == "__main__":
    sys.exit(main())

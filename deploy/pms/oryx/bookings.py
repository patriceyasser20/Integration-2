"""Bookings made in GHL go into Oryx (Dec 31), through the clinic's own computer (pms/oryx/window.py; what is typed there:
"writing" in agent/oryx/oryx_page.js). The booking itself is the code Open Dental uses (calendar_sync.ghl_appointment_event);
this file only decides WHICH bookings may take that way.

    ORYX_WRITES = "test"     only bookings of the test patients ("Profound Test", "Profound Run ...") go into Oryx, and only
                             theirs are moved, confirmed or cancelled there. Everybody else's: exactly as without it.
    anything else / not set  off: bookings stay in GHL and the front desk adds them in Oryx.

The page in Oryx has the same rule of its own (MINE in oryx_page.js): opening it for all patients takes a change in both.

    GHL -> Oryx     booked, moved (also to another chair, also onto a taken time when the clinic does it), made longer, confirmed,
                    cancelled, deleted. No Show and Showed are not: Oryx has those from the front desk.
    Oryx -> GHL     as always, by the reader (pms/oryx/sync.py). Moved in both at the same moment: Oryx's place counts.
The treatment (Dec 31, Patrice): a service's codes (SCHEDULER_TYPES "codes") go in when they're on one of the clinic's own treatment
buttons in Oryx and need no tooth; the appointment's note always says what was booked ("Booked online: Dental Implants"). Without a
code, or when Oryx doesn't take it, there's only the note and the front desk adds the treatment: a booking never fails because of it.
Cancelled: Oryx itself keeps the treatment in the patient's plan as "Not Completed", as with every appointment cancelled there.
Not yet: gray times moved in GHL.
"""
import re
import time

import requests

import calendar_sync as cs
import config
import handlers
import problems
from handlers import log

_answers = {}                # GHL booking -> what became of it: "in", "taken", "same", "later" (see answer())
_not_ours = {}               # GHL booking -> when it was seen to be a real patient's: not looked up again for a day
DAY = 86400


def on():
    import pms
    return (pms.name() == "oryx" and getattr(config, "ORYX_WRITES", "") == "test"
            and bool(str(getattr(config, "AGENT_TOKEN", "") or "").strip()))


def mine(first, last):
    """May this patient's bookings go into Oryx? For now the test patients only."""
    plain = lambda t: " ".join(str(t or "").split()).lower()
    return plain(first) == "profound" and bool(re.fullmatch(r"test|run.*", plain(last)))


def takes(name):
    """The same for a whole name, as the booking form's emails have it."""
    first, _, last = " ".join(str(name or "").split()).partition(" ")
    return on() and mine(first, last)


def _chair_of(cal):
    return str(cal.get("op") or "").strip().isdigit()


def may(event_id, ghl, od):
    """Is this GHL booking one that is written into Oryx? In doubt: no, and it's left exactly as it is."""
    v = cs._state()["ghl"].get(event_id)
    if v:
        if v.get("ours"):
            return True                        # our server put it there, so it was a test patient's
        try:
            p = od.get_patient(od.get_appointment(v.get("apt_num")).get("PatNum")) or {}
        except Exception:
            return False
        return mine(p.get("FName"), p.get("LName"))
    if time.time() - _not_ours.get(event_id, 0) < DAY:
        return False
    try:
        ev = ghl.get_calendar_appointment(event_id) or {}
    except requests.HTTPError as e:
        if handlers._is_404(e):
            return False                       # deleted, and never linked: nothing to do in Oryx
        raise
    if not ev.get("contactId") or cs._event_status(ev) in ("cancelled", "canceled", "invalid"):
        return False
    c = ghl.get_contact(ev["contactId"]) or {}
    if not mine(c.get("firstName"), c.get("lastName")):
        if len(_not_ours) > 5000:
            _not_ours.clear()
        _not_ours[event_id] = time.time()
        return False
    cal = cs.calendar_by_id(ev.get("calendarId"))
    if cal and not _chair_of(cal):
        e = RuntimeError("the booking's GHL calendar isn't linked to one chair in Oryx")
        e.final = True                          # on the Problems page at once (webhook_server.gave_up)
        e.booking = {"when": cs._fmt(cs._local(ev["startTime"]))[:16], "patient": cs._who(c.get("firstName") or "", c.get("lastName") or "", c),
                     "contact": ev["contactId"]}
        raise e
    return True


def event(event_id, ghl, od):
    """A GHL booking was made, moved, confirmed, cancelled or deleted."""
    how = "later"
    try:
        _event(event_id, ghl, od)
        if cs._state()["ghl"].get(event_id):
            how = "in"
        else:
            lost = problems._load().get(f"waited_taken:{event_id}")
            if isinstance(lost, dict):
                how = "same" if (lost.get("about") or {}).get("how") == "same" else "taken"
    finally:
        if len(_answers) > 500:
            _answers.clear()
        _answers[event_id] = how


def answer(event_id, seconds):
    """The booking form waits for this (Dec 31): "in", "taken" (the front desk was quicker), "same" (the patient has an appointment
    then already), "later" (it couldn't be done now: it waits), or "" when nothing is known after so many seconds."""
    end = time.time() + seconds
    while event_id not in _answers and time.time() < end:
        time.sleep(0.05)
    return _answers.get(event_id, "")


def told(event_id):
    """The patient saw it on the form themselves: the clinic doesn't have to call them."""
    problems.resolve(f"waited_taken:{event_id}")


def _event(event_id, ghl, od):
    if not may(event_id, ghl, od):
        return
    try:
        cs.ghl_appointment_event(event_id, ghl, od)
    except requests.HTTPError as e:
        if (getattr(e, "answer", None) or {}).get("why") != "changed":
            raise
        v = cs._state()["ghl"].get(event_id) or {}
        log(f"Oryx: appointment {v.get('apt_num')} was moved in Oryx and in GHL: Oryx's place counts.")
        _show_in_ghl(v.get("apt_num"), ghl, od)
        return
    v = cs._state()["ghl"].get(event_id)
    if v and not v.get("yields"):
        try:                                   # shares its time and chair with another one: the Problems page says so
            cs.od_overlap_guard(v["apt_num"], od, ghl)
        except Exception as e:
            log(f"WARNING: couldn't check whether appointment {v['apt_num']} shares its time: {e}")


def _show_in_ghl(apt_num, ghl, od):
    """GHL shows the appointment where Oryx has it, whatever GHL's booking says now."""
    with handlers.LOCK:
        st = cs._state()
        for v in st["ghl"].values():
            if str(v.get("apt_num")) == str(apt_num):
                v["start"] = v["end"] = ""       # not where our notes have it: written again
        cs._follow_od_change(str(apt_num), st, od, ghl)


def catch_up(od, ghl, days=60):
    """What GHL never told us about (its workflow didn't run, the server was off): bookings that aren't in Oryx yet, and those
    moved or cancelled since. At the start, when the computer is back, and every 15 minutes."""
    now = time.time()
    for cal in config.CALENDAR_MAP or []:
        if not _chair_of(cal):
            continue
        try:
            events = cs._events_for(ghl, cal, (now - DAY / 2) * 1000, (now + days * DAY) * 1000)
        except Exception as e:
            log(f"Oryx: couldn't look at the bookings of calendar {cal['ghl_calendar_id']}: {e}")
            continue
        for ev in events:
            eid = ev.get("id")
            if not eid or not ev.get("contactId") or eid in cs._state()["ghl"] or cs._event_status(ev) in ("cancelled", "canceled", "invalid", "noshow"):
                continue
            _try(eid, ghl, od)
    today = cs.clinic_time.day()
    for eid, v in list(cs._state()["ghl"].items()):
        if str(v.get("start") or "")[:10] >= today:
            _try(eid, ghl, od)


def _try(event_id, ghl, od):
    try:
        event(event_id, ghl, od)
    except Exception as e:
        log(f"Oryx: GHL booking {event_id} couldn't be brought into step ({str(e)[:200]}); tried again later.")

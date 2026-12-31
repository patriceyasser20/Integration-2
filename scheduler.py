"""
Online booking scheduler for the clinic's website (embedded in GoHighLevel).

The patient picks an appointment type, a day and a time, fills in their details, reviews and confirms.
This file is the server side:

    GET  /scheduler/config        appointment types + clinic details (the widget reads these)
    GET  /scheduler/availability  free times per day for one appointment type
    POST /scheduler/book          books it
    GET  /scheduler/widget.js     the widget itself (scheduler_widget.js, next to this file)
    GET  /scheduler               a ready-made page with the widget on it

A booking is created as a normal appointment on the GHL calendar. From there the existing sync does
the rest: it appears in Open Dental, the opportunity card moves to Appointment Booked, the chair is
protected from double booking. Free times are worked out from the same two places the sync watches:
the Open Dental schedule and the GHL calendar, so a time that is taken in either one is not offered.

All settings are optional and live in config.py (defaults are used when missing):

    SCHEDULER_TYPES            [{"id","name","minutes","icon"}, ...]   (see DEFAULT_TYPES)
    SCHEDULER_HOURS            {0: [("08:30","17:00")], ... 4: [...]}  0 = Monday; missing day = closed
    SCHEDULER_STEP_MINUTES     30      start times are offered every 30 minutes
    SCHEDULER_MIN_NOTICE_HOURS 4       no time closer than this is offered. One that was offered can still be booked for
                                       BOOK_GRACE_MINUTES more, while the patient fills in the form (Dec 28)
    SCHEDULER_WINDOW_DAYS      60      how far ahead people can book
    SCHEDULER_CLOSED_DATES     ["2026-12-25"]
    SCHEDULER_GAP_MINUTES      0       free minutes kept before and after every appointment in the chair (e.g. 20)
    SCHEDULER_START_AFTER_GAP  True    with a gap, two more start times around each appointment, not only the
                                       every-30-minutes ones: the first minute the chair is free again (end + gap,
                                       e.g. 10:30 + 20 = 10:50) and the latest start that still ends a gap before it
                                       (e.g. a 30-min visit before a 10:00 appointment: 9:10).
                                       Without a gap (Dec 23): the time right after a visit ends in that chair (a
                                       visit until 6:40 -> 6:40), rounded up to a step of 10 or 15 minutes. False:
                                       only the every-30-minutes times
    SCHEDULER_OD_SCHEDULE_DAYS []      weekdays (0 = Monday ... 5 = Saturday, or "all") whose opening hours come from
                                       the Open Dental schedule instead of SCHEDULER_HOURS: the day is offered only
                                       when a provider is scheduled in Open Dental, during those hours (e.g. [5] for
                                       a clinic that opens one Saturday a month). Optional: SCHEDULER_OD_SCHEDULE_PROVS
                                       [22, 24] counts only these providers' schedules.
    SCHEDULER_TYPES "codes"    ["01205", "02111"]   the procedure codes Open Dental gets for a booking of that
                                       type (else the procedures picked on the card, else OPENDENTAL_DEFAULT_PROC_CODE)
    SCHEDULER_TYPES "op"       3       the chair this type should go in (an "op" in CALENDAR_MAP), e.g. new patients
                                       in the New Patient column and emergencies in another. It is only a preference:
                                       when that chair is taken the other bookable chairs are still used, so a type
                                       never makes the form look full. Without it, the first free chair is used.
    SCHEDULER_CLINIC           {"name","phone","email","logo"}
    SCHEDULER_COLORS           {"main": "#1f3a68"}
    SCHEDULER_THANK_YOU_URL    ""      send the patient here after booking (e.g. your /thank-you page); a form's
                                       own thank-you page (set on the form in the dashboard) comes first
    SCHEDULER_PROVIDER_NAME    ""      shown on the review card as "with <name>" (leave empty to hide)
    SCHEDULER_NOTIFY           True    let GHL send its confirmation message to the patient
    SCHEDULER_ALERT_EMAILS / SCHEDULER_ALERT_WEBHOOK_URL / SMTP_*   tell the clinic about each booking (see clinic_notify.py)
    SCHEDULER_ALLOWED_ORIGINS  ["*"]   websites allowed to use the scheduler
    SCHEDULER_CACHE_SECONDS    20
    SCHEDULER_WATCH_SECONDS    5       how often the server checks Open Dental while a form is open
"""

import json
import os
import re
import threading
import time
from datetime import date, datetime, timedelta

import requests
from flask import Blueprint, Response, jsonify, request

import clinic_time
import config
import calendar_sync as cs
import handlers

bp = Blueprint("scheduler", __name__)
log = handlers.log
HERE = os.path.dirname(os.path.abspath(__file__))

DEFAULT_TYPES = [
    {"id": "cosmetic", "name": "Cosmetic Consultation", "minutes": 20, "icon": "tooth"},
    {"id": "emergency", "name": "Dental Emergency", "minutes": 30, "icon": "alert"},
    {"id": "aligners", "name": "Invisalign Consultation", "minutes": 40, "icon": "clipboard"},
    {"id": "np-adult", "name": "New Patient Exam and Cleaning (Adult)", "minutes": 90, "icon": "user-plus"},
    {"id": "np-child", "name": "New Patient Exam and Cleaning (Child)", "minutes": 60, "icon": "user-plus"},
    {"id": "np-exam", "name": "New Patient Exam Only", "minutes": 60, "icon": "user-plus"},
]
DEFAULT_HOURS = {d: [("08:30", "17:00")] for d in range(5)}   # Monday-Friday

_lock = threading.Lock()
_clients_cache = {}
_busy_cache = {}
STALE_OK = 600   # seconds (Dec 4): while Open Dental can't be read, times read this recently are still offered
UNREADABLE = "We can't check the clinic's schedule right now. Please try again in a minute, or call the clinic."


class ScheduleUnreadable(Exception):
    """The schedule couldn't be read (Open Dental slow or down): the patient is told UNREADABLE (503), not a crash."""


_version = [0]   # bumped whenever Open Dental or the GHL calendar changes: open forms watch it and refresh instantly


def invalidate():
    """Something changed in Open Dental or in the GHL calendar: forget what we know about the schedule and tell
    every open form (they poll /scheduler/version) to refresh its times."""
    _busy_cache.clear()
    _version[0] += 1
_hits = {}
_enqueue = None
_last_seen = [0.0]       # when an open form last asked about changes
_watch_started = [False]
_watch_fp = [None]


def _fingerprint(busy):
    return {cid: sorted((s.isoformat(), e.isoformat()) for s, e in spans) for cid, spans in busy.items()}


def _watch_loop():
    """Open Dental doesn't always announce a change quickly, so while someone has the form open we look at the
    schedule ourselves every few seconds and bump the version number the moment it differs."""
    every = max(2.0, float(_cfg("SCHEDULER_WATCH_SECONDS", 5)))
    while True:
        time.sleep(every)
        try:
            if time.time() - _last_seen[0] > 60 or not config.CALENDAR_MAP:
                _watch_fp[0] = None   # nobody is looking: stay quiet and start fresh next time
                continue
            today = _now().date()
            last = today + timedelta(days=int(_cfg("SCHEDULER_WINDOW_DAYS", 60)))
            fp = _fingerprint(_busy(today, last, fresh=True))
            if _watch_fp[0] is not None and fp != _watch_fp[0]:
                _version[0] += 1
                log("Scheduler: the schedule changed - open forms will refresh.")
            _watch_fp[0] = fp
        except Exception as e:
            log(f"Scheduler: schedule check failed: {e}")


def _cfg(name, default):
    return getattr(config, name, default)


def _types():
    """The services offered: all of the clinic's, or only the current booking form's (in the form's order)."""
    types = _cfg("SCHEDULER_TYPES", DEFAULT_TYPES)
    f = _cur_form()
    if f is None or f.get("types") == "*":   # "*": every visit type, new ones included (an Open Dental Form 1)
        return types
    by_id = {t["id"]: t for t in types}
    return [by_id[i] for i in f.get("types") or [] if i in by_id]


# ── Several booking forms (booking-only clinics): SCHEDULER_FORMS ────────────────────────────────────────────
# Each form: {"id", "name", "title", "color", "types": [ids], "calendar": {"ghl_calendar_id", "name",
# "ghl_user_id"}, "hours": null (the clinic's SCHEDULER_HOURS) or {"0": [["08:00", "11:00"]], ...}}. The widget
# names its form (widget.js?form=<id>) and sends it on every call; the form limits services, hours and calendar.
NOT_SET_UP = "Online booking isn't set up yet."


def _forms():
    """The clinic's booking forms ([] when it has none: then it has its one form, as before). A booking-only clinic's
    form books into its GHL calendar; an Open Dental / Oryx clinic's into any chair bookable online (Dec 2)."""
    fs = _cfg("SCHEDULER_FORMS", [])
    return [f for f in fs if isinstance(f, dict) and f.get("id")] if isinstance(fs, list) else []


def _form(form_id=None):
    """The form with that id, else the clinic's first form (an old or mistyped link still works); None: no forms."""
    fs = _forms()
    if not fs:
        return None
    return next((f for f in fs if f["id"] == form_id), fs[0])


def _use_form(form_id):
    """Makes `form_id` the form for the rest of this request."""
    from flask import g
    g.booking_form = _form(form_id)


def _cur_form():
    from flask import g, has_request_context
    return g.get("booking_form") if has_request_context() else None


def _not_set_up():
    """True for a booking-only clinic with no form yet (nothing can be booked)."""
    return not _caps().has_pms and not _forms()


def _type(type_id):
    for t in _types():
        if t["id"] == type_id:
            return t
    return None


def _now():
    """Clinic-local 'now' as a naive datetime (the same clock the sync uses)."""
    return clinic_time.now()


def _caps():
    import pms
    return pms.capabilities()


def _oryx():
    """True when the practice system is read-only (Oryx): free times come from it, bookings stay in GHL.
    (The name is kept from when Oryx was the only one; it asks the PMS's capabilities.)"""
    return not _caps().writes_appointments


def _into_pms():
    """Is a booking handed to the sync, to go into the practice system? Always for Open Dental; for Oryx only while it takes some
    (pms/oryx/bookings.py then decides whose)."""
    import pms
    return not _oryx() or bool(pms.writing())


ORYX_ANSWER_SECONDS = 10         # how long a patient waits at most (usually 2 to 3 seconds)
JUST_BOOKED = "Sorry, that time was just booked. Please pick another one."


def _lost(event_id, f, until):
    """(Dec 31, Patrice: "show to the online patient this time has just been booked") A booking that goes into Oryx: Oryx's answer,
    before the patient reads "booked". What to tell them when the time is lost, else None: it's in, it isn't one that goes into Oryx,
    or Oryx can't be reached or takes too long (then it goes in later, as always)."""
    import pms
    w = pms.writing()
    if not w or not event_id or not w.mine(f["first"], f["last"]):
        return None
    how = w.answer(event_id, max(0.0, until - time.time()))
    if how not in ("taken", "same"):
        return None
    w.told(event_id)
    invalidate()
    log(f"Scheduler: GHL booking {event_id} lost its time in Oryx; the patient was told on the form.")
    return JUST_BOOKED if how == "taken" else ("You already have an appointment at that time. Please pick another time, or call us if you "
                                               "want to change it.")


def _polled():
    """True when the practice system doesn't announce changes and is read every few seconds instead (Oryx)."""
    return not _caps().pushes_events


def _clients():
    from ghl_client import GHLClient
    with _lock:
        if "od" not in _clients_cache:
            import pms
            _clients_cache["od"] = pms.make_client()
            _clients_cache["ghl"] = GHLClient()
    return _clients_cache["od"], _clients_cache["ghl"]


def init(app, enqueue=None):
    """Called once by webhook_server: adds the scheduler's pages to the app."""
    global _enqueue
    _enqueue = enqueue
    app.register_blueprint(bp)
    if not _watch_started[0]:
        _watch_started[0] = True
        threading.Thread(target=_watch_loop, name="scheduler-watch", daemon=True).start()
        threading.Thread(target=_safe_warm_up, name="scheduler-warm-up", daemon=True).start()
        threading.Thread(target=_remember_loop, name="scheduler-remember", daemon=True).start()
    try:   # an out-of-date ghl_client.py is the usual reason a booking fails: say so at startup
        import inspect
        from ghl_client import GHLClient
        missing = [m for m in ("create_calendar_appointment", "add_contact_note", "_cal")
                   if not hasattr(GHLClient, m)]
        if "extra" not in inspect.signature(GHLClient.upsert_contact).parameters:
            missing.append("upsert_contact(extra=...)")
        if missing:
            print("WARNING: ghl_client.py is out of date (missing: " + ", ".join(missing) + "). "
                  "Replace it with the latest version or online booking will fail.")
    except Exception:
        pass


# ── Opening hours and candidate start times ─────────────────────────

def _hm(text):
    h, m = text.split(":")
    return int(h) * 60 + int(m)


_od_sched = {"at": 0.0, "days": {}, "failed_at": 0.0}

# ── Dec 20: the clinic's computer is off (shut down = the clinic is closed) ──────────────────────────────────────────
# Nothing new is booked in Open Dental while it's off, so the last schedule read is still right: the form keeps
# offering times from it (GHL's own calendars are still read fresh, so an online booking made tonight blocks its time
# at once), and bookings wait in GHL until the computer is back. Kept on disk, so a server restart overnight doesn't
# lose it; only what's needed to know which times are taken (no patient details).
# Oryx clinics the same (Patrice, Dec 30: at night no computer runs). Unlike Open Dental, Oryx can be booked from anywhere
# meanwhile, so a time shown can be taken already: the front desk sees it when it enters the booking.
LAST_FILE = "last_schedule.json"
_KEEP = ("AptNum", "AptDateTime", "Pattern", "Op", "AptStatus", "Providers")
_last = {"loaded": False, "days": {}, "hours": {}}
_last_lock = threading.Lock()


def _computer_off():
    """True when the practice system is reached only through the clinic's computer and that computer isn't connected."""
    try:
        if not _caps().has_pms:
            return False
        from pms.opendental import relay
        return relay.route() == "agent" and bool(relay.token()) and not relay.agent_online()
    except Exception:
        return False


def remember_ahead():
    """Dec 20: while the clinic's computer is on, the schedule for the whole booking window is read and kept every
    10 minutes, even when nobody opens a booking form, so the form has times to show once the computer is off.
    Returns True when it was read."""
    try:
        if not _caps().has_pms:
            return False
        from pms.opendental import relay
        if relay.route() != "agent" or not relay.token() or not relay.agent_online():
            return False
    except Exception:
        return False
    if _od_schedule_days():
        with _od_lock:
            _refresh_od_schedules()
    od, _ghl = _clients()
    first = _now().date()
    last = first + timedelta(days=int(_cfg("SCHEDULER_WINDOW_DAYS", 60)))
    apts = []
    for op in (_booking_ops() or [None]):
        apts += cs._all_appointments(od, first.isoformat(), last.isoformat(), **({} if op is None else {"op": op}))
    _remember_apts(first, last, apts)
    return True


def _remember_loop(every=600):
    """remember_ahead every 10 minutes, and as soon as the computer is back after being off."""
    time.sleep(30)
    was_on, done_at = False, 0.0
    while True:
        try:
            from pms.opendental import relay
            on = relay.agent_online()
            if on and (not was_on or time.time() - done_at >= every):
                if remember_ahead():
                    done_at = time.time()
            was_on = on
        except Exception as e:
            log(f"Scheduler: couldn't keep the schedule for when the clinic's computer is off ({str(e)[:150]}).")
            done_at = time.time()      # tried: again in 10 minutes, not every 30 seconds
        time.sleep(30)


def _last_load():
    if _last["loaded"]:
        return
    _last["loaded"] = True
    try:
        with open(LAST_FILE, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            _last["days"] = data.get("days") if isinstance(data.get("days"), dict) else {}
            _last["hours"] = data.get("hours") if isinstance(data.get("hours"), dict) else {}
    except (OSError, ValueError):
        pass


def _last_save():
    try:
        with open(LAST_FILE + ".tmp", "w", encoding="utf-8") as f:
            json.dump({"days": _last["days"], "hours": _last["hours"], "at": time.time()}, f)
        os.replace(LAST_FILE + ".tmp", LAST_FILE)
    except OSError as e:
        log(f"Scheduler: couldn't keep the last schedule ({e}).")


def _remember_apts(first, last, apts):
    """The appointments just read for first..last replace what was known for those days."""
    with _last_lock:
        _last_load()
        days = {}
        d = first
        while d <= last:
            days[d.isoformat()] = []
            d += timedelta(days=1)
        seen = set()
        for a in apts:
            day = str(a.get("AptDateTime") or "")[:10]
            num = a.get("AptNum")
            if day in days and (num is None or num not in seen):   # read chair by chair: each visit kept once
                seen.add(num)
                days[day].append({k: a.get(k) for k in _KEEP if k in a})
        _last["days"].update(days)
        today = _now().date().isoformat()
        _last["days"] = {k: v for k, v in _last["days"].items() if k >= today}
        _last_save()


def _known_apts(first, last):
    """(appointments known for first..last, [days never read]) from the last schedule."""
    with _last_lock:
        _last_load()
        apts, unknown = [], []
        d = first
        while d <= last:
            key = d.isoformat()
            if key in _last["days"]:
                apts += _last["days"][key]
            else:
                unknown.append(d)
            d += timedelta(days=1)
        return apts, unknown


def _remember_hours(days):
    with _last_lock:
        _last_load()
        _last["hours"] = {k: [list(x) for x in v] for k, v in days.items()}
        _last_save()


def _known_hours():
    with _last_lock:
        _last_load()
        return {k: [tuple(x) for x in v] for k, v in _last["hours"].items()}


def _od_schedule_days():
    """The weekdays whose hours come from the Open Dental schedule (SCHEDULER_OD_SCHEDULE_DAYS): a set of 0-6."""
    if not _caps().has_pms:
        return set()      # no practice system (a booking-only clinic): its hours are the set hours, always
    v = _cfg("SCHEDULER_OD_SCHEDULE_DAYS", []) or []
    if str(v).strip().lower() == "all":
        return set(range(7))
    try:
        return {int(x) for x in v}
    except (TypeError, ValueError):
        return set()


class _NoDateRange(Exception):
    """This Open Dental doesn't understand dateStart / dateEnd on /schedules (an older version)."""


def _schedule_rows(od, params, first=None, last=None):
    """Every /schedules row for these parameters, a page at a time (Open Dental answers 100 a page). With first /
    last (a date range): _NoDateRange when Open Dental refuses the range or ignores it (rows outside it)."""
    out, off = [], 0
    for _ in range(200):
        r = getattr(od, "_http", requests).get(f"{od.base_url}/schedules", headers=od.headers, timeout=30, params=dict(params, Offset=off))
        if r.status_code == 404:
            break   # Open Dental answers 404 when nothing is scheduled
        if first and r.status_code == 400:
            raise _NoDateRange()
        r.raise_for_status()
        page = r.json() if isinstance(r.json(), list) else []
        if first and any(not first <= str(x.get("SchedDate") or "")[:10] <= last for x in page):
            raise _NoDateRange()
        out += page
        if len(page) < 100:
            break
        off += len(page)
    return out


def _read_od_schedules(dates):
    """{"YYYY-MM-DD": [(open minute, close minute), ...]} of the providers scheduled in Open Dental on those dates
    (GET /schedules, SchedType Provider). Only SCHEDULER_OD_SCHEDULE_PROVS count, when that is set.
    All the dates in ONE date-range read (page by page): asking one Saturday at a time took about 0.65 s each, 6 s
    for a 60-day window, and the patient waited for it. An Open Dental too old for date ranges is asked a day at a
    time, as before."""
    od, _ghl = _clients()
    provs = {str(x) for x in (_cfg("SCHEDULER_OD_SCHEDULE_PROVS", []) or [])}
    out = {d: [] for d in dates}
    if not dates:
        return out
    try:
        rows = _schedule_rows(od, {"dateStart": min(dates), "dateEnd": max(dates), "SchedType": "Provider"},
                              min(dates), max(dates))
    except _NoDateRange:
        rows = []
        for d in dates:
            rows += [dict(x, SchedDate=x.get("SchedDate") or d)
                     for x in _schedule_rows(od, {"date": d, "SchedType": "Provider"})]
    wanted = set(dates)
    for row in rows:
        day = str(row.get("SchedDate") or "")[:10]
        if day not in wanted or (provs and str(row.get("ProvNum")) not in provs):
            continue   # the range also brings the weekdays in between: only the asked dates count
        try:
            a, b = _hm(str(row["StartTime"])[:5]), _hm(str(row["StopTime"])[:5])
        except (KeyError, ValueError):
            continue
        if b > a:
            out[day].append((a, b))
    return out


_od_lock = threading.Lock()          # one read of the Open Dental hours at a time
_od_refreshing = threading.Lock()    # held while a background refresh is running


def _refresh_od_schedules():
    """Reads the Open Dental hours for the whole booking window. On failure the hours already known are kept (none:
    those days are closed online, never a time that isn't really open) and it is tried again after 2 minutes."""
    today = _now().date()
    wanted = _od_schedule_days()
    dates = [(today + timedelta(days=i)).isoformat()
             for i in range(int(_cfg("SCHEDULER_WINDOW_DAYS", 60)) + 1)
             if (today + timedelta(days=i)).weekday() in wanted]
    try:
        days = _read_od_schedules(dates)
        _od_sched["days"], _od_sched["at"] = days, time.time()
        _remember_hours(days)
    except Exception as e:
        _od_sched["failed_at"] = time.time()
        log(f"Scheduler: couldn't read the Open Dental schedule ({str(e)[:150]}); those days are closed online "
            f"for now.")


def _od_due():
    now = time.time()
    return now - _od_sched["at"] > 600 and now - _od_sched["failed_at"] > 120


def _refresh_in_background():
    if not _od_refreshing.acquire(blocking=False):
        return   # one is already running

    def run():
        try:
            with _od_lock:
                if _od_due():
                    _refresh_od_schedules()
        finally:
            _od_refreshing.release()
    threading.Thread(target=run, name="scheduler-od-hours", daemon=True).start()


def _safe_warm_up():
    try:
        warm_up()
    except Exception as e:   # never stops the server: the first patient simply reads them
        log(f"Scheduler: couldn't read the Open Dental hours ahead ({str(e)[:150]}).")


def warm_up():
    """Reads the Open Dental hours ahead of the first patient (at start, in the background), so nobody waits for
    them. Nothing to do for a clinic whose hours are all in SCHEDULER_HOURS."""
    if not _od_schedule_days():
        return
    with _od_lock:
        if _od_due():
            _refresh_od_schedules()


def _od_windows(day):
    """Opening hours of `day` from the Open Dental schedule, as [(open, close)] minutes (merged). Read for the whole
    booking window at once and kept 10 minutes; after that the known hours are still shown at once while the new
    ones are read in the background (only the very first read is waited for). If Open Dental can't be read, the day
    is closed (never a time that isn't really open) and it is tried again after 2 minutes. While the clinic's computer
    is off, the hours known last are used and nothing is read (Dec 20)."""
    if _computer_off():
        if not _od_sched["days"]:
            _od_sched["days"] = _known_hours()
    elif _od_due():
        if _od_sched["at"]:
            _refresh_in_background()
        else:
            with _od_lock:            # several forms at once: one read, the others wait for it
                if _od_due():
                    _refresh_od_schedules()
    spans = sorted(_od_sched["days"].get(day.isoformat(), []))
    merged = []
    for a, b in spans:
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged


def _windows(day):
    """[(open minute, close minute)] the clinic is open on `day`: its hours (below) minus its SCHEDULER_BREAKS."""
    f = _cur_form()
    form_breaks = []
    for span in _form_day_breaks(f, day):   # a booking form's own excluded time that day
        try:
            form_breaks.append((_hm(span[0]), _hm(span[1])))
        except (TypeError, ValueError, IndexError):
            continue
    return _minus_breaks(_union(_open_windows(day)), _breaks(day) + [x for x in form_breaks if x[1] > x[0]])


def _union(windows):
    """The windows sorted, with overlapping or touching ones merged: hours saved twice (9-5 and 1-5) are offered
    once (Dec 2: Aroma's 1-4 PM were listed twice)."""
    out = []
    for a, b in sorted(w for w in windows if w[1] > w[0]):
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def _form_day_breaks(f, day):
    """A booking form's breaks on `day`: saved per day ({"0": [["12:00", "13:00"]]}, Dec 2), or one lunch break for
    every day it is open ([["12:00", "13:00"]], before)."""
    breaks = (f or {}).get("breaks")
    if isinstance(breaks, dict):
        return breaks.get(str(day.weekday())) or []
    return breaks if isinstance(breaks, list) else []


def _breaks(day):
    """SCHEDULER_BREAKS for `day`'s weekday: [(from minute, to minute)] never offered (a lunch break), e.g.
    {"5": [["12:00", "13:00"]]}. They apply to the file's hours and to the Open Dental schedule alike. A badly
    written break is skipped."""
    breaks = _cfg("SCHEDULER_BREAKS", {}) or {}
    spans = breaks.get(day.weekday(), breaks.get(str(day.weekday()), [])) if isinstance(breaks, dict) else []
    out = []
    for span in spans or []:
        try:
            a, b = _hm(span[0]), _hm(span[1])
        except (TypeError, ValueError, IndexError):
            continue
        if b > a:
            out.append((a, b))
    return out


def _minus_breaks(windows, breaks):
    """The open windows with the breaks cut out of them."""
    for a, b in breaks:
        cut = []
        for o, c in windows:
            if b <= o or a >= c:
                cut.append((o, c))
                continue
            if a > o:
                cut.append((o, a))
            if b < c:
                cut.append((b, c))
        windows = cut
    return windows


def _open_windows(day):
    """[(open minute, close minute)]: SCHEDULER_HOURS (or the booking form's own hours), or the Open Dental schedule
    for the weekdays in SCHEDULER_OD_SCHEDULE_DAYS."""
    f = _cur_form()
    if f is not None and f.get("hours"):   # a booking form with its own hours (keys "0".."6" from the dashboard):
        spans = f["hours"].get(str(day.weekday()), f["hours"].get(day.weekday(), []))   # they replace even the
        return [(_hm(o), _hm(c)) for o, c in spans or []]                                # Open Dental schedule days
    if day.weekday() in _od_schedule_days():
        return _od_windows(day)
    return [(_hm(o), _hm(c)) for o, c in _cfg("SCHEDULER_HOURS", DEFAULT_HOURS).get(day.weekday(), [])]


def _gap_minutes():
    return max(0, int(_cfg("SCHEDULER_GAP_MINUTES", 0) or 0))


def _right_after(end):
    """The start time offered right after a visit that ends at `end` (no gap): the same minute, or the next one that fits
    a schedule in steps of 10 or 15 minutes (Open Dental refuses a start between its steps): 6:40 -> 6:40, 6:35 -> 6:40."""
    t = end.replace(second=0, microsecond=0)
    if t < end:
        t += timedelta(minutes=1)
    while t.minute % 10 and t.minute % 15:
        t += timedelta(minutes=1)
    return t


def _chair_just_freed(cal, start, busy):
    """Does a visit in this chair end right before `start`? Only then is an odd time like 6:40 offered."""
    return any(_right_after(e) == start for _, e in busy.get(cal["ghl_calendar_id"], []))


def _candidates(day, minutes, earliest, busy=None):
    """Every start time the clinic offers on `day` for an appointment of `minutes` (naive datetimes).
    With SCHEDULER_GAP_MINUTES and `busy` ({calendar: [(start, end)]}), two more start times per appointment
    (SCHEDULER_START_AFTER_GAP, on by default): the minute right after its gap (10:30 + 20 = 10:50), and the latest
    start that ends a gap before it (a 30-min visit before 10:00: 9:10). Without a gap: the time right after each
    appointment ends (_right_after). Whether a chair is really free then is still checked by _free_calendar."""
    if day.isoformat() in _cfg("SCHEDULER_CLOSED_DATES", []):
        return []
    import holidays   # (Dec 17) the holidays the clinic closes on (SCHEDULER_HOLIDAYS: its region and which ones)
    if holidays.closed_on(day, _cfg("SCHEDULER_HOLIDAYS", None)):
        return []
    step = max(5, int(_cfg("SCHEDULER_STEP_MINUTES", 30)))
    windows = _windows(day)
    out = []
    for open_m, close_m in windows:
        t = open_m
        while t + minutes <= close_m:
            s = datetime.combine(day, datetime.min.time()) + timedelta(minutes=t)
            if s >= earliest:
                out.append(s)
            t += step
    gap = _gap_minutes()
    if busy and _cfg("SCHEDULER_START_AFTER_GAP", True):
        extra = set()
        # only the chairs the form books into: an appointment in a chair that isn't bookable online (or in another
        # chair) says nothing about when THIS chair is free, so it adds no odd times like 10:50
        bookable = {c["ghl_calendar_id"] for c in config.CALENDAR_MAP if "op" in c and c.get("online") is not False}
        for cal_id, spans in busy.items():
            if cal_id not in bookable and cal_id != "(same visit)":
                continue
            for st, e in spans:
                for t in ((e + timedelta(minutes=gap), st - timedelta(minutes=gap + minutes)) if gap   # after it, before it
                          else (_right_after(e),)):
                    if t.date() != day or t < earliest:
                        continue
                    m = t.hour * 60 + t.minute
                    if any(o <= m and m + minutes <= c for o, c in windows):
                        extra.add(t)
        out = sorted(set(out) | extra)
    return out


BOOK_GRACE_MINUTES = 15   # (Dec 28) offered at 5:58 with 4 hours' notice, 10:00 can still be booked until 6:15


def _earliest(now):
    """The first moment offered: the minimum notice from now."""
    return now + timedelta(hours=float(_cfg("SCHEDULER_MIN_NOTICE_HOURS", 4)))


def _not_offered(start, minutes, now, busy):
    """Why `start` can't be booked (the patient's message), or None. The notice counts from when the form showed the
    time, so it may be up to BOOK_GRACE_MINUTES short here; never a time that has passed."""
    if start in _candidates(start.date(), minutes, max(now, _earliest(now) - timedelta(minutes=BOOK_GRACE_MINUTES)), busy):
        return None
    if start in _candidates(start.date(), minutes, datetime.min, busy):   # only the notice is in the way
        return "That time is too soon to book online. Please pick another one."
    return "That time isn't available any more. Please pick another one."


# ── What is already taken (Open Dental + GHL calendar) ──────────────

def _ms(dt):
    return int(datetime.fromisoformat(cs._iso(dt)).timestamp() * 1000)


_busy_locks = {}                 # (first, last) -> lock: forms opening together share one read
_busy_locks_guard = threading.Lock()


def _busy(first, last, fresh=False):
    """{calendar_id: [(start, end), ...]} between two dates, from Open Dental and from the GHL calendar.
    Kept SCHEDULER_CACHE_SECONDS. Forms that ask at the same moment (the form pre-loads every visit type at once)
    wait for one read instead of each doing its own; fresh=True (the watcher, a booking) always reads again."""
    key = (first, last)
    ttl = int(_cfg("SCHEDULER_CACHE_SECONDS", 3 if _polled() else 20))
    hit = _busy_cache.get(key)
    if not fresh and hit and time.time() - hit[0] < ttl:
        return hit[1]
    with _busy_locks_guard:
        if len(_busy_locks) > 200:
            for k in [k for k, lk in _busy_locks.items() if not lk.locked()]:
                del _busy_locks[k]
        lock = _busy_locks.setdefault(key, threading.Lock())
    with lock:
        hit = _busy_cache.get(key)
        if not fresh and hit and time.time() - hit[0] < ttl:
            return hit[1]   # another form read it while this one waited
        try:
            again = getattr(_clients()[0], "expect_fresh", None) if fresh else None
            if again:            # Oryx through the clinic's computer remembers its days: a booking reads its own again
                again(first.isoformat(), last.isoformat())
            busy = _read_busy(first, last)
        except Exception as e:   # Dec 4: Open Dental took over 30 s (ReadTimeout) and the form crashed
            log(f"Scheduler: couldn't read the schedule ({type(e).__name__}: {str(e)[:200]})")
            if not fresh and hit and time.time() - hit[0] < STALE_OK:
                return hit[1]    # times read a few minutes ago (it keeps its time); a booking still reads fresh
            raise ScheduleUnreadable(str(e)[:200]) from e
        _busy_cache[key] = (time.time(), busy)
        return busy


def _read_busy(first, last):
    """The reads behind _busy. Every chair (Open Dental) and every calendar (GHL) is read AT THE SAME TIME: one after
    another they added up to about 3 s before a patient saw any time; together it is about the slowest single read."""
    from concurrent.futures import ThreadPoolExecutor
    od, ghl = _clients()
    start = datetime.combine(first, datetime.min.time())
    end = datetime.combine(last + timedelta(days=1), datetime.min.time())
    # only the chairs the form books into: fast, and no limit even for a clinic with thousands of visits
    ops = (_booking_ops() or [None]) if _caps().has_pms else []   # no practice system: only the GHL calendars
    cals = list(dict.fromkeys([c["ghl_calendar_id"] for c in config.CALENDAR_MAP]
                              + [f["calendar"]["ghl_calendar_id"] for f in _forms()   # every booking form's calendar
                                 if (f.get("calendar") or {}).get("ghl_calendar_id")]
                              + [c["ghl_calendar_id"] for f in _forms()   # and its services' own (Dec 3)
                                 for c in (f.get("svc_calendars") or {}).values()
                                 if isinstance(c, dict) and c.get("ghl_calendar_id")]))

    def od_read(op):
        kw = {} if op is None else {"op": op}
        return cs._all_appointments(od, first.isoformat(), last.isoformat(), **kw)

    def ghl_read(cid):
        spans = []
        try:
            cur = start
            while cur < end:
                nxt = min(cur + timedelta(days=31), end)
                for ev in ghl.get_calendar_events(cid, _ms(cur), _ms(nxt)):
                    if cs._event_status(ev) in ("cancelled", "canceled", "invalid", "noshow", "no_show"):
                        continue
                    try:
                        spans.append((cs._local(ev["startTime"]), cs._local(ev["endTime"])))
                    except (KeyError, ValueError):
                        pass
                cur = nxt
        except Exception as e:   # still offer times from Open Dental; the sync double-checks every booking
            log(f"Scheduler: couldn't read the GHL calendar {cid}: {e}")
        return spans

    closed = bool(ops) and _computer_off()   # Dec 20: the clinic's computer is off: the last schedule, not a read
    unknown = []
    with ThreadPoolExecutor(max_workers=max(1, min(8, (0 if closed else len(ops)) + len(cals)))) as pool:
        od_jobs = [] if closed else [pool.submit(od_read, op) for op in ops]
        ghl_jobs = {cid: pool.submit(ghl_read, cid) for cid in cals}
        if closed:
            od_apts, unknown = _known_apts(first, last)
        else:
            try:
                od_apts = [a for job in od_jobs for a in job.result()]   # Open Dental unreadable: the whole read fails
            except Exception as e:
                if not _oryx():
                    raise
                # Oryx (Dec 30, Patrice): its computer is on, but nobody is signed in to Windows or Oryx there (the clinic is
                # closed), or Oryx is down: the last known times too. A day never read shows none.
                log(f"Scheduler: Oryx can't be read now ({str(e)[:120]}): the last known schedule is used.")
                od_apts, unknown = _known_apts(first, last)
            else:
                if ops:
                    _remember_apts(first, last, od_apts)
        from_ghl = {cid: job.result() for cid, job in ghl_jobs.items()}
    busy = {}
    for cal in config.CALENDAR_MAP:
        cid = cal["ghl_calendar_id"]
        spans = busy.setdefault(cid, [])   # several chairs can share one GHL calendar (a single-calendar clinic)
        for a in od_apts:
            if a.get("AptStatus") in config.NON_BLOCKING_APT_STATUSES:
                continue
            if "op" in cal:
                if str(cal.get("op")) == cs.ANY_CHAIR:
                    if any("op" in c and str(c.get("op")) == str(a.get("Op")) for c in config.CALENDAR_MAP):
                        continue   # that chair has its own entry (it counts it, on its own calendar)
                elif str(a.get("Op")) != str(cal.get("op")):
                    continue
            elif str(cal.get("provider", "")) not in [str(x) for x in (a.get("Providers") or [])]:
                continue   # a provider's calendar: that provider's appointments
            try:
                spans.append(cs._od_span(a))
            except (KeyError, ValueError):
                pass
    for cid in cals:
        busy.setdefault(cid, []).extend(from_ghl[cid])   # (a form's calendar may be missing from CALENDAR_MAP)
    for d in unknown:   # a day the clinic's computer never sent: no times offered that day (never a taken one)
        whole = (datetime.combine(d, datetime.min.time()), datetime.combine(d + timedelta(days=1), datetime.min.time()))
        for cid in list(busy) or [c["ghl_calendar_id"] for c in config.CALENDAR_MAP]:
            busy.setdefault(cid, []).append(whole)
    return busy


def _parse_holds(text):
    """"2026-10-27 10:30|90;2026-10-27 10:30|60" -> [(start, end), ...]: the times already chosen for the other
    patients of the same visit (at most 6)."""
    out = []
    for part in str(text or "").split(";")[:MAX_PATIENTS]:
        try:
            when, mins = part.split("|")
            st = datetime.strptime(when.strip(), "%Y-%m-%d %H:%M")
            out.append((st, st + timedelta(minutes=max(5, min(600, int(mins))))))
        except ValueError:
            continue
    return out


def _with_holds(busy, holds, want_op=None, type_id=None):
    """A copy of `busy` where each held time already uses up the first free chair, exactly like booking will."""
    busy = {k: list(v) for k, v in busy.items()}
    for st, en in holds:
        cal = _free_calendar(busy, st, en, want_op, type_id)
        if cal:
            busy[cal["ghl_calendar_id"]].append((st, en))
    return busy


def _booking_ops():
    """The Open Dental chairs the booking form can book into (their appointments are all it needs to read), or None
    to read every appointment: Oryx, a provider's calendar, a catch-all chair."""
    if _oryx():
        return None
    ops = []
    for c in config.CALENDAR_MAP:
        if "op" not in c:
            return None   # a provider's calendar: every appointment of that provider counts
        if str(c.get("op")) == cs.ANY_CHAIR:
            # Open Dental never books into the catch-all (see _free_calendar), so its appointments say nothing
            # about when a bookable chair is free. Skipping it keeps reading to the bookable chairs only, even
            # for a clinic that shows its WHOLE schedule on GHL ("op": "*") -- otherwise every open form would
            # read every appointment every few seconds, on the same Open Dental key the sync uses. A clinic whose
            # only entry is the catch-all still reads everything (ops stays empty -> None).
            continue
        if c.get("online") is not False and str(c["op"]) not in ops:
            ops.append(str(c["op"]))
    return ops or None


def _free_calendar(busy, start, end, want_op=None, type_id=None):
    """The first calendar whose chair is free from start to end, or None. A calendar entry with "online": False
    (e.g. a hygiene chair) is never given to the online booking form; its Open Dental appointments still block time.
    SCHEDULER_GAP_MINUTES: that many free minutes must stay before and after the other appointments in the chair.
    want_op: the chair this appointment type asks for ("op" on its SCHEDULER_TYPES entry, e.g. emergencies in the
    clinic's emergency column). Dec 14 (Patrice): the service books ONLY into that chair ("op_only", on unless saved
    False); when it's busy the time isn't free. With "op_only" False it moves to its "op_else" chair, or to any free
    chair when none is picked. No preferred chair ("Any chair"): any free chair, as before. A preferred chair that
    isn't bookable online any more (left the map, "online": false): any free chair too, so the service never
    vanishes from the form. The clinic's "Allow double booking" (PREVENT_DOUBLE_BOOKING False): when no chair is
    free, the time is still booked, into the first chair it may use (its preferred one), unless that chair only offers
    free times online (ONLINE_FREE_OPS, Dec 28).
    type_id: the service being booked. On a booking-only clinic's form a service can have its own GHL calendar
    ("svc_calendars", Dec 3): it books there only, else into the form's calendar."""
    gap = timedelta(minutes=_gap_minutes())
    cals = list(config.CALENDAR_MAP)
    f = _cur_form()
    if f is not None and "ops" not in f:   # a booking-only clinic's form books into its own calendar only
        # (an Open Dental / Oryx form uses every chair bookable online, Dec 2; its old "ops" list no longer applies)
        own = (f.get("svc_calendars") or {}).get(type_id) if type_id else None
        cal = dict(own or f.get("calendar") or {})
        cals = [dict(cal, op=cs.ANY_CHAIR)] if cal.get("ghl_calendar_id") else []
    chairs_form = f is None or "ops" in f   # an Open Dental / Oryx clinic's chairs (not a booking-only form)
    if want_op not in (None, "") and chairs_form:
        def chair(op):
            return [c for c in cals if "op" in c and c.get("online") is not False and str(c.get("op")) == str(op)]
        mine = chair(want_op)
        if mine:
            t = next((x for x in _cfg("SCHEDULER_TYPES", DEFAULT_TYPES) or []
                      if isinstance(x, dict) and str(x.get("id")) == str(type_id)), {}) if type_id else {}
            if t.get("op_only", True) is False:   # its switch "Only this chair" is off
                other = t.get("op_else")
                rest = chair(other) if other not in (None, "") else [c for c in cals if c not in mine]
                cals = mine + [c for c in rest if c not in mine]   # its own chair first, then where it may move
            else:
                cals = mine   # its preferred chair only
    usable = []
    for cal in cals:
        if cal.get("online") is False or "op" not in cal:
            continue   # (a provider's calendar is never a chair the form books into)
        if str(cal.get("op")) == cs.ANY_CHAIR and not _oryx():
            continue   # Open Dental needs a real chair to write the booking into
        usable.append(cal)
        if not any(start - gap < e and end + gap > s for s, e in busy.get(cal["ghl_calendar_id"], [])):
            return cal
    if usable and chairs_form:   # (Dec 17) per chair: the first chair it may use that allows two at once
        import chair_rules
        return next((cal for cal in usable if chair_rules.online_double_ok(cal.get("op"))), None)
    return None


def _taken_now(cal, start, end):
    """(Dec 29, Patrice) The last look, right before the booking is made: did the front desk take this time while the patient's
    contact was being made? Then the form says so. Only for a chair (Dec 31: Oryx's too) that doesn't allow double booking. Taken even
    later: the sync sees it (calendar_sync._give_way), and the clinic is told to call the patient."""
    import chair_rules
    if not _caps().has_pms or cal.get("op") in (None, "") or str(cal.get("op")) == cs.ANY_CHAIR or chair_rules.double_ok(cal.get("op")):
        return False
    try:
        busy = _busy(start.date(), start.date(), fresh=True).get(cal["ghl_calendar_id"], [])
    except Exception as e:
        log(f"Scheduler: the last look at the schedule failed ({e.__class__.__name__}); booking as it was.")
        return False
    return any(start < e and end > s for s, e in busy)


# ── Small protections for a public form ─────────────────────────────

def _client_ip():
    return request.headers.get("CF-Connecting-IP") or request.headers.get("X-Forwarded-For", "").split(",")[0].strip() \
        or request.remote_addr or "?"


def _too_many(kind, limit, per_seconds):
    now = time.time()
    k = (kind, _client_ip())
    recent = [t for t in _hits.get(k, []) if now - t < per_seconds]
    recent.append(now)
    _hits[k] = recent
    if len(_hits) > 5000:   # keep memory small
        for old in [x for x, v in _hits.items() if not v or now - v[-1] > 3600]:
            _hits.pop(old, None)
    return len(recent) > limit


def _origin_header():
    allowed = _cfg("SCHEDULER_ALLOWED_ORIGINS", ["*"])
    origin = request.headers.get("Origin", "")
    if "*" in allowed:
        return "*"
    return origin if origin in allowed else ""


@bp.before_request
def _preflight():
    if request.method == "OPTIONS":
        return Response(status=204)


@bp.errorhandler(ScheduleUnreadable)
def _unreadable(_e):
    """Times or a booking while the schedule can't be read: a plain message for the patient; nothing is booked."""
    return jsonify(error=UNREADABLE), 503


@bp.after_request
def _cors(resp):
    o = _origin_header()
    if o:
        resp.headers["Access-Control-Allow-Origin"] = o
        resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
        resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        resp.headers["Vary"] = "Origin"
    return resp


# ── Pages ───────────────────────────────────────────────────────────

def _thank_you_url(f):
    """(Dec 10) Where the patient goes 5 seconds after booking: the form's own thank-you page, else the clinic's
    (SCHEDULER_THANK_YOU_URL), else "" (they stay on the confirmation). Only ever a web address."""
    for url in ((f or {}).get("thank_you_url"), _cfg("SCHEDULER_THANK_YOU_URL", "")):
        url = str(url or "").strip()
        if url and re.match(r"^https?://[^\s/]+\.[^\s/]+(/\S*)?$", url, re.I) and len(url) <= 500:
            return url
    return ""


@bp.get("/scheduler/config")
def scheduler_config():
    if _not_set_up():
        return jsonify(error=NOT_SET_UP, types=[]), 503
    _use_form(request.args.get("form"))
    clinic = dict(_cfg("SCHEDULER_CLINIC", {}))
    f = _cur_form() or {}
    colors = dict(_cfg("SCHEDULER_COLORS", {}))
    if f.get("color"):
        colors["main"] = f["color"]
    return jsonify(
        types=[{"id": t["id"], "name": t["name"], "minutes": t["minutes"], "icon": t.get("icon", "tooth")}
               for t in _types()],
        clinic=clinic,
        form=f.get("id", ""),
        title=f.get("title", ""),
        colors=colors,
        window_days=int(_cfg("SCHEDULER_WINDOW_DAYS", 60)),
        thank_you_url=_thank_you_url(f),
        timezone=_cfg("GHL_TIMEZONE", ""),
        provider=_cfg("SCHEDULER_PROVIDER_NAME", ""),
        ack=_ack(),   # (Dec 30) what patients confirm before the review, for some services
        phone_verify=_phone_verify_on(),   # (Dec 15) the cell number checked by a texted code (off for now, Dec 23)
    )


@bp.get("/scheduler/widget.js")
def scheduler_widget_js():
    with open(os.path.join(HERE, "scheduler_widget.js"), encoding="utf-8") as f:
        resp = Response(f.read(), mimetype="application/javascript")
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@bp.get("/scheduler")
def scheduler_page():
    form = re.sub(r"[^a-z0-9-]", "", (request.args.get("form") or "").lower())[:30]   # a booking form's id
    box, src = (f"od-scheduler-{form}", f"scheduler/widget.js?form={form}") if form else ("od-scheduler", "scheduler/widget.js")
    html = ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>Book an appointment</title></head><body style="margin:0;background:#eef1f5">'
            '<style>@media (min-width:641px){body{padding:28px 16px 40px}}</style>'   # the form on grey (Dec 2 look)
            f'<div id="{box}" data-standalone></div><script src="{src}"></script></body></html>')
    return Response(html, mimetype="text/html")


@bp.get("/scheduler/availability")
def scheduler_availability():
    if _too_many("avail", 120, 60):
        return jsonify(error="Too many requests, please wait a moment."), 429
    if _not_set_up():
        return jsonify(error=NOT_SET_UP), 503
    _use_form(request.args.get("form"))
    t = _type(request.args.get("type", ""))
    if not t:
        return jsonify(error="Unknown appointment type."), 400
    if not config.CALENDAR_MAP:
        return jsonify(error="Online booking isn't set up yet."), 503
    now = _now()
    earliest = _earliest(now)
    first = now.date()
    last = first + timedelta(days=int(_cfg("SCHEDULER_WINDOW_DAYS", 60)))
    _last_seen[0] = time.time()
    if _polled():   # someone is looking at the times: copy any fresh change from a polled PMS (Oryx) into GHL now
        try:
            import pms
            pms.nudge()
        except Exception:
            pass
    version = _version[0]   # read BEFORE looking at the schedule: a change meanwhile just causes one more refresh
    busy = _with_holds(_busy(first, last), _parse_holds(request.args.get("hold")), t.get("op"), t["id"])
    days, gap = {}, _gap_minutes()
    d = first
    while d <= last:
        free = []
        usual = set(_candidates(d, t["minutes"], earliest))
        for s in _candidates(d, t["minutes"], earliest, busy):
            cal = _free_calendar(busy, s, s + timedelta(minutes=t["minutes"]), t.get("op"), t["id"])
            if cal and (gap or s in usual or _chair_just_freed(cal, s, busy)):
                free.append(s.strftime("%H:%M"))
        days[d.isoformat()] = free
        d += timedelta(days=1)
    return jsonify(days=days, minutes=t["minutes"], version=version,
                   earliest=earliest.strftime("%Y-%m-%d %H:%M"))   # the form drops the times this passes while it's open


@bp.get("/scheduler/version")
def scheduler_version():
    """Cheap (no Open Dental call): changes whenever the schedule changes. The form polls it."""
    if _too_many("ver", 90, 60):
        return jsonify(error="slow down"), 429
    _last_seen[0] = time.time()
    resp = jsonify(v=_version[0])
    resp.headers["Cache-Control"] = "no-store"
    return resp


# ── Booking ─────────────────────────────────────────────────────────

MAX_PATIENTS = 6
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")


def _clean(value, limit):
    return re.sub(r"[\x00-\x1f\x7f]", " ", str(value or "")).strip()[:limit]


def _norm_phone(raw):
    """The only rule is the number of digits: exactly 11 (spaces, dashes, brackets and a leading + are ignored).
    Returns "+" and the 11 digits, or None if there are more or fewer."""
    d = re.sub(r"\D", "", str(raw or ""))
    return "+" + d if len(d) == 11 else None


def _booking_fields(f, type_name, start):
    """(Dec 11) The contact's booking fields, for the clinic's GHL workflow email. Dec 12: Booking Appointments,
    every appointment of the email laid out one under the other (_appt_block)."""
    return {"Booking New Patient": {"no": "Yes", "yes": "No"}.get(f.get("existing") or "", ""),
            "Booking Treatment": type_name,
            "Booking Date and Time": _when(start),
            "Booking Message": f.get("notes") or "-",
            "Booking Appointments": _appt_block(f, type_name, start)}


def _display_name(f):
    """The patient's name as typed, each word starting with a capital ("test test4" -> "Test Test4")."""
    return " ".join(w[:1].upper() + w[1:] for w in f"{f.get('first', '')} {f.get('last', '')}".split())


def _appt_block(f, type_name, start):
    """(Dec 12) One appointment for the emails (HTML lines):
        <b>Sara Lewis</b> (new patient)
        Dental Emergency
        Wednesday, December 16, 2026 at 1:00 PM
        Message: ... (only when there is one)"""
    import html as _h
    who = {"no": " (new patient)", "yes": " (existing patient)"}.get(f.get("existing") or "", "")
    lines = [f"<b>{_h.escape(_display_name(f))}</b>{who}", _h.escape(type_name), _h.escape(_when(start))]
    if (f.get("notes") or "").strip():
        lines.append("Message: " + _h.escape(f["notes"].strip()))
    return "<br>".join(lines)


def _workflow_clinic():
    """(Dec 11) This clinic's booking emails come from its GHL workflow (booking_bcc.workflow_sends)."""
    try:
        import booking_bcc
        import ghl_auth
        return booking_bcc.workflow_sends(ghl_auth.clinic())
    except Exception:
        return False


BOOKING_WORKFLOW = "Online Booking Email"   # (Dec 16) the clinic's booking-email workflow, found by this name
_wf_cache = {}   # clinic -> (workflow id, when found)


def _booking_workflow(ghl):
    """(Dec 16) The id of the clinic's "Online Booking Email" workflow (its name, any case; a published one first),
    remembered for an hour. None if there is none."""
    try:
        import ghl_auth
        key = ghl_auth.clinic()
    except Exception:
        key = ""
    hit = _wf_cache.get(key)
    if hit and time.time() - hit[1] < 3600:
        return hit[0]
    named = [w for w in (ghl.list_workflows() or [])
             if str(w.get("name") or "").strip().lower() == BOOKING_WORKFLOW.lower() and w.get("id")]
    named.sort(key=lambda w: str(w.get("status") or "").lower() != "published")
    wid = named[0]["id"] if named else None
    if wid:
        _wf_cache[key] = (wid, time.time())
    return wid


def _start_workflow(ghl, contact_id, name):
    """(Dec 16, Patrice: "don't send email through the server, send all email through the workflow") A patient
    whose own contact has no phone or email (they belong to someone else) sends no form to GHL, so the workflow's
    trigger can't fire: the server puts their contact into the workflow instead (no tag). Called once their Booking
    fields are written. Never raises; if it can't, the clinic isn't emailed about this booking (logged)."""
    try:
        wid = _booking_workflow(ghl)
        if not wid:
            raise RuntimeError(f'no workflow named "{BOOKING_WORKFLOW}" in this clinic\'s GHL')
        ghl.add_to_workflow(contact_id, wid)
        log(f'Scheduler: {name} put into the clinic\'s "{BOOKING_WORKFLOW}" workflow (their contact has no phone or '
            f'email of its own, so no form went to GHL).')
    except Exception as e:
        log(f'Scheduler: couldn\'t put {name} into the clinic\'s "{BOOKING_WORKFLOW}" workflow ({str(e)[:150]}): '
            f'the clinic wasn\'t emailed about this booking.')


def _belongs(info):
    """(Dec 12, Patrice) Whose the patient's email / phone are when they belong to someone else:
    "Email belongs to: Jade Franklin", "Phone and email belong to: Jana Tadros", or ""."""
    names = info.get("foreign_names") or {}
    e, p = names.get("email"), names.get("phone")
    if e and p and e == p:
        return f"Phone and email belong to: {e}"
    return "; ".join(x for x in (f"Email belongs to: {e}" if e else "", f"Phone belongs to: {p}" if p else "") if x)


def _contact_url(cid):
    """(Dec 16) The contact's page in GHL (as the dashboard links it)."""
    loc = getattr(config, "GHL_LOCATION_ID", "") or ""
    return f"https://app.gohighlevel.com/v2/location/{loc}/contacts/detail/{cid}" if loc and cid else ""


def _belongs_html(info):
    """(Dec 16, Patrice) For the workflow's clinic email (Booking Belongs To): whose the typed phone / email are, each
    owner's name linked to their contact in GHL. "" when they are the patient's own."""
    import html as _h
    names, ids = info.get("foreign_names") or {}, info.get("foreign_ids") or {}

    def who(kind):
        n, url = _h.escape(names[kind]), _contact_url(ids.get(kind))
        return f'<a href="{_h.escape(url)}">{n}</a>' if url else n
    e, p = names.get("email"), names.get("phone")
    if e and p and e == p and ids.get("email", ids.get("phone")) == ids.get("phone", ids.get("email")):
        return f"Phone and email belong to: {who('email')}"
    return "<br>".join(x for x in (f"Email belongs to: {who('email')}" if e else "",
                                   f"Phone belongs to: {who('phone')}" if p else "") if x)


def _ghl_ids(f, info):
    """(Dec 11) The phone / email the booking form hands GHL's tracker for this patient: only those THEIR OWN contact
    has, so GHL can't file the booking on another person's contact (a kid's on their mother's: her workflow ran again,
    emails twice with her details). Neither: no form at all, and the server emails for that booking."""
    foreign = info.get("foreign") or ()
    return {"email": f["email"] if info.get("email_kept", True) and "email" not in foreign else "",
            "phone": f["phone"] if info.get("phone_kept", True) and "phone" not in foreign else ""}


def _family_fields(items):
    """(Dec 11) The booking fields of a family's one email: [(f, type name, start)], each field naming each patient
    ("Sara Lewis: Exam; Adam Lewis: Cleaning"). One patient: their own fields."""
    if len(items) == 1:
        return _booking_fields(*items[0])
    each = [(f"{f['first']} {f['last']}".strip(), _booking_fields(f, ty, st)) for f, ty, st in items]
    out = {k: "; ".join(f"{n}: {v[k]}" for n, v in each if v[k]) for k in each[0][1]}
    out["Booking Appointments"] = "<br><br>".join(v["Booking Appointments"] for _n, v in each)   # (Dec 12)
    out["Booking Message"] = "; ".join(f"{n}: {v['Booking Message']}" for n, v in each
                                       if v["Booking Message"] != "-") or "-"
    return out


def _write_fields(ghl, contact_id, fields):
    try:
        ghl.set_contact_fields(contact_id, fields)
    except Exception as e:
        log(f"Scheduler: couldn't write the booking fields on the contact ({e.__class__.__name__}: {str(e)[:120]})")


def _show_phone(phone):
    """+14165550500 -> (416) 555-0500 (other numbers as they are)."""
    d = "".join(ch for ch in str(phone or "") if ch.isdigit())
    if len(d) == 11 and d[0] == "1":
        d = d[1:]
    return f"({d[:3]}) {d[3:6]}-{d[6:]}" if len(d) == 10 else str(phone or "")


def _typed_fields(f, info=None):
    """(Dec 12, Patrice) The email and phone the patient TYPED, for the workflow's clinic email: their contact may not
    have them (they belong to someone else), so {{contact.email}} would be empty. "(belongs to X)" when they do."""
    names = (info or {}).get("foreign_names") or {}
    out = {}
    for field, kind, val in (("Booking Email", "email", f.get("email") or ""),
                             ("Booking Phone", "phone", _show_phone(f.get("phone")))):
        out[field] = (f"{val} (belongs to {names[kind]})" if val and names.get(kind) else val) or "-"
    out["Booking Belongs To"] = _belongs_html(info or {})   # (Dec 16) "" clears an earlier booking's
    return out


def _alert_fields(cal_ids):
    """(Dec 17, Patrice: each form decides who gets its booking emails) "Booking CC" / "Booking BCC" for the workflow's
    clinic email: the form's own lists for the calendars booked (form "alerts": {calendar id: {"cc", "bcc"}}), else
    the calendar's lists (GHL_BOOKING_ALERTS / GHL_BOOKING_BCC); BCC also the Profound team. Comma-separated."""
    form = _cur_form() or {}
    own = form.get("alerts") if isinstance(form.get("alerts"), dict) else {}
    cal_cc = _cfg("GHL_BOOKING_ALERTS", {}) or {}
    cal_bcc = _cfg("GHL_BOOKING_BCC", {}) or {}
    cc, bcc = [], []
    for k in cal_ids:
        mine = own.get(k) if isinstance(own.get(k), dict) else None
        for x in ((mine or {}).get("cc") if mine is not None else (cal_cc.get(k) if isinstance(cal_cc, dict) else [])) or []:
            cc.append(x)
        for x in ((mine or {}).get("bcc") if mine is not None else (cal_bcc.get(k) if isinstance(cal_bcc, dict) else [])) or []:
            bcc.append(x)
    try:
        import booking_bcc
        import ghl_auth
        bcc += booking_bcc.profound_for(ghl_auth.clinic())
    except Exception:
        pass
    seen, out = set(), {}
    for name, xs in (("Booking CC", cc), ("Booking BCC", bcc)):
        keep = []
        for x in xs:
            x = str(x).strip()
            if x and x.lower() not in seen:
                seen.add(x.lower())
                keep.append(x)
        out[name] = ", ".join(keep)
    return out


def _write_booking_fields(ghl, contact_id, f, type_name, start, info=None, cal_id=None):
    """Writes them on the contact; never stops a booking."""
    try:
        ghl.set_contact_fields(contact_id, dict(_booking_fields(f, type_name, start), **_typed_fields(f, info),
                                                **(_alert_fields([cal_id]) if cal_id else {})))
    except Exception as e:
        log(f"Scheduler: couldn't write the booking fields on the contact ({e.__class__.__name__}: {str(e)[:120]})")


def _existing_line(answer):
    """(Dec 11) The note's line for "Are you an existing patient?" ("" when not answered)."""
    return {"yes": "\nExisting patient: Yes.", "no": "\nExisting patient: No, a new patient."}.get(answer or "", "")


# (Dec 30, Fadi) What a clinic's patients confirm before they can review and book: a step of its own after their details.
# By the clinic's id; "service": the services whose name starts with it. Built in, not a dashboard setting (Patrice).
ACKNOWLEDGE = {"aroma": {
    "service": "New Patient Exam and Cleaning",
    "text": "We will do our best to include your cleaning in this visit, but the type of cleaning depends on your exam. If you "
            "need more treatment or there isn't enough time, it may be scheduled for a separate visit.",
    "check": "I understand that a same-day cleaning is not guaranteed."}}


def _ack():
    """This clinic's acknowledgement {"text", "check", "types": the services on this form that ask for it}, or None."""
    try:
        import ghl_auth
        a = ACKNOWLEDGE.get(ghl_auth.clinic().strip().lower())
    except Exception:
        a = None
    if not a:
        return None
    types = [t["id"] for t in _types() if " ".join(str(t["name"]).split()).lower().startswith(a["service"].lower())]
    return {"text": a["text"], "check": a["check"], "types": types} if types else None


def _ack_line(t, data):
    """The note's line for it: the patient ticked the box, or their page was opened before the form had one (still booked).
    "" when this service doesn't ask."""
    a = _ack()
    if not a or t["id"] not in a["types"]:
        return ""
    return (f'\nConfirmed on the form: "{a["check"]}"' if data.get("ack") is True else
            f'\nNOT confirmed on the form (the page was opened before this was added): "{a["check"]}"')


def _phone_line(ok):
    """(Dec 15) The note's line for the cell number check: ok True (the code typed), False (the text couldn't be
    sent), None (not checked: no / wrong / old proof), "off" (the clinic doesn't check numbers: no line)."""
    if ok == "off":
        return ""
    return {True: "\nCell phone verified by text: Yes.",
            False: "\nCell phone verified by text: No (the text couldn't be sent)."}.get(ok, "\nCell phone verified by text: No.")


def _validate(data):
    """-> (fields, error). Never trusts what the browser sent."""
    f = {
        "first": _clean(data.get("first_name"), 60),
        "last": _clean(data.get("last_name"), 60),
        "email": _clean(data.get("email"), 120).lower(),
        "phone": _norm_phone(_clean(data.get("phone"), 25)),
        "gender": {"male": "Male", "female": "Female"}.get(str(data.get("gender", "")).strip().lower()),
        "notes": _clean(data.get("notes"), 800),
        # (Dec 11) "Are you an existing patient?": "yes" / "no"; "" from a form opened before it was asked
        "existing": str(data.get("existing", "")).strip().lower() if str(data.get("existing", "")).strip().lower()
        in ("yes", "no") else "",
    }
    if not f["first"] or not f["last"]:
        return None, "Please enter your first and last name."
    if not EMAIL_RE.match(f["email"]):
        return None, "Please enter a valid email address."
    if not f["phone"]:
        return None, "Please enter a 10-digit cell phone number, e.g. (416) 555-0123."
    if not f["gender"]:
        return None, "Please select your gender."
    try:
        dob = date.fromisoformat(str(data.get("birth_date", "")))
    except ValueError:
        return None, "Please enter your birth date."
    today = _now().date()
    if dob >= today:
        return None, "Your birth date can't be today or in the future."
    if dob.year < today.year - 120:
        return None, "Please check your birth date: it is more than 120 years ago."
    f["dob"] = dob.isoformat()
    import phone_verify   # (Dec 15) whether this number was checked with a texted code (only a signed proof says yes)
    f["phone_ok"] = phone_verify.read(data.get("phone_token"), f["phone"]) if _phone_verify_on() else "off"
    return f, None


# ── (Dec 15) The cell number check: a 6-digit code texted through the clinic's GHL ────────────

NO_SMS = "We couldn't text this number just now. You can still book; the clinic will confirm your number."
PHONE_VERIFY_TRIAL = ()   # on for no clinic for now (Patrice, Dec 23); it was Demo Dental's two: "bk514768", "od230196"


def _phone_verify_on():
    """Whether this clinic's form checks the cell number by text (the Verify button). CFG_PHONE_VERIFY true / false decides
    when set; otherwise off, but for the clinics in PHONE_VERIFY_TRIAL (none for now)."""
    v = _cfg("PHONE_VERIFY", None)
    if v not in (None, ""):
        return str(v).strip().lower() in ("1", "true", "yes", "on")
    try:
        import ghl_auth
        return ghl_auth.clinic().strip().lower() in PHONE_VERIFY_TRIAL
    except Exception:
        return False


def _texting_contact(ghl, phone, first, last):
    """GHL texts a contact: the one that has this number, or a new one with the name typed (no email, no tag)."""
    c = _lookup_contact(ghl, phone=phone)
    if c and c.get("id"):
        return c["id"]
    res = ghl.upsert_contact(first, last, phone, None, tags=[]) or {}
    cid = (res.get("contact") or {}).get("id") or res.get("id")
    if not cid:
        raise RuntimeError("no contact id")
    import phone_verify
    phone_verify.remember(cid, phone)   # (Dec 15) its booking takes it over, whatever name is booked
    return cid


@bp.post("/scheduler/verify/send")
def scheduler_verify_send():
    """Body: {phone, first_name, last_name, form}. Texts the code. Answers {ok, sent: true, wait} or, when the text
    can't be sent, {ok, sent: false, token, error} (the patient may still book, as not verified)."""
    import phone_verify
    if not _phone_verify_on():
        return jsonify(error="Not available."), 404
    data = request.get_json(silent=True) or {}
    if _too_many("verify", 12, 3600):
        return jsonify(error="Too many codes asked for. Please call the clinic to book."), 429
    if _not_set_up():
        return jsonify(error=NOT_SET_UP), 503
    _use_form(str(data.get("form") or "") or None)
    phone = _norm_phone(_clean(data.get("phone"), 25))
    if not phone:
        return jsonify(error="Please enter exactly 11 digits for the cell phone number, e.g. 1 (416) 555-0123."), 400
    try:
        code = phone_verify.new_code(phone)
    except phone_verify.TooSoon as e:
        return jsonify(error=f"Please wait {e.wait} seconds before asking for another code.", wait=e.wait), 429
    except phone_verify.TooMany:
        return jsonify(error="Too many codes for this number. Please wait a while, or call the clinic."), 429
    name = _clinic_display_name() or str((_cfg("SCHEDULER_CLINIC", {}) or {}).get("name") or "").strip()
    text = f"{name + ': y' if name else 'Y'}our code is {code}. It expires in 10 minutes."
    try:
        _, ghl = _clients()
        cid = _texting_contact(ghl, phone, _clean(data.get("first_name"), 60), _clean(data.get("last_name"), 60))
        ghl.send_sms(cid, text)
    except Exception as e:   # no texting number in GHL, a carrier block, GHL down...: the patient isn't stuck
        phone_verify.forget(phone)
        log(f"Scheduler: couldn't text the code ({str(e)[:160]}); the patient may book as not verified.")
        return jsonify(ok=True, sent=False, token=phone_verify.token(phone, False), error=NO_SMS)
    return jsonify(ok=True, sent=True, wait=phone_verify.RESEND_SECONDS)


@bp.post("/scheduler/verify/check")
def scheduler_verify_check():
    """Body: {phone, code}. Answers {ok, token} or {error} (400)."""
    import phone_verify
    if not _phone_verify_on():
        return jsonify(error="Not available."), 404
    data = request.get_json(silent=True) or {}
    if _too_many("verify-check", 40, 3600):
        return jsonify(error="Too many tries. Please call the clinic to book."), 429
    phone = _norm_phone(_clean(data.get("phone"), 25))
    res = phone_verify.check(phone, data.get("code")) if phone else "none"
    if res == "ok":
        return jsonify(ok=True, token=phone_verify.token(phone, True))
    msg = {"wrong": "That code isn't right. Please check the text and try again.",
           "expired": "That code has expired. Press Resend code for a new one.",
           "tries": "Too many wrong codes. Press Resend code for a new one."}.get(
        res, "Please press Verify to get a code first.")
    return jsonify(error=msg, result=res), 400


@bp.post("/scheduler/book")
def scheduler_book():
    data = request.get_json(silent=True) or {}
    if data.get("website"):   # hidden field only robots fill in: pretend it worked
        return jsonify(ok=True)
    if _too_many("book", 8, 3600):
        return jsonify(error="Too many attempts. Please call the clinic to book."), 429
    if _not_set_up():
        return jsonify(error=NOT_SET_UP), 503
    _use_form(str(data.get("form") or "") or None)
    t = _type(str(data.get("type", "")))
    if not t:
        return jsonify(error="Please choose an appointment type."), 400
    f, err = _validate(data)
    if err:
        return jsonify(error=err), 400
    f["ack_line"] = _ack_line(t, data)
    try:
        start = datetime.strptime(f"{data.get('date')} {data.get('time')}", "%Y-%m-%d %H:%M")
    except ValueError:
        return jsonify(error="Please choose a date and time."), 400
    minutes = t["minutes"]
    end = start + timedelta(minutes=minutes)
    now = _now()
    if start.date() > now.date() + timedelta(days=int(_cfg("SCHEDULER_WINDOW_DAYS", 60))):
        return jsonify(error="That time isn't available any more. Please pick another one.", taken=True), 409
    why = _not_offered(start, minutes, now, _busy(start.date(), start.date()))
    if why:
        return jsonify(error=why, taken=True), 409

    od, ghl = _clients()
    taken = jsonify(error="Sorry, that time was just booked. Please pick another one.", taken=True), 409
    with handlers.LOCK:   # one booking at a time, and not while the sync is changing the schedule
        cal = _free_calendar(_busy(start.date(), start.date(), fresh=True), start, end, t.get("op"), t["id"])
        if not cal:
            return taken
        info = {}
        contact_id = _contact(ghl, f, info=info)
        try:   # remembered for when the sync creates the patient in Open Dental
            contacts = handlers.load_contacts()
            contacts.setdefault(contact_id, {}).update(gender=f["gender"], typed=_typed_only(f, info))
            handlers.save_contacts(contacts)
        except Exception as e:
            log(f"Scheduler: couldn't remember the gender / phone: {e}")
        if _taken_now(cal, start, end):
            invalidate()
            return taken
        event_id = _create_appointment(ghl, cal, contact_id, start, end, t["name"], f, info)
        invalidate()
    if event_id and _enqueue and _into_pms():
        _enqueue("ghl_appt", event_id)   # the sync books it in Open Dental right away: before the note and the fields below
    lost = _lost(event_id, f, time.time() + ORYX_ANSWER_SECONDS)
    if lost:
        return jsonify(error=lost, taken=True), 409
    log(f"Scheduler: {f['first']} {f['last']} booked '{t['name']}' for {start:%Y-%m-%d %H:%M} (GHL booking {event_id}).")
    try:
        note = (f"Booked online: {t['name']} ({minutes} min) on {_when(start)}.\n"
                f"Gender: {f['gender']}.")
        note += _existing_line(f["existing"]) + _phone_line(f.get("phone_ok")) + f.get("ack_line", "")
        if info.get("dup_name"):
            note += (f"\nPLEASE CHECK: the phone / email given already belong to the contact {info['dup_name']}, so "
                     f"this patient has a contact of their own: {f['phone']} {f['email']}")
        if f["notes"]:
            note += f"\nPatient's note: {f['notes']}"
        ghl.add_contact_note(contact_id, note)
    except Exception as e:
        log(f"Scheduler: couldn't save the patient's note: {e}")
    _write_booking_fields(ghl, contact_id, f, t["name"], start, info,   # (Dec 11) for the clinic's GHL workflow email
                          cal_id=cal.get("ghl_calendar_id"))
    if info.get("dup_name"):
        log(f"Scheduler: {f['first']} {f['last']} gave contact details that belong to {info['dup_name']} -> booked as "
            f"their own contact and flagged for the front desk.")
    if event_id:
        _card_for_booking(ghl, contact_id, f, start, t["name"], event_id)
    ids, wf = _ghl_ids(f, info), _workflow_clinic()
    try:
        import clinic_notify
        clinic_notify.send_in_background([{"name": f"{f['first']} {f['last']}".strip(), "type": t["name"],
                                           "minutes": minutes, "when": _when(start), "phone": f["phone"],
                                           "email": f["email"], "dob": f["dob"], "gender": f["gender"],
                                           "notes": f["notes"], "shares": "",
                                           "shared_with": info.get("dup_name", "")}], email=not wf)
    except ImportError:
        pass   # clinic_notify.py isn't installed: no alert, the booking is unaffected
    except Exception as e:
        log(f"Scheduler: couldn't send the clinic alert: {e}")
    if event_id:   # the calendar's BCC addresses get a hidden copy (booking_bcc.py, Dec 4)
        if wf and not any(ids.values()):   # (Dec 16) the workflow, never the server
            _start_workflow(ghl, contact_id, _display_name(f))
        _bcc_note(cal, _display_name(f), t["name"], _when(start), phone=f["phone"], email=f["email"],
                  new={"no": "Yes", "yes": "No"}.get(f.get("existing") or "", ""), message=f.get("notes") or "",
                  belongs=_belongs(info))
    if event_id:   # booked with someone else's email: that address gets the confirmation (Dec 4)
        _family_in_background([{"email": f["email"], "kept": info.get("email_kept", True), "contact": contact_id,
                                "owner": info.get("email_owner"), "name": f"{f['first']} {f['last']}".strip(),
                                "type": t["name"], "when": _when(start), "cal": cal["ghl_calendar_id"],
                                "first": _display_name(dict(f, last="")), "block": _appt_block(f, t["name"], start)}])
    extra = {"belongs": _belongs(info)} if _belongs(info) else {}
    return jsonify(ok=True, when=_when(start), type=t["name"], ghl=ids, **extra)


@bp.post("/scheduler/book_many")
def scheduler_book_many():
    """Books one or more patients (a family, say) in one go. Either every time can be given a chair or nothing
    is booked. Body: {"appointments": [{type, date, time, first_name, last_name, birth_date, phone, email,
    gender, notes}, ...]}. Answers {"ok", "appointments": [{name, type, when, ok, error}]}."""
    data = request.get_json(silent=True) or {}
    if data.get("website"):   # hidden field only robots fill in: pretend it worked
        return jsonify(ok=True)
    if _too_many("book", 8, 3600):
        return jsonify(error="Too many attempts. Please call the clinic to book."), 429
    if _not_set_up():
        return jsonify(error=NOT_SET_UP), 503
    _use_form(str(data.get("form") or "") or None)
    items = data.get("appointments")
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_PATIENTS:
        return jsonify(error=f"Please choose between 1 and {MAX_PATIENTS} appointments."), 400
    now = _now()
    parsed = []
    for i, it in enumerate(items):
        it = it if isinstance(it, dict) else {}
        t = _type(str(it.get("type", "")))
        if not t:
            return jsonify(error="Please choose an appointment type.", index=i), 400
        f, err = _validate(it)
        if err:
            return jsonify(error=err, index=i), 400
        f["ack_line"] = _ack_line(t, it)
        try:
            start = datetime.strptime(f"{it.get('date')} {it.get('time')}", "%Y-%m-%d %H:%M")
        except ValueError:
            return jsonify(error="Please choose a date and time.", index=i), 400
        end = start + timedelta(minutes=t["minutes"])
        if start.date() > now.date() + timedelta(days=int(_cfg("SCHEDULER_WINDOW_DAYS", 60))):
            return jsonify(error="That time isn't available any more. Please pick another one.", taken=True, index=i), 409
        parsed.append((t, f, start, end))
    for i, (t, f, start, end) in enumerate(parsed):
        seen = {k: list(v) for k, v in _busy(start.date(), start.date()).items()}
        seen["(same visit)"] = [(p[2], p[3]) for j, p in enumerate(parsed) if j != i]   # the times the page held
        why = _not_offered(start, t["minutes"], now, seen)
        if why:
            return jsonify(error=why, taken=True, index=i), 409

    od, ghl = _clients()
    results, booked, family, owners = [], [], [], {}   # family / owners: the confirmation for a shared email (Dec 4)
    wf = _workflow_clinic()   # (Dec 11) the clinic's GHL workflow sends its booking emails
    to_start = []   # (Dec 16) contacts the server puts into the booking-email workflow
    after = []   # (Dec 23) the notes, contact fields and cards: once the sync may go on (it waits for the lock)
    into, bcc = [], []   # (Dec 31) each booking, to hear whether Oryx took it; the BCC notes: only for those that stand
    lead, groups, done, gcals = {}, {}, {}, {}   # (Dec 11; Dec 17: each email's calendars) who is in whose family email; each booked patient's contact
    with handlers.LOCK:   # one booking at a time, and not while the sync is changing the schedule
        busy = {k: list(v) for k, v in _busy(min(p[2].date() for p in parsed), max(p[2].date() for p in parsed),
                                              fresh=True).items()}
        cals = []
        for i, (t, f, start, end) in enumerate(parsed):   # every patient needs a free chair, or nothing is booked
            cal = _free_calendar(busy, start, end, t.get("op"), t["id"])
            if not cal:
                return jsonify(error="Sorry, that time was just booked. Please pick another one.", taken=True, index=i), 409
            busy[cal["ghl_calendar_id"]].append((start, end))
            cals.append(cal)
        for i, ((t, f, start, end), cal) in enumerate(zip(parsed, cals)):
            row = {"name": f"{f['first']} {f['last']}".strip(), "type": t["name"], "when": _when(start), "ok": False}
            try:
                earlier = [p[1] for p in parsed[:i]]
                # a family member who gives the same phone / email as someone booked just before gets a contact
                # of their own (without those details) instead of overwriting the other person's contact
                shares = next((e for e in earlier if (e["phone"] == f["phone"] or e["email"] == f["email"])
                               and (e["first"].lower(), e["last"].lower()) != (f["first"].lower(), f["last"].lower())), None)
                info = {}
                contact_id = _contact(ghl, f, shares=shares, info=info)
                if shares is not None:   # (Dec 16) the visit's patient whose details these are: their contact
                    k_ = next((k for k in range(i) if parsed[k][1] is shares), None)
                    owner_cid = (done.get(k_) or {}).get("contact")
                    for kind in ("email", "phone"):
                        if owner_cid and shares[kind] and shares[kind] == f[kind]:
                            info.setdefault("foreign_ids", {}).setdefault(kind, owner_cid)
                if info.get("email_kept"):   # (Dec 4) whose contact has each email given in this visit
                    owners.setdefault(f["email"], contact_id)
                elif info.get("email_owner"):
                    owners.setdefault(f["email"], info["email_owner"])
                try:   # remembered for when the sync creates the patient in Open Dental
                    contacts = handlers.load_contacts()
                    contacts.setdefault(contact_id, {}).update(gender=f["gender"], typed=_typed_only(f, info))
                    handlers.save_contacts(contacts)
                except Exception as e:
                    log(f"Scheduler: couldn't remember the gender / phone: {e}")
                if _taken_now(cal, start, end):
                    if not any(r["ok"] for r in results):   # nothing is booked yet: back to the times
                        invalidate()
                        return jsonify(error="Sorry, that time was just booked. Please pick another one.", taken=True, index=i), 409
                    row["error"] = "Sorry, that time was just booked. Please book this one again, or call us."
                    results.append(row)
                    continue
                event_id = _create_appointment(ghl, cal, contact_id, start, end, t["name"], f, info)
                if event_id and _enqueue and _into_pms():
                    _enqueue("ghl_appt", event_id)   # the sync books it in Open Dental as soon as the lock is free
                row["ok"], row["ghl"] = True, _ghl_ids(f, info)
                # (Dec 11, Patrice) one email for the family: a patient without a phone / email of their own (a kid
                # sharing their mother's) goes in the email of the patient of this visit whose details they share
                j = None
                if wf and not any(row["ghl"].values()) and shares is not None:
                    j = next((k for k in range(i) if parsed[k][1] is shares), None)
                    while j in lead:
                        j = lead[j]
                    if j not in done or not any(done[j]["ids"].values()):
                        j = None
                if j is not None:
                    lead[i] = j
                    groups[j].append((f, t["name"], start))
                    gcals[j].append(cal["ghl_calendar_id"])
                else:
                    groups[i] = [(f, t["name"], start)]
                    gcals[i] = [cal["ghl_calendar_id"]]
                done[i] = {"contact": contact_id, "ids": row["ghl"], "kept": info.get("email_kept", True)}
                if wf and not any(row["ghl"].values()) and j is None:   # (Dec 16) after the fields: below
                    to_start.append((i, (contact_id, _display_name(f))))
                bcc.append((i, ((cal, _display_name(f), t["name"], row["when"]), dict(
                    phone=f["phone"], email=f["email"], new={"no": "Yes", "yes": "No"}.get(f.get("existing") or "", ""),
                    message=f.get("notes") or "", belongs=_belongs(info)))))
                if _belongs(info) and (any(row["ghl"].values()) or j is None):
                    row["belongs"] = _belongs(info)   # (Dec 12) on their GHL form
                family.append((i, {"email": f["email"], "kept": info.get("email_kept", True), "contact": contact_id,
                               "owner": info.get("email_owner"), "name": row["name"], "type": t["name"],
                               "when": row["when"], "cal": cal["ghl_calendar_id"],
                               "covered": j is not None and done[j]["kept"],
                               "first": _display_name(dict(f, last="")), "block": _appt_block(f, t["name"], start)}))
                booked.append((i, {"name": row["name"], "type": t["name"], "minutes": t["minutes"], "when": row["when"],
                               "phone": f["phone"], "email": f["email"], "dob": f["dob"], "gender": f["gender"],
                               "notes": f["notes"],
                               "shares": f"{shares['first']} {shares['last']}" if shares else "",
                               "shared_with": info.get("dup_name", "")}))
                if info.get("dup_name"):
                    log(f"Scheduler: {row['name']} gave contact details that belong to {info['dup_name']} -> booked "
                        f"as their own contact and flagged for the front desk.")
                log(f"Scheduler: {f['first']} {f['last']} booked '{t['name']}' for {start:%Y-%m-%d %H:%M} (GHL booking {event_id}).")
                after.append((i, (contact_id, t, f, start, cal, event_id, info, shares)))
                into.append((i, event_id, f))
            except Exception as e:
                log(f"Scheduler: couldn't book {row['name']}: {e}")
                row["error"] = "We couldn't book this one. Please call us."
            results.append(row)
        invalidate()
    until, lost = time.time() + ORYX_ANSWER_SECONDS, {}
    for i, event_id, f in into:   # (Dec 31) does Oryx have them? The lock is free now, so the sync can put them there
        why = _lost(event_id, f, until)
        if why:
            lost[i] = why
    if lost and not any(r["ok"] and i not in lost for i, r in enumerate(results)):   # nothing is booked: back to the times
        i = min(lost)
        return jsonify(error=lost[i], taken=True, index=i), 409
    for i, why in lost.items():
        results[i].update(ok=False, error="Sorry, that time was just booked. Please book this one again, or call us." if why == JUST_BOOKED else why)
        for k in ("ghl", "belongs"):
            results[i].pop(k, None)
        for k in list(groups):   # not in anybody's email; the others of its family stay
            groups[k] = [x for x in groups[k] if x[0] is not parsed[i][1]]
    after, booked, family, to_start, bcc = ([x for i, x in rows if i not in lost] for rows in (after, booked, family, to_start, bcc))
    for args_, more_ in bcc:
        _bcc_note(*args_, **more_)
    for one in after:
        try:
            _after_booking(ghl, *one)
        except Exception as e:                        # the booking stands
            log(f"Scheduler: couldn't finish a booking's note, fields or card in GHL ({e.__class__.__name__}: {str(e)[:120]})")
    for k, items in groups.items():   # the family's email: every appointment of it, on the one contact
        if len(items) > 1 and k in done:
            _write_fields(ghl, done[k]["contact"], dict(_family_fields(items), **_alert_fields(gcals.get(k, []))))
            results[k]["also"] = [_display_name(f) for f, _ty, _st in items[1:]]   # (Dec 12) in their GHL form
    for cid_, name_ in to_start:   # (Dec 16) their Booking fields are written by now
        _start_workflow(ghl, cid_, name_)
    for r in family:   # booked with an email another patient of the visit (or another contact) has: theirs gets it
        r["owner"] = r["owner"] or owners.get(r["email"])
    _family_in_background(family)
    if booked:   # the clinic hears about it at once (email / webhook); never holds up or breaks the booking
        try:
            import clinic_notify
            clinic_notify.send_in_background(booked, email=not wf)
        except ImportError:
            pass   # clinic_notify.py isn't installed: no alert, the booking is unaffected
        except Exception as e:
            log(f"Scheduler: couldn't send the clinic alert: {e}")
    if not any(r["ok"] for r in results):
        return jsonify(error="We couldn't complete your booking. Please try again, or call us.", appointments=results), 502
    return jsonify(ok=True, appointments=results)


def _after_booking(ghl, contact_id, t, f, start, cal, event_id, info, shares):
    """What a booking of a visit still needs in GHL: the note, the contact's booking fields and, without a practice system,
    the card. Nothing Open Dental waits for (Dec 23: it used to, for all of these)."""
    try:
        note = (f"Booked online: {t['name']} ({t['minutes']} min) on {_when(start)}.\n"
                f"Gender: {f['gender']}.")
        note += _existing_line(f["existing"]) + _phone_line(f.get("phone_ok")) + f.get("ack_line", "")
        if shares:
            note += (f"\nBooked in the same visit as {shares['first']} {shares['last']}; shares their contact "
                     f"details: {f['phone']} {f['email']}")
        if info.get("dup_name"):
            note += (f"\nPLEASE CHECK: the phone / email given already belong to the contact "
                     f"{info['dup_name']}, so this patient has a contact of their own: {f['phone']} {f['email']}")
        if f["notes"]:
            note += f"\nPatient's note: {f['notes']}"
        ghl.add_contact_note(contact_id, note)
    except Exception as e:
        log(f"Scheduler: couldn't save the patient's note: {e}")
    _write_booking_fields(ghl, contact_id, f, t["name"], start, info,   # (Dec 11) for the GHL workflow email
                          cal_id=cal["ghl_calendar_id"])
    if event_id:
        _card_for_booking(ghl, contact_id, f, start, t["name"], event_id)


def _card_for_booking(ghl, contact_id, f, start=None, type_name="", event_id=""):
    """A booking-only clinic (no practice system): the booking's card in Appointment Booked, and the booking on the
    dashboard's Bookings list (booking_card.py). The other clinics get theirs from the sync, as before."""
    if _caps().has_pms:
        return None
    import booking_card
    name = f"{f.get('first', '')} {f.get('last', '')}".strip()
    if start is not None:
        booking_card.record(start, type_name, name, (_cur_form() or {}).get("name", ""), event_id)
    return booking_card.ensure_card(ghl, contact_id, name)


def _create_appointment(ghl, cal, contact_id, start, end, title, f, info=None):
    """The booking in GHL, with the phone and email typed on the form as its description (Dec 4: the team's booking
    email shows them even when the contact couldn't get them). A client without 'description': booked without it."""
    kw = dict(user_id=cal.get("ghl_user_id"), notify=_cfg("SCHEDULER_NOTIFY", True))
    args = (cal["ghl_calendar_id"], contact_id, cs._iso(start), cs._iso(end), title)
    try:
        names = (info or {}).get("foreign_names") or {}   # (Dec 12) whose they are, when someone else's
        ph, em = (f"{v} (belongs to {names[k]})" if v and names.get(k) else v
                  for k, v in (("phone", f["phone"]), ("email", f["email"])))
        return ghl.create_calendar_appointment(*args, description=f"Phone: {ph}<br>\nEmail: {em}", **kw)   # <br>: a new line in GHL's email
    except TypeError:
        return ghl.create_calendar_appointment(*args, **kw)


def _bcc_note(cal, name, type_name, when, phone="", email="", server=False, new="", message="", belongs=""):
    """A note for this booking's email (booking_bcc.py: the front door sends it, then deletes the note). Dec 7: with
    the phone and email, for the one email To / CC / BCC that has GHL's details. Dec 11, server: a workflow clinic's
    booking its workflow won't email about (no form went to GHL): the front door sends this one. Never raises."""
    try:
        import booking_bcc
        booking_bcc.queue({"cal": cal.get("ghl_calendar_id"), "cal_name": cal.get("name") or "", "name": name,
                           "type": type_name, "when": when, "phone": phone, "email": email,
                           "server": "1" if server else "", "new": new, "message": message,
                           "belongs": belongs})
    except Exception as e:
        log(f"Scheduler: couldn't leave the BCC note ({e.__class__.__name__})")


def _family_in_background(rows):
    """_send_family_emails without holding up the patient's answer (a thread)."""
    if any(not r.get("kept") and r.get("email") for r in rows):
        threading.Thread(target=_send_family_emails, args=(rows,), daemon=True).start()


def _send_family_emails(rows):
    """(Dec 4) A patient booked with an email another contact has gets a contact WITHOUT it (never on the other
    person's chart), so GHL's own "Appointment confirmed" email can't reach them: that address gets it from here,
    through the clinic's GHL (it shows in that contact's conversation). One email per contact for the visit; only
    for calendars whose own "Email the patient" is on in GHL. Best effort: any failure is logged, nothing else."""
    try:   # (Dec 16, Patrice) still sent at a workflow clinic: the workflow can only email the contact's own address
        _od, ghl = _clients()
        on, by_owner, wf = {}, {}, _workflow_clinic()
        for r in rows:
            if r.get("kept") or not r.get("email"):
                continue   # their own contact has the email: GHL's own email reaches them
            if r.get("covered"):
                continue   # (Dec 11) in the family's one workflow email, to the address it was booked with
            try:   # (Dec 4) the contact the booking landed on, as GHL has it: saving can reuse the same person's
                # existing contact (found by phone), which may have an email: then GHL's own email reaches it
                if ((ghl.get_contact(r["contact"]) or {}).get("contact") or {}).get("email"):
                    continue
            except Exception as e:
                log(f"Scheduler: couldn't read the patient's contact ({str(e)[:150]}): no confirmation sent for it, "
                    f"so it can't be a second one")
                continue
            if r["cal"] not in on and wf:   # (Dec 11) the workflow's email can't reach a contact without one
                on[r["cal"]] = True
            if r["cal"] not in on:
                try:
                    on[r["cal"]] = bool(ghl.patient_email_on(r["cal"]))
                except Exception as e:
                    log(f"Scheduler: couldn't read whether calendar {r['cal']} emails the patient ({str(e)[:150]}): "
                        f"no confirmation sent for it")
                    on[r["cal"]] = False
            if not on[r["cal"]]:
                continue
            owner = r.get("owner") or (_lookup_contact(ghl, email=r["email"]) or {}).get("id")
            if owner:
                by_owner.setdefault(owner, []).append(r)
        for owner, items in by_owner.items():
            subject, body = _family_message(items)
            try:
                ghl.send_email(owner, subject, body)
                log(f"Scheduler: emailed the confirmation of {len(items)} appointment(s) booked with an email "
                    f"another contact has.")
            except Exception as e:
                log(f"Scheduler: couldn't email that confirmation ({str(e)[:200]}). If GHL says the token isn't "
                    f"authorized for this scope: connect GHL again (the clinic's Setup page).")
    except Exception as e:
        log(f"Scheduler: the confirmation for a shared email failed: {e}")


def _family_message(items):
    """(subject, html) of that email, worded like the clinic's GHL workflow email to the patient (Dec 12, Patrice):
    "Hi <first name>", every appointment one under the other (_appt_block), no address or phone."""
    import html as _h
    clinic = _cfg("SCHEDULER_CLINIC", {}) or {}
    name = str(clinic.get("name") or "").strip() or _clinic_display_name()
    one = len(items) == 1
    subject = "We received your Appointment" + (f" - {name}" if name else "")   # (Dec 12, Patrice)
    first = (items[0].get("first") or "").strip()
    blocks = "<br><br>".join(i.get("block") or (f"<b>{_h.escape(i['name'])}</b><br>{_h.escape(i['type'])}<br>"
                                                f"{_h.escape(i['when'])}") for i in items)
    out = [f"<p>Hi {_h.escape(first)},</p>" if first else "<p>Hi,</p>",
           f"<p>Thank you for booking with {_h.escape(name) or 'us'}. Here are the details of your "
           f"{'appointment' if one else 'appointments'}:</p>",
           f"<p>{blocks}</p>",
           f"<p>See you soon,{'<br>' + _h.escape(name) if name else ''}</p>"]
    return subject, "".join(out)


def _clinic_display_name():
    """The clinic's name on the dashboard (booking-only clinics have no SCHEDULER_CLINIC name)."""
    try:
        import booking_bcc
        import ghl_auth
        cid = ghl_auth.clinic()
        n = booking_bcc.clinic_name(cid)
        return "" if n == cid else n
    except Exception:
        return ""


def _when(dt):
    return f"{dt:%A, %B} {dt.day}, {dt.year} at {dt.hour % 12 or 12}:{dt:%M} {dt:%p}"


class _Duplicate(Exception):
    """GHL refused to create the contact because one with the same phone / email already exists."""
    def __init__(self, meta):
        super().__init__("duplicate contact")
        self.meta = meta


def _duplicate_meta(err):
    """The 'meta' of GHL's "This location does not allow duplicated contacts." answer, or None."""
    try:
        body = err.response.json()
    except Exception:
        return None
    if isinstance(body, dict) and "duplicate" in str(body.get("message", "")).lower():
        return body.get("meta") or {}
    return None


def _lookup_contact(ghl, phone=None, email=None):
    """The GHL contact (a dict with id / firstName / lastName) that has this email or phone, or None."""
    fn = getattr(ghl, "find_contact_by_phone_or_email", None)
    if not fn:
        return None
    try:
        res = fn(phone=phone, email=email) or {}
    except Exception:
        return None
    return res.get("contact") or None


def _upsert(ghl, f, phone, email, tags):
    for extra in ({"dateOfBirth": f["dob"]}, None):   # some accounts refuse the birth date: save without it
        try:
            kw = {"extra": extra} if extra else {}
            return ghl.upsert_contact(f["first"], f["last"], phone, email, tags=tags, **kw)
        except TypeError:   # an old ghl_client.py without 'extra'
            if extra is None:
                raise
        except requests.HTTPError as e:
            meta = _duplicate_meta(e)
            if meta is not None:
                raise _Duplicate(meta)
            if extra is None:
                raise
    raise RuntimeError("couldn't save the contact")


def _made_for_code(ghl, cid, phone, f):
    """(Dec 15) The contact was made by the server only to text this number a code (the name typed then; the patient
    may change it before booking): it's renamed to the booking's name and used, once. False for any other contact."""
    import phone_verify
    if not phone_verify.claim(cid, phone):
        return False
    try:
        ghl.update_contact_name(cid, f["first"], f["last"])
        return True
    except Exception as e:
        log(f"Scheduler: couldn't rename the contact made for the code ({str(e)[:120]}).")
        return False


def _typed_only(f, info):
    """The phone / email typed on the form that the GHL contact couldn't get, because another contact has it (Dec 23: a new
    patient sharing a phone came into Open Dental without one). The sync gives them to the patient, then forgets them."""
    return {k: f[k] for k in ("phone", "email")
            if f.get(k) and (info.get(f"{k}_kept") is False or k in (info.get("foreign") or ()))}


def _contact(ghl, f, shares=None, info=None):
    """The GHL contact id for this patient. A phone / email that already belongs to ANOTHER person (a family
    member) never overwrites that person's contact: the patient gets a contact of their own, without them."""
    info = {} if info is None else info   # (Dec 4) also says whether the contact got the email, and whose it is
    tags = ["Online Booking"]
    phone, email = f["phone"], f["email"]
    if shares:   # same phone / email as another patient of this visit: only what they share is left out (Dec 4:
        # a family member with their own email keeps it, so GHL's own confirmation reaches them)
        owner = _display_name(shares)
        for kind in ("email", "phone"):   # (Dec 12) whose they are, for the GHL form / the clinic email
            if shares[kind] and shares[kind] == f[kind]:
                info.setdefault("foreign_names", {})[kind] = owner
        phone = "" if shares["phone"] == phone else phone
        email = "" if shares["email"] == email else email
        tags = tags + ["Shared contact details"]
    # Who already owns this email / phone? The same person (same first and last name) is the same contact.
    # Someone ELSE (a family member) must never be renamed or reused: that is how one patient's booking
    # ended up on another's chart.
    want = (f["first"].strip().lower(), f["last"].strip().lower())
    same_id, others, taken = None, {}, None
    for kind, val in (("email", email), ("phone", phone)):
        hit = _lookup_contact(ghl, **{kind: val}) if val else None
        if not hit:
            continue
        nm = (str(hit.get("firstName", "")).strip().lower(), str(hit.get("lastName", "")).strip().lower())
        if kind == "phone" and nm != want and hit.get("id") and _made_for_code(ghl, hit["id"], val, f):
            nm, taken = want, hit["id"]   # (Dec 15) made only to text this number a code: it's this patient's
        if nm == want:
            same_id = same_id or hit.get("id")
            if kind == "phone" and hit.get("id") and not taken:
                # (Dec 22) booked under the very name the code was asked with: the contact is theirs from now on. Left
                # free, the next person booking with this phone took it over, and the first patient lost their contact
                import phone_verify
                phone_verify.claim(hit["id"], val)
        else:
            others[kind] = hit
            if hit.get("id"):   # (Dec 16) the owner's contact, linked in the workflow's clinic email
                info.setdefault("foreign_ids", {})[kind] = hit["id"]
            info.setdefault("foreign_names", {})[kind] = (
                f"{hit.get('firstName', '')} {hit.get('lastName', '')}".strip() or "another contact")
    info["foreign"] = set(others)   # (Dec 12) never handed to GHL's tracker as this patient's (_ghl_ids)
    if others and not same_id:
        hit = others.get("email") or others["phone"]
        info["dup_name"] = f"{hit.get('firstName', '')} {hit.get('lastName', '')}".strip() or "another contact"
        if "email" in others:
            info["email_owner"] = others["email"].get("id")   # who gets this patient's confirmation instead (Dec 4)
        # (Dec 12) BOTH when both are someone else's: the phone was kept when the email clashed too, and GHL's
        # tracker then filed the booking on that other contact (its workflow emailed without the details)
        phone, email = ("" if "phone" in others else phone), ("" if "email" in others else email)
        if "Shared contact details" not in tags:
            tags = tags + ["Shared contact details"]
    try:
        res = _upsert(ghl, f, phone, email, tags)
        info["email_kept"], info["phone_kept"] = bool(email), bool(phone)
    except _Duplicate as d:
        name = str(d.meta.get("contactName", "")).strip().lower()
        if taken and d.meta.get("contactId") == taken:   # (Dec 15) the contact made for the code, renamed just now
            info["email_kept"] = info["phone_kept"] = True   # (GHL may still show its old name for a moment)
            return taken
        if name == f"{f['first']} {f['last']}".strip().lower() and d.meta.get("contactId"):
            info["email_kept"] = info["phone_kept"] = True
            return d.meta["contactId"]   # the same person is already a contact: use it
        info["dup_name"] = d.meta.get("contactName") or "another contact"
        field = str(d.meta.get("matchingField", "")).lower()   # drop what clashed first, then both
        if field in ("email", "phone"):
            info.setdefault("foreign_names", {})[field] = info["dup_name"]
            if d.meta.get("contactId"):
                info.setdefault("foreign_ids", {})[field] = d.meta["contactId"]
        if field == "email" and d.meta.get("contactId"):
            info["email_owner"] = d.meta["contactId"]
        res = None
        for ph, em in (("" if field == "phone" else phone, "" if field in ("email",) else email), ("", "")):
            try:
                res = _upsert(ghl, f, ph, em, tags + ["Shared contact details"])
                info["email_kept"], info["phone_kept"] = bool(em), bool(ph)
                break
            except _Duplicate:
                continue
        if res is None:
            raise RuntimeError("couldn't save the contact")
    contact = res.get("contact") or res
    return contact.get("id")
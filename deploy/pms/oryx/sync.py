"""
Oryx -> GHL sync. (GHL -> Oryx, for now only the test patients' bookings: pms/oryx/bookings.py.)

Oryx is read through the clinic's own computer (Dec 30, pms/oryx/window.py: it remembers each day and says how often a day is
really asked); its API is switched off. An appointment without a patient blocks its time but has no card.

Oryx can't announce changes, so the server looks at it itself, often enough to feel instant:
  * every ORYX_POLL_SECONDS (default 2; which days are really read then: pms/oryx/window.py): the next ORYX_FAST_DAYS (default 14) days, where nearly every change happens,
  * every ORYX_FULL_SECONDS (default 60): the whole booking window (SCHEDULER_WINDOW_DAYS, default 60),
  * at once when /oryx (or /pms) is called, or when someone opens the online booking form.
What it does with what it reads:
  * a new or changed appointment  -> a "Busy (Open Dental)" slot (the label every blocked slot uses) on the matching
    GHL calendar (the same code as Open Dental), and the booking form refreshes its times,
  * an appointment that has gone  -> its slot is removed and the time is bookable again. Before removing anything
    the quick look turns into a full one, so an appointment moved to a later date is never mistaken for a deleted one,
  * past appointments are never touched (history stays as it is).
Every ORYX_PATIENT_SYNC_MINUTES the new patients are copied into GHL as contacts (tag "Oryx patient"), unless
ORYX_SYNC_PATIENTS is false (then only the busy blocks are copied).

With ORYX_PIPELINE on, every appointment also goes through the same pipeline code as Open Dental's (handlers.py):
  * booked                                -> the patient's card; a lead's card moves to Appointment Booked,
  * Arrived ... Ready For Checkout, or
    Checked out (complete or incomplete)  -> a new patient's card moves to Treatment Started, with the value of the
                                             appointment's procedures (after checkout: the completed ones),
  * removed after its start time          -> No Show (a new patient's first visit); removed before: cancelled,
  * existing patients get their card in the Existing Patient stage, cards never move backwards.
  What was already booked when the pipeline was switched on is followed only for patients who already have a card.
ORYX_BLOCKS = false switches the busy blocks off (and takes ours off the calendar).

Bookings made in GHL / on the website stay in GHL: the front desk enters them in Oryx by hand (except those in bookings.py).
"""

import re
import threading
import time
from datetime import datetime, timedelta

import calendar_sync as cs
import config
import pms_health
import handlers
from handlers import log, _load, _save
from pms.opendental import relay
from pms.oryx.client import ApiOff

STATE_FILE = "oryx_state.json"
_poll_lock = threading.Lock()     # the timer and an instant "Oryx told us" nudge never run together
_wake = threading.Event()         # set to make the loop look at Oryx right now
_want_full = threading.Event()    # ... and to make that look cover the whole window (an Oryx event, a form opened)
_last_full = [0.0]                # when the whole window was last read
NUDGE_FULL_MIN_SECONDS = 15       # nudges ask for a full look at most this often; in between, a quick one


def _state():
    s = _load(STATE_FILE)
    s.setdefault("apts", {})        # AptNum -> fingerprint
    s.setdefault("patients", {})    # Oryx patient id -> GHL contact id
    s.setdefault("patients_since", "")
    s.setdefault("prov", {})        # AptNum -> its provider-calendar keys ["p13-<AptNum>", ...]
    s.setdefault("pfp", {})         # AptNum -> pipeline fingerprint (when ORYX_PIPELINE is on)
    return s


def _fingerprint(a):
    """What decides the appointment's GHL blocks. Includes the calendar and chair name its chair maps to, so a change
    to CALENDAR_MAP (a calendar added, a catch-all, a renamed chair) redoes the appointments it affects: an appointment
    once skipped for having no calendar is never left out for good."""
    cal = cs.calendar_for_op(a.get("Op")) or {}
    return "|".join(str(a.get(k)) for k in ("AptDateTime", "Pattern", "Op", "AptStatus", "PatNum")) + \
        ("|" + ",".join(a.get("Providers") or []) if cs.provider_calendars() else "") + \
        f"|{cal.get('ghl_calendar_id', '-')}:{cal.get('name', '') if str(cal.get('op')) != cs.ANY_CHAIR else ''}"


class _ProviderView:
    """The Oryx client as seen by one provider's calendar: the appointment's chair is replaced by
    "provider:<id>", so the shared calendar code blocks that provider's GHL calendar. Keys look like "p13-134696"."""

    def __init__(self, oryx, prov):
        self._oryx, self._prov = oryx, str(prov)

    def get_appointment(self, key):
        a = dict(self._oryx.get_appointment(str(key).split("-", 1)[1]))
        a["Op"] = cs.PROVIDER_PREFIX + self._prov
        return a

    def __getattr__(self, name):
        return getattr(self._oryx, name)


def _provider_keys(st, key):
    return list(st.setdefault("prov", {}).get(key, []))


def _sync_providers(a, oryx, ghl, st):
    """Block the appointment on each of its providers' GHL calendars, and free the ones it no longer has."""
    key = str(a["AptNum"])
    with_cal = {str(c["provider"]) for c in cs.provider_calendars()}
    want = [f"p{p}-{key}" for p in (a.get("Providers") or []) if str(p) in with_cal]
    for old in _provider_keys(st, key):
        if old not in want:
            cs.od_block_deleted(old, ghl)
    for pk in want:
        cs.od_block_event(pk, _ProviderView(oryx, pk[1:].split("-", 1)[0]), ghl)
    if want:
        st["prov"][key] = want
    else:
        st["prov"].pop(key, None)


def _drop_providers(key, ghl, st):
    for old in _provider_keys(st, key):
        cs.od_block_deleted(old, ghl)
    st["prov"].pop(key, None)


def _phone(raw):
    d = re.sub(r"\D", "", str(raw or ""))
    if len(d) == 10:
        d = "1" + d
    return "+" + d if len(d) == 11 else None


def nudge():
    """Something changed in Oryx (or someone is looking): check right now, the WHOLE window (a change may be weeks
    ahead), instead of waiting for the next turn."""
    _want_full.set()
    _wake.set()


def poll_once(oryx, ghl, window_days=None):
    """One FULL look at Oryx (the whole booking window, or window_days). Returns how many appointments changed."""
    with _poll_lock:
        return _poll_once(oryx, ghl, window_days, full=True)


def poll_recent(oryx, ghl):
    """A QUICK look at the next ORYX_FAST_DAYS days. If something we know of in those days is missing, it may have
    been moved further out: a full look decides, so nothing is removed on a quick look alone."""
    with _poll_lock:
        return _poll_once(oryx, ghl, int(getattr(config, "ORYX_FAST_DAYS", 14)), full=False)


def _date_of(fp):
    return str(fp or "")[:10]   # a fingerprint starts with AptDateTime "YYYY-MM-DD HH:MM:SS"


def _pat_of(st, key):
    """The patient of an appointment, from its fingerprint (see _fingerprint and _pipe_fingerprint: the fifth part)."""
    parts = str(st["pfp"].get(key) or st["apts"].get(key) or "").split("|")
    return parts[4] if len(parts) > 4 and parts[4].isdigit() else None


def _blocks_on():
    return bool(getattr(config, "ORYX_BLOCKS", True))


def _pipeline_on():
    return bool(getattr(config, "ORYX_PIPELINE", False))


def _pipe_fingerprint(a):
    """What matters to the pipeline card: time, length, Oryx's own status (Confirmed, Arrived, Checked out ...),
    patient and procedures, and the pipeline / stage settings: when those are corrected, appointments whose card
    couldn't be moved before are done again."""
    stages = ",".join(str(getattr(config, n, "") or "") for n in (
        "GHL_PIPELINE_ID", "GHL_STAGE_ID_NEW_APPOINTMENT", "GHL_STAGE_ID_TREATMENT_STARTED",
        "GHL_STAGE_ID_EXISTING_PATIENT", "GHL_STAGE_ID_NO_SHOW"))
    return "|".join(str(a.get(k)) for k in ("AptDateTime", "Pattern", "OryxStatus", "AptStatus", "PatNum")) + \
        "|" + ",".join(a.get("ProcIds") or []) + "|" + stages


def _carded_contact(oryx, ghl, a):
    """The GHL contact of this appointment's patient IF they already have a card in the pipeline (a lead), found
    by email or phone with the same name. Nothing is created. None otherwise."""
    p = oryx.get_patient(a.get("PatNum")) or {}
    first, last = p.get("FName", ""), p.get("LName", "")
    for phone, email in ((None, p.get("Email")), (p.get("WirelessPhone") or p.get("HmPhone"), None)):
        if not (phone or email):
            continue
        try:
            found = ghl.find_contact_by_phone_or_email(phone=phone, email=email) or {}
        except Exception:
            continue
        c = found.get("contact") or found
        if not c.get("id") or not ghl._names_match(c, first, last):
            continue
        if ghl.search_opportunities_by_contact(c["id"], config.GHL_PIPELINE_ID):
            return c["id"]
    return None


def _patient_names(p):
    return str(p.get("FName") or p.get("first") or "").strip(), str(p.get("LName") or p.get("last") or "").strip()


def _known_contact(ghl, pid, first, last):
    """The contact the sync ALREADY has for this Oryx patient: linked by an appointment (contact_map.json) or made
    by the contacts import (oryx_contacts_done.json), if it still exists with this patient's name. None otherwise."""
    for find in (getattr(handlers, "_linked_contact", None), getattr(handlers, "_imported_contact", None)):
        cid = find(ghl, pid, first, last) if find else None
        if cid:
            return cid
    return None


def _lead_for(ghl, pid, first, last, phone, email):
    """A LEAD holding this patient's phone (else email) under a close name: the same person (a marketing win, the
    rule handlers.py uses). None otherwise."""
    if not (phone or email) or not hasattr(ghl, "lead_holding"):
        return None
    belongs = getattr(handlers, "_belongs_to_other", None)
    lead = ghl.lead_holding(phone, email, first, last, taken=(lambda c: belongs(c, pid)) if belongs else None)
    return lead.get("id") if lead else None


def _patient_sync_contact(oryx, ghl, a):
    """The contact the PATIENT sync (sync_new_patients) made for this appointment's patient, when nothing else finds
    it: a patient whose phone and email belong to another contact (a family member) got a contact WITHOUT them, so
    the appointment code, which looks by phone / email, made a second one (Gule Ishtiaq, Nov 19). Only used when
    the usual ways find nothing: the patient isn't linked yet, and no lead holds their phone / email (a lead stays
    the marketing win). None otherwise."""
    pid = str(a.get("PatNum") or "")
    cid = (_state().get("patients") or {}).get(pid)
    if not pid or not cid or cid == "done" or not hasattr(oryx, "get_patient") or not hasattr(ghl, "get_contact"):
        return None
    p = oryx.get_patient(pid) or {}
    first, last = _patient_names(p)
    if _known_contact(ghl, pid, first, last):
        return None                    # the usual way finds it
    phone, email = _phone(p.get("WirelessPhone") or p.get("HmPhone")), (str(p.get("Email") or "").strip().lower() or None)
    if _lead_for(ghl, pid, first, last, phone, email):
        return None                    # a lead: the usual way makes it the marketing win
    try:
        cur = ghl.get_contact(cid) or {}
    except Exception as e:
        r = getattr(e, "response", None)
        if r is not None and (r.status_code == 404 or (r.status_code == 400 and "not found" in (r.text or "").lower())):
            return None                # deleted / merged in GHL since
        raise                          # GHL didn't answer: this appointment is tried again on the next look
    if not isinstance(cur, dict) or not cur:
        return None
    if not ghl._names_match(cur, first, last):
        return None                    # carries another name now
    belongs = getattr(handlers, "_belongs_to_other", None)
    if belongs and belongs(cid, pid):
        return None                    # another patient's
    log(f"Oryx patient {pid}: using contact {cid}, made by the patient sync (no second contact).")
    return cid


_waiting = set()   # appointments whose patient isn't in Oryx's patient list yet (logged once)


def _pipeline_event(a, oryx, ghl, baseline):
    """The appointment was added or changed in Oryx: the shared pipeline code (the one Open Dental uses) links it to
    the patient's card and moves the card: Appointment Booked, Treatment Started with the value once the patient is
    in the clinic or checked out, No Show. An appointment that already existed when the pipeline was switched on is
    only followed if its patient already has a card (a lead), so switching on never floods the pipeline with
    cards for every booked patient."""
    key = str(a["AptNum"])
    if hasattr(oryx, "knows_patient") and not oryx.knows_patient(a.get("PatNum")):
        # a patient created minutes ago, not in Oryx's patient list yet: without their phone and email the card
        # could go to the wrong contact (or a duplicate), so this booking waits for the next look
        if key not in _waiting:
            _waiting.add(key)
            log(f"Oryx: appointment {key}'s patient isn't in Oryx's patient list yet; trying again shortly.")
        return "wait"
    _waiting.discard(key)
    if key in baseline and key not in handlers.load_map():
        cid = _carded_contact(oryx, ghl, a)
        if not cid:
            return "skipped"
        handlers.od_appointment_event(key, oryx, ghl, contact_id=cid)
        return "linked"
    cid = _patient_sync_contact(oryx, ghl, a)
    if cid:
        handlers.od_appointment_event(key, oryx, ghl, contact_id=cid)
    else:
        handlers.od_appointment_event(key, oryx, ghl)
    return "done"


def _pipeline_gone(key, fp, ghl):
    """The appointment disappeared from Oryx (cancelled, rescheduled, no show: Oryx's report leaves those out).
    After its start time it counts as a no-show (NOSHOW_IF_BROKEN_AFTER_START, on by default): a new patient's card
    goes to No Show. Then it leaves the card like an Open Dental deletion."""
    if str(key) not in handlers.load_map():
        return
    started = bool(_date_of(fp)) and str(fp)[:19] <= datetime.now(cs._tz()).strftime("%Y-%m-%d %H:%M:%S")
    if started and getattr(config, "NOSHOW_IF_BROKEN_AFTER_START", True):
        handlers._mark_no_show(str(key), ghl, "removed from Oryx after its start time (no show)")
    handlers.od_appointment_deleted(str(key), ghl, "removed from Oryx" + (" (no show)" if started else " (cancelled)"))


REVALUE_VERSION = 2   # bump to have every card with a checked-out visit valued again once (after a value-rule fix)


def _revalue_cards_once(oryx, ghl, st):
    """Once per REVALUE_VERSION: every card with a checked-out / arrived visit is valued again with the current rule
    (version 2: visits up to 60 days back, so ones from before the pipeline was switched on count too). A value is
    only ever raised here, never lowered."""
    if st.get("revalued") == REVALUE_VERSION:
        return 0
    done = 0
    with handlers.LOCK:
        m = handlers.load_map()
        opp_ids = sorted({e["opp_id"] for e in m.values() if e.get("arrived") and e.get("opp_id")})
        for oid in opp_ids:
            try:
                opp = ghl.get_opportunity(oid)
                cur = float(opp.get("monetaryValue") or 0)
                val = handlers._value_after_arrivals(m, oid, cur, od=oryx, opp=opp)
                if val is not None and val > cur:
                    ghl.update_opportunity(oid, monetary_value=val)
                    done += 1
                    log(f"Oryx: opportunity {oid} valued again: ${cur:.2f} -> ${val:.2f}.")
            except Exception as e:
                log(f"Oryx: couldn't value opportunity {oid} again ({str(e)[:150]}); its value is unchanged.")
        handlers.save_map(m)
    st["revalued"] = REVALUE_VERSION
    if opp_ids:
        log(f"Oryx: {len(opp_ids)} card(s) with a visit checked, {done} value(s) raised.")
    return done


def _remove_old_blocks(ghl, st, limit=50):
    """ORYX_BLOCKS was switched off: our busy blocks are taken off the GHL calendar (a few each look)."""
    done = 0
    for key in list(st["apts"])[:limit]:
        try:
            cs.od_block_deleted(key, ghl)
            _drop_providers(key, ghl, st)
            st["apts"].pop(key, None)
            done += 1
        except Exception as e:
            log(f"Oryx: couldn't remove the busy block of appointment {key}: {e}")
            break
    if done:
        log(f"Oryx: busy blocks are switched off (ORYX_BLOCKS = false): {done} removed from the GHL calendar"
            + (f", {len(st['apts'])} to go." if st["apts"] else "; all removed."))
    return done


def _poll_once(oryx, ghl, window_days=None, full=True):
    """One look at Oryx. Returns how many appointments changed (added, moved, removed)."""
    whole = int(getattr(config, "SCHEDULER_WINDOW_DAYS", 60))
    window = min(int(window_days or whole), whole) if not full else int(window_days or whole)
    today = datetime.now(cs._tz()).date()
    first, last = today.isoformat(), (today + timedelta(days=window)).isoformat()
    blocks, pipeline = _blocks_on(), _pipeline_on()
    # the pipeline also looks at yesterday: a patient checked out late in the evening still counts
    read_from = (today - timedelta(days=1)).isoformat() if pipeline else first
    # ask for one day more than we judge: whether Oryx's end date is included or not, every day up to `last` is in
    appts = oryx.get_appointments(date_start=read_from, date_end=(today + timedelta(days=window + 1)).isoformat())
    if full:
        _last_full[0] = time.time()
    st = _state()
    seen, changed = set(), 0
    known_here = [k for k, fp in st["apts"].items() if first <= _date_of(fp) <= last] if blocks else []
    pipe_known = [k for k, fp in st["pfp"].items() if read_from <= _date_of(fp) <= last] if pipeline else []

    if not appts and len(known_here) + len(pipe_known) >= 5:
        # Oryx answering "nothing at all" while we know of many appointments is far more likely a hiccup than the
        # whole schedule being cleared: don't wipe the GHL calendar (or the cards) on that.
        log("Oryx: the appointment list came back empty; keeping the current GHL slots and cards.")
        return 0

    if not blocks and st["apts"]:
        changed += _remove_old_blocks(ghl, st)

    if pipeline and "pipeline" not in st and full:
        # switched on just now: what is already booked is the baseline (followed only for patients with a card)
        st["pipeline"] = {"since": datetime.now(cs._tz()).strftime("%Y-%m-%d %H:%M:%S"),
                          "baseline": sorted({str(a["AptNum"]) for a in appts})}
        log(f"Oryx: pipeline switched on. {len(st['pipeline']['baseline'])} appointment(s) already booked are "
            f"followed only if the patient already has a card (a lead); every new booking from now on gets one.")
    pipe_ready = pipeline and "pipeline" in st
    baseline = set(st["pipeline"].get("baseline", [])) if pipe_ready else set()
    if pipe_ready and full and st.get("revalued") != REVALUE_VERSION:
        _revalue_cards_once(oryx, ghl, st)

    # nearest first: on a first run (hundreds of appointments) the coming days are in GHL within minutes
    for a in sorted(appts, key=lambda x: str(x.get("AptDateTime") or "")):
        key = str(a["AptNum"])
        seen.add(key)
        did = False
        fp = _fingerprint(a)
        if blocks and _date_of(a.get("AptDateTime")) >= first and st["apts"].get(key) != fp:
            try:
                cs.od_block_event(key, oryx, ghl)
                if cs.provider_calendars() or _provider_keys(st, key):
                    _sync_providers(a, oryx, ghl, st)
                st["apts"][key] = fp
                did = True
            except Exception as e:
                log(f"Oryx: couldn't update the GHL slot for appointment {key}: {e}")
        if pipe_ready and a.get("PatNum"):
            pfp = _pipe_fingerprint(a)
            if st["pfp"].get(key) != pfp:
                try:
                    if _pipeline_event(a, oryx, ghl, baseline) != "wait":
                        st["pfp"][key] = pfp
                        did = True
                except Exception as e:
                    log(f"Oryx: couldn't update the pipeline card for appointment {key}: {e}")
        if did:
            changed += 1
            if changed % 20 == 0:
                _save(STATE_FILE, st)   # progress kept: a restart in the middle of a long first run doesn't redo it
                if changed % 100 == 0:
                    log(f"Oryx: {changed} appointment(s) copied so far (up to {str(a.get('AptDateTime'))[:10]})...")

    gone = [k for k in known_here if k not in seen]
    pipe_gone = [k for k in pipe_known if k not in seen] if pipe_ready else []
    if (gone or pipe_gone) and not full:
        _save(STATE_FILE, st)   # keep what this quick look already copied
        return changed + _poll_once(oryx, ghl, None, full=True)
    if hasattr(oryx, "really_gone"):
        # the days were read at different moments: an appointment moved in between may be in none of them
        for key in sorted(set(gone) | set(pipe_gone)):
            try:
                pat = oryx.get_appointment(key).get("PatNum")
            except Exception:         # a server restart: only the notes know it
                pat = _pat_of(st, key)
            try:
                ok = oryx.really_gone(key, pat, read_from, last)
            except Exception as e:
                log(f"Oryx: couldn't check whether appointment {key} is really gone ({e}); nothing is removed yet.")
                ok = False
            if not ok:
                gone, pipe_gone = [k for k in gone if k != key], [k for k in pipe_gone if k != key]

    for key in gone:
        try:
            cs.od_block_deleted(key, ghl)
            _drop_providers(key, ghl, st)
            st["apts"].pop(key, None)
            changed += 1
        except Exception as e:
            log(f"Oryx: couldn't remove the GHL slot for appointment {key}: {e}")
    for key in pipe_gone:
        try:
            _pipeline_gone(key, st["pfp"].get(key), ghl)
            st["pfp"].pop(key, None)
            changed += 1
        except Exception as e:
            log(f"Oryx: couldn't update the pipeline card for removed appointment {key}: {e}")
    if full:
        # appointments now in the past: forget them (their GHL slots and cards are history and stay as they are)
        for key in [k for k, fp in st["apts"].items() if _date_of(fp) and _date_of(fp) < first]:
            st["apts"].pop(key, None)
            st.setdefault("prov", {}).pop(key, None)
        for key in [k for k, fp in st["pfp"].items() if _date_of(fp) and _date_of(fp) < read_from]:
            st["pfp"].pop(key, None)

    if pipe_ready and baseline and full:   # baseline appointments that are past or gone are no longer needed
        st["pipeline"]["baseline"] = sorted(k for k in baseline if k in seen)
    _save(STATE_FILE, st)
    if changed:
        try:
            import scheduler
            scheduler.invalidate()
        except Exception:
            pass
        log(f"Oryx: {changed} appointment change(s) copied to GHL.")
    return changed


def sync_new_patients(oryx, ghl):
    """New Oryx patients -> GHL contacts. Returns how many were added. A patient the sync already has a contact
    for (an appointment came first, or the contacts import made it) or whose phone / email a LEAD holds (the same
    person) gets no new contact: a patient whose phone and email belong to someone else has a contact WITHOUT them,
    which a search by phone / email can't find, so this used to make a second one (Gule Ishtiaq, Nov 19)."""
    st = _state()
    today = datetime.now(cs._tz()).date()
    since = st["patients_since"] or (today - timedelta(days=int(getattr(config, "ORYX_PATIENT_DAYS_BACK", 7)))).isoformat()
    rows = oryx.new_patients(since, today.isoformat())
    added = 0
    for p in rows:
        if p["id"] in st["patients"]:
            continue
        if not (p["first"] and p["last"]):
            continue
        phone, email = _phone(p.get("phone")), (str(p.get("email") or "").strip().lower() or None)
        if not (phone or email):
            continue
        try:
            pid = str(p["id"])
            have = _known_contact(ghl, pid, p["first"], p["last"]) or _lead_for(ghl, pid, p["first"], p["last"], phone, email)
            if have:
                st["patients"][p["id"]] = have
                log(f"Oryx: patient {pid} already has GHL contact {have}; no second contact.")
                continue
            res = ghl.upsert_contact(p["first"], p["last"], phone, email, tags=["Oryx patient"])
            cid = (res.get("contact") or res).get("id")
            st["patients"][p["id"]] = cid or "done"
            added += 1
        except Exception as e:
            log(f"Oryx: couldn't add patient {p['first']} {p['last']} to GHL: {e}")
    st["patients_since"] = today.isoformat()
    _save(STATE_FILE, st)
    if added:
        log(f"Oryx: {added} new patient(s) added to GHL as contacts.")
    return added


BACKOFF_STEPS = (30, 60, 120, 300, 600)   # seconds to wait after Oryx says "too many requests" / "unavailable"


def _backoff_seconds(error, failures):
    """How long to wait after a failed look. Oryx saying 429 (too many requests) or 502/503/504 (busy, down):
    slow down step by step (or as long as its Retry-After says), so we never keep hitting it. Other errors: None
    (the normal pace)."""
    if isinstance(error, ApiOff):
        return 3600               # nothing to try: the clinic's computer has no Profound program yet
    if relay.ORYX_URL in str(getattr(getattr(error, "request", None), "url", "")):
        return 15                 # the clinic's computer is off, or Oryx is signed out there: soon again, asking costs nothing
    resp = getattr(error, "response", None)
    code = getattr(resp, "status_code", None)
    if code not in (403, 429, 502, 503, 504):   # 403 even after a fresh sign-in (Dec 5): refused; don't hammer it
        return None
    try:
        retry_after = int(float((getattr(resp, "headers", None) or {}).get("Retry-After") or 0))
    except (TypeError, ValueError):
        retry_after = 0
    step = BACKOFF_STEPS[min(max(failures, 1), len(BACKOFF_STEPS)) - 1]
    return min(max(step, retry_after), 3600)


def _pace():
    """(seconds between two quick looks, between two looks at the whole window)."""
    return max(2, int(getattr(config, "ORYX_POLL_SECONDS", 2))), max(30, int(getattr(config, "ORYX_FULL_SECONDS", 60)))


def run_forever(oryx, ghl, stop=None):
    """The Oryx loop (one per clinic process). `stop`: an optional threading.Event that ends it (used by tests)."""
    every, full_every = _pace()
    patient_every = max(1, int(getattr(config, "ORYX_PATIENT_SYNC_MINUTES", 15))) * 60
    last_patients = 0.0
    _last_full[0] = 0.0
    failures = 0
    while not (stop is not None and stop.is_set()):
        wait = every
        try:
            since_full = time.time() - _last_full[0]
            asked = _want_full.is_set() and since_full >= NUDGE_FULL_MIN_SECONDS
            if since_full >= full_every or asked:
                _want_full.clear()
                poll_once(oryx, ghl)            # the whole window (at start, every few minutes, and on a nudge)
            else:
                poll_recent(oryx, ghl)          # the next few days, every few seconds
            if time.time() - last_patients >= patient_every and getattr(config, "ORYX_SYNC_PATIENTS", True):
                sync_new_patients(oryx, ghl)    # off with CFG_ORYX_SYNC_PATIENTS=false (busy blocks only)
                last_patients = time.time()
            if failures:
                log("Oryx answers normally again; back to checking every few seconds.")
            failures = 0
            pms_health.ok()
        except Exception as e:
            pms_health.failed()   # for the server's alert email (Dec 4): Oryx down a while
            pause = _backoff_seconds(e, failures + 1)
            if pause:
                failures += 1
                wait = pause
                why = ("Oryx refuses us even after a fresh sign-in (password changed or access removed?)"
                       if getattr(getattr(e, "response", None), "status_code", None) == 403
                       else "Oryx is busy or limiting us")
                if pause == 15 or isinstance(e, ApiOff):
                    if failures == 1 or failures % 40 == 0:       # said once, then every 10 minutes
                        log(f"{e} (trying again by itself)")
                else:
                    log(f"Oryx: check failed ({e}). {why}: waiting {pause} s before the next look.")
            else:
                log(f"Oryx: check failed: {e}")
        if wait > every:
            stop_wait = stop.wait if stop is not None else time.sleep
            stop_wait(wait)   # a back-off isn't cut short by nudges
        else:
            _wake.wait(wait)  # a nudge cuts the wait short: the change is copied immediately
        _wake.clear()


def start(ghl):
    """Called (through pms.start) by webhook_server when the clinic's PMS is Oryx."""
    from pms.oryx.client import get_client
    oryx = get_client()   # the same client (one login) as the booking form
    t = threading.Thread(target=run_forever, args=(oryx, ghl), name="oryx-sync", daemon=True)
    t.start()
    log(f"Oryx sync started: the next {int(getattr(config, 'ORYX_FAST_DAYS', 14))} days every "
        f"{_pace()[0]} s, the whole window every "
        f"{_pace()[1]} s, and at once when Oryx or the booking form "
        f"nudges it.")
    return oryx

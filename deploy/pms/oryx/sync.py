"""
Oryx -> GHL sync (one way: Oryx can only be read).

Oryx can't announce changes, so the server looks at it itself, often enough to feel instant:
  * every ORYX_POLL_SECONDS (default 5): the next ORYX_FAST_DAYS (default 14) days, where nearly every change happens,
  * every ORYX_FULL_SECONDS (default 300): the whole booking window (SCHEDULER_WINDOW_DAYS, default 60),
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

Bookings made in GHL / on the website stay in GHL: the front desk enters them in Oryx by hand.
"""

import re
import threading
import time
from datetime import datetime, timedelta

import calendar_sync as cs
import config
import handlers
from handlers import log, _load, _save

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


_waiting = set()   # appointments whose patient isn't in Oryx's patient list yet (logged once)


def _existing_rule(oryx, ghl, key):
    """CFG_EXISTING_IF_PATIENT_BEFORE_CARD (default on): a patient whose Oryx record is older than their GHL card was
    already the clinic's patient (e.g. came back by filling in the website form): an existing patient, not a lead
    the marketing brought. Applied to the card this appointment is linked to."""
    if not getattr(config, "EXISTING_IF_PATIENT_BEFORE_CARD", True) or not hasattr(oryx, "patient_before"):
        return False
    e = handlers.load_map().get(str(key))
    if not e or not e.get("contact_id") or not e.get("opp_id"):
        return False
    if (handlers.load_contacts().get(e["contact_id"]) or {}).get("existing_rule"):
        return False   # already done
    try:
        opp = ghl.get_opportunity(e["opp_id"])
    except Exception:
        return False
    if not oryx.patient_before(e.get("pat_num"), opp.get("createdAt") or opp.get("dateAdded")):
        return False
    return handlers.make_existing(ghl, e["contact_id"], opp, "their Oryx record is older than their card "
                                                              "(already a patient of the clinic)")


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
    _existing_rule(oryx, ghl, key)            # already linked: decided before the card can move
    if key in baseline and key not in handlers.load_map():
        cid = _carded_contact(oryx, ghl, a)
        if not cid:
            return "skipped"
        handlers.od_appointment_event(key, oryx, ghl, contact_id=cid)
        _existing_rule(oryx, ghl, key)
        return "linked"
    handlers.od_appointment_event(key, oryx, ghl)
    _existing_rule(oryx, ghl, key)            # just linked: decided right away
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


REVALUE_VERSION = 5   # bump to have every card with a checked-out visit valued again once (after a value-rule fix)


def _revalue_cards_once(oryx, ghl, st):
    """Once per REVALUE_VERSION: every card with a checked-out / arrived visit is valued again with the current rule
    (version 2: visits up to 60 days back, so ones from before the pipeline was switched on count too; version 3:
    with VALUE_PATIENTS "all", existing patients' cards too). A value is
    only ever raised here, never lowered."""
    if st.get("revalued") == REVALUE_VERSION:
        return 0
    done = 0
    with handlers.LOCK:
        m = handlers.load_map()
        opp_ids = sorted({e["opp_id"] for e in m.values() if e.get("opp_id")})
        for oid in opp_ids:
            try:
                key = next((k for k, e in m.items() if e.get("opp_id") == oid), None)
                if key and _existing_rule(oryx, ghl, key):
                    m = handlers.load_map()   # version 5: existing patients found by the Oryx record rule
                opp = ghl.get_opportunity(oid)
                cur = float(opp.get("monetaryValue") or 0)
                val = handlers._value_after_arrivals(m, oid, cur, od=oryx, opp=opp)
                raise_to = val if (val is not None and val > cur) else None
                # version 4: a NEW patient (lead) whose card has a checked-out visit since it was made was seen:
                # the card moves forward to Treatment Started (never backwards; existing patients keep their stage)
                cid = next((e.get("contact_id") for e in m.values() if e.get("opp_id") == oid and e.get("contact_id")), None)
                seen = (handlers._arrived_total_from_od(oryx, m, oid, opp) or 0) > 0
                moved = False
                if seen and cid and handlers.contact_status(ghl, cid) == "new" and config.GHL_STAGE_ID_TREATMENT_STARTED:
                    moved = handlers.move_forward(ghl, opp, config.GHL_STAGE_ID_TREATMENT_STARTED, monetary_value=raise_to)
                elif raise_to is not None:
                    ghl.update_opportunity(oid, monetary_value=raise_to)
                if raise_to is not None or moved:
                    done += 1
                    log(f"Oryx: opportunity {oid} valued again: ${cur:.2f} -> ${(raise_to if raise_to is not None else cur):.2f}"
                        + (" and moved to Treatment Started (a visit since the card was made)." if moved else "."))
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
        if pipe_ready:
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
    """New Oryx patients -> GHL contacts. Returns how many were added."""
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
    resp = getattr(error, "response", None)
    code = getattr(resp, "status_code", None)
    if code not in (429, 502, 503, 504):
        return None
    try:
        retry_after = int(float((getattr(resp, "headers", None) or {}).get("Retry-After") or 0))
    except (TypeError, ValueError):
        retry_after = 0
    step = BACKOFF_STEPS[min(max(failures, 1), len(BACKOFF_STEPS)) - 1]
    return min(max(step, retry_after), 3600)


def run_forever(oryx, ghl, stop=None):
    """The Oryx loop (one per clinic process). `stop`: an optional threading.Event that ends it (used by tests)."""
    every = max(2, int(getattr(config, "ORYX_POLL_SECONDS", 5)))
    full_every = max(30, int(getattr(config, "ORYX_FULL_SECONDS", 300)))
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
        except Exception as e:
            pause = _backoff_seconds(e, failures + 1)
            if pause:
                failures += 1
                wait = pause
                log(f"Oryx: check failed ({e}). Oryx is busy or limiting us: waiting {pause} s before the next look.")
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
        f"{max(2, int(getattr(config, 'ORYX_POLL_SECONDS', 5)))} s, the whole window every "
        f"{max(30, int(getattr(config, 'ORYX_FULL_SECONDS', 300)))} s, and at once when Oryx or the booking form "
        f"nudges it.")
    return oryx

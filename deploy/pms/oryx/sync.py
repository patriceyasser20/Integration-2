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


def _poll_once(oryx, ghl, window_days=None, full=True):
    """One look at Oryx. Returns how many appointments changed (added, moved, removed)."""
    whole = int(getattr(config, "SCHEDULER_WINDOW_DAYS", 60))
    window = min(int(window_days or whole), whole) if not full else int(window_days or whole)
    today = datetime.now(cs._tz()).date()
    first, last = today.isoformat(), (today + timedelta(days=window)).isoformat()
    # ask for one day more than we judge: whether Oryx's end date is included or not, every day up to `last` is in
    appts = oryx.get_appointments(date_start=first, date_end=(today + timedelta(days=window + 1)).isoformat())
    if full:
        _last_full[0] = time.time()
    st = _state()
    seen, changed = set(), 0
    known_here = [k for k, fp in st["apts"].items() if first <= _date_of(fp) <= last]

    if not appts and len(known_here) >= 5:
        # Oryx answering "nothing at all" while we know of many appointments is far more likely a hiccup than the
        # whole schedule being cleared: don't wipe the GHL calendar on that.
        log("Oryx: the appointment list came back empty; keeping the current GHL slots.")
        return 0

    # nearest first: on a first run (hundreds of appointments) the coming days are in GHL within minutes
    for a in sorted(appts, key=lambda x: str(x.get("AptDateTime") or "")):
        key = str(a["AptNum"])
        seen.add(key)
        fp = _fingerprint(a)
        if st["apts"].get(key) == fp:
            continue
        try:
            cs.od_block_event(key, oryx, ghl)
            if cs.provider_calendars() or _provider_keys(st, key):
                _sync_providers(a, oryx, ghl, st)
            st["apts"][key] = fp
            changed += 1
            if changed % 20 == 0:
                _save(STATE_FILE, st)   # progress kept: a restart in the middle of a long first run doesn't redo it
                if changed % 100 == 0:
                    log(f"Oryx: {changed} appointment(s) copied so far (up to {str(a.get('AptDateTime'))[:10]})...")
        except Exception as e:
            log(f"Oryx: couldn't update the GHL slot for appointment {key}: {e}")

    gone = [k for k in known_here if k not in seen]
    if gone and not full:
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
    if full:
        # appointments now in the past: forget them (their GHL slots are history and stay as they are)
        for key in [k for k, fp in st["apts"].items() if _date_of(fp) and _date_of(fp) < first]:
            st["apts"].pop(key, None)
            st.setdefault("prov", {}).pop(key, None)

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


def run_forever(oryx, ghl, stop=None):
    """The Oryx loop (one per clinic process). `stop`: an optional threading.Event that ends it (used by tests)."""
    every = max(2, int(getattr(config, "ORYX_POLL_SECONDS", 5)))
    full_every = max(30, int(getattr(config, "ORYX_FULL_SECONDS", 300)))
    patient_every = max(1, int(getattr(config, "ORYX_PATIENT_SYNC_MINUTES", 15))) * 60
    last_patients = 0.0
    _last_full[0] = 0.0
    while not (stop is not None and stop.is_set()):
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
        except Exception as e:
            log(f"Oryx: check failed: {e}")
        _wake.wait(every)     # a nudge cuts the wait short: the change is copied immediately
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

"""
Calendar sync: GHL calendar <-> Open Dental schedule.

  Open Dental -> GHL   every appointment that comes from Open Dental is mirrored as a BLOCKED
                       slot on the matching GHL calendar, so GHL's booking
                       page / AI can only offer times that are free in Open
                       Dental. Moves and cancels update or remove the block.
                       A block MOVED (or made longer / shorter) in GHL moves the
                       real appointment in Open Dental (Dec 30: moved_blocks,
                       gray_block_event); one deleted there changes nothing.
  GHL -> Open Dental   every appointment booked in a GHL calendar becomes an
                       Open Dental appointment (same operatory, same length).
                       A contact already in Open Dental is linked to their
                       record; one who isn't is CREATED as a patient first
                       (the only place a patient is ever created). If the time
                       is no longer free in Open Dental (two people booking at
                       once), the GHL appointment is cancelled instead of
                       double-booking the chair. If the front desk saves an
                       appointment there while the online one is going in, the
                       front desk's stays: the online one goes to the
                       Unscheduled List and its GHL booking is cancelled
                       (_give_way). The Problems screen says to call the
                       patient. The card moves to Appointment
                       Booked (new patients) -- it never gets a Value from
                       fees; Value comes from payments only.

State: block_map.json  {"od": {apt_num: {block_id, calendar_id, start, end,
                                         home (GHL has shown it where it belongs since we
                                         last wrote it: "chair", or "time" when GHL doesn't
                                         say whose calendar it's on),
                                         to (moved in GHL: where, until Open Dental has it)}},
                        "ghl": {event_id: {apt_num, calendar_id, start, end,
                                           ours (our server made the appointment; the
                                           clinic's own never has it),
                                           staff (booked by hand in GHL: it never gives way),
                                           yields, contact (only while giving way),
                                           drop (ours, while it must still come off)}},
                        "zone": the time zone its GHL times were written in,
                        "shift": what a change of zone still has to put right (_put_zone_right)}
"""

import math
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import requests

import clinic_time
import config
import handlers
import problems
import reverse_sync as rs
from handlers import log, _load, _save, _is_404
from pms.base import booking, whole_jobs

BLOCKS_FILE = "block_map.json"
BLOCK_TITLE = "Busy (Open Dental)"
PMS_NAME = "Open Dental"     # for the words on the Problems page (webhook_server sets it to the clinic's own)
CARDS = True                 # a booking moves its card (webhook_server: not at an Oryx clinic without the pipeline)


def _state():
    s = _load(BLOCKS_FILE)
    s.setdefault("od", {})
    s.setdefault("ghl", {})
    return s


def _tz():
    return clinic_time.zone()


def _local(raw):
    """GHL time string -> naive clinic-local datetime."""
    dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    if dt.tzinfo is not None:
        dt = dt.astimezone(_tz()).replace(tzinfo=None)
    return dt


def _iso(dt):
    return dt.replace(tzinfo=_tz()).isoformat()  # offset is looked up for that date


# ── The clinic's time zone was changed (Dec 27) ─────────────────────
# Open Dental and our notes keep clock times ("9:30"); GHL keeps moments. After a change of zone the same 9:30 is another
# moment, so everything the sync put on the GHL calendar is an hour or more off. The clock times are the clinic's own and
# stay: GHL is put right. Before this, a GHL booking looked like it had been moved in GHL and its appointment was moved in
# Open Dental, and the busy times stayed wrong. block_map.json: "zone" = the zone its GHL times were written in,
# "shift" = what still has to be put right ({"od": {apt: old zone}, "ghl": {event: old zone}}), kept until GHL took it.

def _zone_text():
    return str(getattr(config, "GHL_TIMEZONE", "") or getattr(config, "GHL_TIMEZONE_OFFSET", "+00:00"))


def _moment(text, zone_text):
    """A noted clock time as the moment it was in that zone."""
    dt = datetime.strptime(text, "%Y-%m-%d %H:%M:%S")
    if zone_text[:1] in "+-":
        return datetime.fromisoformat(f"{dt.isoformat()}{zone_text}")
    return dt.replace(tzinfo=clinic_time.zone(zone_text))


def _put_zone_right(ghl, apt=None, event_id=None):
    """Puts what's on the GHL calendar at the clinic's clock times after a change of zone. With apt / event_id: only that
    one, now, and an error is raised (the caller must not go on with a time read in the wrong zone)."""
    with handlers.LOCK:
        st, now = _state(), _zone_text()
        was = st.get("zone")
        if was != now:
            if was:
                shift, today = st.setdefault("shift", {}), clinic_time.day()
                for kind in ("od", "ghl"):
                    left = shift.setdefault(kind, {})
                    for k, v in st[kind].items():
                        if k not in left and str(v.get("start", ""))[:10] >= today:
                            left[k] = was
                log(f"Calendar: the clinic's time zone changed ({was} -> {now}): {len(shift['od'])} busy time(s) and "
                    f"{len(shift['ghl'])} booking(s) on the GHL calendar are put at the clinic's clock times. "
                    f"Nothing is moved in the practice system.")
            st["zone"] = now
            _save(BLOCKS_FILE, st)
        shift = st.get("shift") or {}
        if not any(shift.values()):
            return
        todo = [(kind, k) for kind in ("od", "ghl") for k in list(shift.get(kind) or {})]
        one = apt is not None or event_id is not None
        if one:
            todo = [(kind, k) for kind, k in todo if (k == str(apt) if kind == "od" else k == event_id or (
                apt is not None and str((st["ghl"].get(k) or {}).get("apt_num")) == str(apt)))]
    for kind, k in todo:                       # (the lock is let go in between: a booking doesn't wait for all of them)
        with handlers.LOCK:
            st = _state()
            old = ((st.get("shift") or {}).get(kind) or {}).get(k)
            if old is None:
                continue
            try:
                _shift_one(kind, k, old, st, ghl)
            except Exception as e:
                if one:
                    raise
                log(f"Calendar: {kind} {k} couldn't be put at the clinic's clock time yet ({str(e)[:120]}); tried again.")
                continue
            st["shift"][kind].pop(k, None)
            _save(BLOCKS_FILE, st)


def _shift_one(kind, k, old, st, ghl):
    v = st[kind].get(k)
    if not v or _moment(v["start"], old) == _moment(v["start"], _zone_text()):
        return                                 # gone meanwhile, or the same moment (Toronto / New York)
    start, end = (datetime.strptime(v[x], "%Y-%m-%d %H:%M:%S") for x in ("start", "end"))
    cal = calendar_by_id(v.get("calendar_id")) or {}
    try:
        if kind == "od":
            _touched[str(k)] = time.time()
            v.pop("home", None)
            ghl.update_block_slot(v["block_id"], v["calendar_id"], _iso(start), _iso(end), v.get("title") or BLOCK_TITLE,
                                  user_id=cal.get("ghl_user_id"))
            return
        ev = ghl.get_calendar_appointment(k)
        raw = datetime.fromisoformat(str(ev["startTime"]).replace("Z", "+00:00"))
        if raw.tzinfo is None:
            raw = raw.replace(tzinfo=_moment(v["start"], old).tzinfo)
        if _event_status(ev) in ("cancelled", "canceled", "invalid") or raw != _moment(v["start"], old):
            return                             # cancelled, or really moved in GHL meanwhile: handled as always
        ghl.update_calendar_appointment_time(k, v["calendar_id"], _iso(start), _iso(end), user_id=cal.get("ghl_user_id"))
    except requests.HTTPError as e:
        if not _is_404(e):
            raise
        if kind == "od":
            st["od"].pop(k, None)              # removed in GHL: made again by the check of its appointment


PROVIDER_PREFIX = "provider:"   # Op of a provider-calendar copy of an appointment (Oryx): "provider:13"


def calendar_for_op(op):
    """The CALENDAR_MAP entry for a chair ("op"), or, for "provider:<id>", the entry with that "provider"."""
    op = "" if op is None else str(op)
    if op.startswith(PROVIDER_PREFIX):
        prov = op[len(PROVIDER_PREFIX):]
        for c in config.CALENDAR_MAP:
            if "op" not in c and str(c.get("provider", "")) == prov:
                return c
        return None
    for c in config.CALENDAR_MAP:
        if "op" in c and str(c.get("op")) == op:
            return c
    for c in config.CALENDAR_MAP:
        if str(c.get("op")) == ANY_CHAIR:
            return c      # the catch-all: every chair without an entry of its own (a single-calendar clinic)
    return None


ANY_CHAIR = "*"


def provider_calendars():
    """CALENDAR_MAP entries that are a provider's calendar (a "provider" and no "op"). Oryx clinics only."""
    return [c for c in config.CALENDAR_MAP if "op" not in c and str(c.get("provider", "")).strip()]


def calendar_by_id(cal_id):
    for c in config.CALENDAR_MAP:
        if c.get("ghl_calendar_id") == cal_id:
            return c
    return None


def _undated(appt):
    """True for an Open Dental appointment without a real date: a patient note or an unscheduled entry comes with
    AptDateTime "0001-01-01 00:00:00" (or none). It has no time on the book, so it never gets a blocked slot and the
    calendar never asks GHL about it (Nov 30: Aroma's note 40721 made GHL answer 422 for the year 1)."""
    when = str((appt or {}).get("AptDateTime") or "")
    try:
        return datetime.strptime(when[:19], "%Y-%m-%d %H:%M:%S").year < 1900
    except ValueError:
        return True


def _od_span(appt):
    start = datetime.strptime(appt["AptDateTime"], "%Y-%m-%d %H:%M:%S")
    minutes = max(5, 5 * len(appt.get("Pattern") or "")) if appt.get("Pattern") else 60
    return start, start + timedelta(minutes=minutes)


def _from_ghl(apt_num):
    """True if the sync booked this Open Dental appointment from GHL (a GHL
    opportunity). GHL already knows about those, so they get no blocked slot."""
    return (handlers.load_map().get(str(apt_num)) or {}).get("origin") == "ghl"


_op_names = {}


def _operatory_name(op, od):
    """The chair's name for the blocked slot: "name" in CALENDAR_MAP if given, else Open Dental's own name
    for it (Operatory 3, Hygiene Op 1, ...), else "Operatory <number>". Open Dental is asked once."""
    if op in (None, ""):
        return ""
    cal = calendar_for_op(op) or {}
    if str(cal.get("name") or "").strip() and str(cal.get("op")) != ANY_CHAIR:
        return str(cal["name"]).strip()
    if str(op).startswith(PROVIDER_PREFIX):
        return "Provider " + str(op)[len(PROVIDER_PREFIX):]
    if not str(op).strip().isdigit():
        return str(op).strip()   # the practice software already names its chairs (Oryx: "Hygiene 1"): use that
    failed_at = float(_op_names.get("_failed", 0))
    if failed_at and time.time() - failed_at > 600:
        _op_names.clear()   # asked again 10 minutes after a failure
    if not _op_names and od is not None and hasattr(od, "get_operatories"):
        try:
            for o in od.get_operatories():
                num = o.get("OperatoryNum", o.get("OpNum"))
                name = str(o.get("OpName") or o.get("Abbrev") or "").strip()
                if num not in (None, "") and name:
                    _op_names[str(num)] = name
        except Exception as e:
            log(f"Calendar: couldn't read the operatory names from Open Dental ({e}); using numbers.")
            _op_names["_failed"] = str(time.time())
    return _op_names.get(str(op)) or f"Operatory {op}"


_prov_names = {}


def _provider_name(prov, od):
    """A provider's name as Open Dental has it ("Logan Bouker"), or "". Open Dental's provider list is read once and
    kept for 6 hours (10 minutes after a failure), so a busy-block never costs an extra call. Practice systems
    without such a list (Oryx) simply show no name."""
    if prov in (None, "", 0, "0") or od is None or not getattr(od, "base_url", None):
        return ""
    age = time.time() - float(_prov_names.get("_at", 0))
    if age > (600 if _prov_names.get("_failed") else 6 * 3600):
        _prov_names.clear()
        _prov_names["_at"] = time.time()
        try:
            r = getattr(od, "_http", requests).get(f"{od.base_url}/providers", headers=od.headers, timeout=30)
            r.raise_for_status()
            rows = r.json()
            for p in (rows if isinstance(rows, list) else []):
                name = f"{p.get('FName') or ''} {p.get('LName') or ''}".strip() or str(p.get("Abbr") or "").strip()
                if p.get("ProvNum") not in (None, "") and name:
                    _prov_names[str(p["ProvNum"])] = name
        except Exception as e:
            log(f"Calendar: couldn't read the providers from Open Dental ({e}); blocks show no provider for now.")
            _prov_names["_failed"] = True
    return str(_prov_names.get(str(prov)) or "")


def _block_title(apt_num, appt, od):
    """The label shown on the blocked slot in GHL, built from Open Dental:
    who and what.
    Always starts with BLOCK_TITLE (that's how our own slots are recognised).
    config.BLOCK_DETAIL = "minimal" shows only "Busy (Open Dental)"."""
    head = BLOCK_TITLE
    op_name = _operatory_name(appt.get("Op"), od) if getattr(config, "BLOCK_SHOW_OPERATORY", True) else ""
    if op_name:
        head = f"{BLOCK_TITLE} - {op_name}"   # stays in the first part: "| patient | procedures" keep their places
    if getattr(config, "BLOCK_SHOW_PROVIDER", False):
        # who the appointment is with: its provider, plus its hygienist when that is someone else. Also kept in the
        # first part, so the patient's name stays the second part (that is where _patient_part reads it).
        prov, hyg = appt.get("ProvNum"), appt.get("ProvHyg")
        names = [_provider_name(prov, od)]
        if str(hyg or "0") not in ("0", str(prov or "")):
            names.append(_provider_name(hyg, od))
        who = " / ".join(n for n in names if n)
        if who:
            head = f"{head} - {who}"
    if getattr(config, "BLOCK_DETAIL", "full") == "minimal":
        return head
    parts = [head]
    try:
        p = od.get_patient(appt.get("PatNum"))
        name = f"{p.get('FName', '')} {p.get('LName', '')}".strip()
        if name:
            parts.append(name)
    except Exception as e:
        log(f"Calendar: couldn't read the patient for appointment {apt_num}: {e}")
    try:
        procs = od.get_procedures_for_appointment(apt_num)
        labels = []
        for pr in procs:
            code = pr.get("ProcCode") or pr.get("procCode") or ""
            desc = pr.get("descript") or pr.get("Descript") or ""
            labels.append(f"{code} {desc}".strip())
        if labels:
            parts.append(", ".join(dict.fromkeys(labels)))
    except Exception as e:
        log(f"Calendar: couldn't read the procedures for appointment {apt_num}: {e}")
    return " | ".join(parts)[:200]


def _fmt(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def _active_overlaps(od, start, end, ignore_apt=None):
    """Every active Open Dental appointment (any chair) that overlaps start-end."""
    out = []
    for a in od.get_appointments(date_start=start.strftime("%Y-%m-%d"), date_end=end.strftime("%Y-%m-%d")):
        if ignore_apt is not None and str(a.get("AptNum")) == str(ignore_apt):
            continue
        if a.get("AptStatus") in config.NON_BLOCKING_APT_STATUSES:
            continue
        try:
            s, e = _od_span(a)
        except (KeyError, ValueError):
            continue
        if start < e and end > s:
            out.append(a)
    return out


def is_free(od, op, start, end, ignore_apt=None):
    """True if nothing else occupies operatory `op` between start and end."""
    return not [a for a in _active_overlaps(od, start, end, ignore_apt) if str(a.get("Op")) == str(op)]


def _known_patient(od, contact_id, contact):
    """PatNum of the contact's Open Dental record if there is one (looks only, never creates)."""
    known = handlers.load_contacts().get(contact_id) or {}
    if known.get("pat_num"):
        return known["pat_num"]
    found = od.find_patient_by_phone_or_email(
        phone=contact.get("phone", ""), email=contact.get("email", ""),
        first_name=contact.get("firstName", ""), last_name=contact.get("lastName", ""))
    return (found or {}).get("PatNum")


# ── Two appointments at one time ────────────────────────────────────
# (Dec 28, Aroma) The clinic's own appointments are never taken off its schedule, whatever the settings say. Only an online
# booking that our server itself made can be ("ours" in block_map.json), and only when the front desk took its time while it
# was being saved (_give_way). Before, the later-made of ANY two was sent to the Unscheduled List in a chair that doesn't
# allow double booking, and one wrong setting took 40 of the clinic's appointments off.

def od_overlap_guard(apt_num, od, ghl):
    """An appointment was added or moved in Open Dental. Is an online booking of ours still waiting to give its time to the
    front desk's (_give_way)? Then that one goes to the Unscheduled List now, and its GHL booking is cancelled. Every other
    appointment stays where it is; an online booking that shares its time and chair with another one is said on the Problems
    page. Returns True when THIS appointment was taken off. Chairs that allow double booking (chair_rules) aren't looked at."""
    import chair_rules
    if not chair_rules.any_guarded():
        return False
    with handlers.LOCK:
        try:
            appt = od.get_appointment(apt_num)
        except requests.HTTPError as e:
            if _is_404(e):
                return False
            raise
        if isinstance(appt, list):
            appt = appt[0] if appt else None
        if not appt or appt.get("AptStatus") != "Scheduled" or _undated(appt):
            return False
        if chair_rules.double_ok(appt.get("Op")):
            return False   # (Dec 17) its chair allows two appointments at once
        try:
            start, end = _od_span(appt)
        except (KeyError, ValueError):
            return False
        if end <= _now_local() or handlers._trigger_reached(appt):
            return False  # already over, or the patient is here: leave history alone
        rivals = [a for a in _active_overlaps(od, start, end, ignore_apt=apt_num)
                  if str(a.get("Op")) == str(appt.get("Op")) or str(a.get("PatNum")) == str(appt.get("PatNum"))]
        # (Dec 26) An online booking that was saved while the front desk took its time gives way, whichever of the two is
        # heard about first: the front desk's appointment stays.
        extra = _drops()
        if str(apt_num) in extra:              # ours, next to the front desk's own for the same patient: that one is the booking
            _drop(extra[str(apt_num)], od)
            return True
        for a in [a for a in rivals if str(a.get("AptNum")) in extra]:
            _drop(extra[str(a.get("AptNum"))], od)
            rivals.remove(a)
        if not _gives_way(apt_num):
            rivals = [a for a in rivals if not (_gives_way(a.get("AptNum")) and od_overlap_guard(a.get("AptNum"), od, ghl))]
            online = _online()
            for a in rivals:
                if str(a.get("Op")) == str(appt.get("Op")):
                    _tell_shared(appt, a, online, od)
            return False
        if not rivals:
            return False
        r = rivals[0]
        why = ("the same patient already has appointment %s then" % r.get("AptNum")
               if str(r.get("PatNum")) == str(appt.get("PatNum"))
               else "chair %s is already booked by appointment %s" % (appt.get("Op"), r.get("AptNum")))
        log(f"Calendar: online booking {apt_num} ({_fmt(start)}) overlaps a booked slot ({why}) "
            f"-> sent to the Unscheduled List; the front desk's appointment stays.")
        m = handlers.load_map()
        if str(apt_num) in m:
            m[str(apt_num)]["overlap_broken"] = True  # saved first: the break below is not a "no show"
            handlers.save_map(m)
        # (whole jobs: the clinic's screen then says why, not just "Cancellation")
        od.break_appointment(int(apt_num), send_to_unscheduled_list=True, **({"because": "taken"} if whole_jobs(od) else {}))
        st = _state()
        _remove_block(str(apt_num), st, ghl)
        for ev_id, v in list(st["ghl"].items()):
            if str(v.get("apt_num")) == str(apt_num):
                _cancel_in_ghl(ev_id, v, st, ghl)
        return True


def _online():
    """{appointment: GHL booking} of every appointment that is also a booking in GHL."""
    return {str(v.get("apt_num")): ev_id for ev_id, v in _state()["ghl"].items()}


def _tell_shared(a, b, online, od):
    """The Problems page: an online booking and another appointment are in one chair at one time. Nothing is moved. Said once
    per time (not every 15 minutes), so "Mark resolved" keeps it away. Returns the entry's key, or None (neither is online)."""
    mine = next((x for x in (a, b) if str(x.get("AptNum")) in online), None)
    if not mine:
        return None
    key, when = f"double_booked:{online[str(mine.get('AptNum'))]}", str(mine.get("AptDateTime"))[:16]
    if ((problems._load().get(key) or {}).get("about") or {}).get("when") == when:
        return key
    patient = {"pat_num": mine.get("PatNum")}
    try:
        p = od.get_patient(mine.get("PatNum"))
        p = (p[0] if p else {}) if isinstance(p, list) else (p or {})
        patient["name"] = f"{p.get('FName') or ''} {p.get('LName') or ''}".strip()
    except Exception as e:
        log(f"WARNING: couldn't read the patient of appointment {mine.get('AptNum')}: {e}")
    problems.record("double_booked", f"The online booking for {when} shares its time and chair with another appointment. Both stay "
                                     f"on the schedule.", key=key, patient=patient, about={"when": when})
    log(f"Calendar: appointments {a.get('AptNum')} and {b.get('AptNum')} share the time {when}: both stay, and the Problems page says so.")
    return key


def _shared_over(still, until=None):
    """Entries of _tell_shared that aren't true any more go away. still: the keys that are; until: only up to this day was
    looked at ("2027-02-26"; None = all of them)."""
    for key, e in problems._load().items():
        if isinstance(e, dict) and e.get("kind") == "double_booked" and key not in still \
                and (until is None or str((e.get("about") or {}).get("when"))[:10] <= until):
            problems.resolve(key)


def _cancel_in_ghl(ev_id, v, st, ghl):
    """This online booking gave way and its appointment left the schedule: the booking in GHL goes too. The clinic is
    told first: when GHL doesn't answer, they know already, and the rest is tried again (_give_way)."""
    _tell_taken(ev_id, v.get("start"), "both", ghl=ghl, contact_id=v.get("contact"))
    try:
        ghl.set_calendar_appointment_status(ev_id, "cancelled")
    except requests.HTTPError as e:
        if not _is_404(e):
            raise
    st["ghl"].pop(ev_id, None)
    _save(BLOCKS_FILE, st)
    log(f"Calendar: GHL booking {ev_id} cancelled (its slot was already taken).")


def _drops():
    """{appointment: GHL booking} of our own appointments that must still be taken off, because the front desk booked the same
    patient at the same time and theirs is the booking now."""
    return {str(v["drop"]): ev_id for ev_id, v in _state()["ghl"].items() if v.get("drop")}


def _drop(event_id, od):
    st = _state()
    v = st["ghl"].get(event_id) or {}
    apt = v.get("drop")
    if not apt:
        return
    if _over_already(od, v["apt_num"]) and not _over_already(od, apt):      # the front desk took their own off: ours is the one
        v.update(apt_num=v.pop("drop"), ours=True)
        _save(BLOCKS_FILE, st)
        return
    m = handlers.load_map()
    if str(apt) in m:
        m[str(apt)]["overlap_broken"] = True      # saved first: it isn't a "no show"
        handlers.save_map(m)
    try:
        od.break_appointment(int(apt), send_to_unscheduled_list=True)
    except requests.HTTPError as e:
        if not (_is_404(e) or _over_already(od, apt)):
            raise                                 # tried again, by the booking's retry or when either is heard about
    v.pop("drop")
    _save(BLOCKS_FILE, st)


def _gives_way(apt_num):
    """Is this an online booking of ours that must leave its time to the front desk's appointment (_give_way)?"""
    return any(v.get("yields") and v.get("ours") and str(v.get("apt_num")) == str(apt_num) for v in _state()["ghl"].values())


def _give_way(event_id, contact_id, od, ghl):
    """(Dec 26, Patrice: "the front desk always wins") An online booking was just saved in Open Dental. Did the
    front desk save an appointment at that time while it was going in? Then the online one is taken off again, now, before
    the front desk's own is looked at. Returns True when it was. Only for that moment, and only an appointment our server
    made: one the front desk typed in (the GHL booking was linked to it) stays, and so does any double booking made later."""
    import chair_rules
    st = _state()
    v = st["ghl"].get(event_id)
    if not v:
        return False
    if v.get("drop"):
        _drop(event_id, od)
        return False
    if not v.get("ours"):
        return False
    apt = int(v["apt_num"])
    if not v.get("yields"):
        if not chair_rules.any_guarded():
            return False
        try:
            mine = od.get_appointment(apt)
            mine = (mine[0] if mine else {}) if isinstance(mine, list) else (mine or {})
            if chair_rules.double_ok(mine.get("Op")):
                return False
            start, end = _od_span(mine)
            rivals = [a for a in _active_overlaps(od, start, end, ignore_apt=apt)
                      if str(a.get("Op")) == str(mine.get("Op")) or str(a.get("PatNum")) == str(mine.get("PatNum"))]
        except Exception as e:                 # the booking itself is in: only this look failed
            log(f"WARNING: couldn't check whether appointment {apt}'s time was taken meanwhile: {e}")
            return False
        if not rivals:
            return False
        same = next((a for a in rivals if str(a.get("PatNum")) == str(mine.get("PatNum")) and str(a.get("Op")) == str(mine.get("Op"))
                     and _od_span(a)[0] == start), None)
        if same:                               # the front desk booked this very patient there: that IS the booking
            v.update(apt_num=same.get("AptNum"), drop=apt)      # kept until ours is off: a failure is tried again
            v.pop("ours")
            _save(BLOCKS_FILE, st)
            log(f"Calendar: the front desk booked the same patient at that time too: GHL booking {event_id} is now appointment "
                f"{same.get('AptNum')}, and {apt} is taken off.")
            _drop(event_id, od)
            return False
        if v.get("staff"):
            return False                       # the clinic booked it by hand in GHL: both stay
        v.update(yields=True, contact=contact_id)      # kept: if taking it off fails, it's tried again
        _save(BLOCKS_FILE, st)
    if od_overlap_guard(apt, od, ghl):
        return True
    st = _state()
    if event_id in st["ghl"] and _over_already(od, apt):      # off the schedule already, only GHL is left (it didn't answer)
        _cancel_in_ghl(event_id, st["ghl"][event_id], st, ghl)
        return True
    if event_id in st["ghl"]:                  # nobody is there any more: it stays
        st["ghl"][event_id].pop("yields", None)
        _save(BLOCKS_FILE, st)
    return False


def _tell_taken(event_id, when, how, ghl=None, contact_id=None, contact=None):
    """The Problems screen: an online booking lost its time to an appointment in Open Dental, and the patient thinks they are
    booked. how: "waited" (while it waited for Open Dental), "just" (it didn't get in), "both" (it was in and was taken off:
    it's on the Unscheduled List), "same" (the patient already has an appointment then)."""
    problems.resolve(f"waiting:{event_id}")
    problems.resolve(f"failed:ghl_appt:{event_id}")
    if contact is None:
        try:
            contact = _with_typed(contact_id, ghl.get_contact(contact_id))
        except Exception as e:
            log(f"WARNING: couldn't read the patient of GHL booking {event_id}: {e}")
            contact = {}
    when = str(when)[:16]
    what = {"waited": f"waited for {PMS_NAME}, and meanwhile that time was taken there"}.get(how, f"lost its time: it was just taken in {PMS_NAME}")
    text = (f"wasn't added: the patient already has an appointment then in {PMS_NAME}. The online booking was cancelled." if how == "same"
            else f"{what}: the online booking was cancelled. Please call the patient to book another time.")
    problems.record("waited_taken", f"Online booking for {when} {text}", key=f"waited_taken:{event_id}",
                    patient=_who(contact.get("firstName") or "", contact.get("lastName") or "", contact),
                    about={"job": "ghl_appt", "new": True, "when": when, "contact": contact_id, "how": how})


def _all_appointments(od, start, end, op=None):
    """Every appointment between two dates, or only one chair's (op). Open Dental answers a page at a time (usually
    100, some versions more): the next page starts after the ones received, each appointment is kept once, and
    there is no fixed limit (a busy clinic has thousands in two months). A PMS client without the chair filter
    (Oryx, test fakes) answers for all chairs; callers check the chair on each result anyway."""
    out, seen, offset = [], set(), 0
    for _ in range(500):
        kw = {"date_start": start, "date_end": end, "offset": offset}
        if op is not None:
            kw["op"] = op
        try:
            page = od.get_appointments(**kw)
        except TypeError:
            if op is None:
                raise
            op = None
            kw.pop("op")
            page = od.get_appointments(**kw)
        if not isinstance(page, list) or not page:
            break
        new = 0
        for a in page:
            key = a.get("AptNum")
            if key is not None and key in seen:
                continue
            seen.add(key)
            out.append(a)
            new += 1
        if len(page) < 100 or not new:
            break
        offset += len(page)
    return out


def overlap_sweep(od, ghl, days=60):
    """Runs at startup and every 15 minutes, for anything the instant events missed. An online booking of ours that still has
    to give its time to the front desk's appointment does so now. Nothing else is moved: where an online booking shares its
    time and chair with another appointment, the Problems page says so, until they don't any more. Returns how many of our own
    bookings were taken off. Chairs that allow double booking are skipped (Dec 17)."""
    import chair_rules
    if not chair_rules.any_guarded():
        _shared_over(())
        return 0
    now = _now_local()              # the clinic's clock (the server is on UTC): a double booking for later today counts too
    today, end = now.strftime("%Y-%m-%d"), (now + timedelta(days=days)).strftime("%Y-%m-%d")
    act = []
    for a in _all_appointments(od, today, end):
        if a.get("AptStatus") != "Scheduled" or chair_rules.double_ok(a.get("Op")):
            continue
        try:
            s, e = _od_span(a)
        except (KeyError, ValueError):
            continue
        if e > now:
            act.append((a, s, e))
    fixed, still, dropping = set(), set(), _drops()
    for a, _s, _e in act:
        n = str(a.get("AptNum"))
        try:
            if (n in dropping or _gives_way(n)) and od_overlap_guard(n, od, ghl):
                fixed.add(n)
        except Exception as ex:
            log(f"Calendar sweep: couldn't take online booking {n} off: {ex}")
    online = _online()
    act = [t for t in act if str(t[0].get("AptNum")) not in fixed]
    for a, s1, e1 in act:
        if str(a.get("AptNum")) not in online:
            continue
        for b, s2, e2 in act:
            if b is not a and s1 < e2 and e1 > s2 and str(a.get("Op")) == str(b.get("Op")):
                still.add(_tell_shared(a, b, online, od))
                break
    _shared_over(still, until=end)
    if fixed:
        log(f"Calendar sweep: {len(fixed)} online booking(s) gave their time to the front desk's ({sorted(fixed)}).")
    return len(fixed)


def report_overlaps(appts):
    """Note pairs of existing appointments that share a slot (same chair or same patient). Clinics do this on purpose
    sometimes (Patrice, Nov 30), so it's a note, not a warning. Nothing is changed."""
    act = []
    for a in appts:
        if a.get("AptStatus") in config.NON_BLOCKING_APT_STATUSES:
            continue
        try:
            act.append((a, *_od_span(a)))
        except (KeyError, ValueError):
            continue
    for i, (a, s1, e1) in enumerate(act):
        for b, s2, e2 in act[i + 1:]:
            if s1 < e2 and e1 > s2 and (str(a.get("Op")) == str(b.get("Op")) or str(a.get("PatNum")) == str(b.get("PatNum"))):
                log(f"Note: appointments {a.get('AptNum')} and {b.get('AptNum')} share the time {_fmt(s1)} "
                    f"({'same patient' if str(a.get('PatNum')) == str(b.get('PatNum')) else 'same chair'}). "
                    f"Allowed; nothing changed.")


# ── Open Dental -> GHL: block busy times ────────────────────────────

def _events_for(ghl, cal, lo_ms, hi_ms):
    """All GHL events that belong to this calendar entry: asked by calendar and, when the entry has a team member
    (ghl_user_id), by that member too, because blocked slots made for a member are listed under the member."""
    seen, out = set(), []
    queries = [None]
    if cal.get("ghl_user_id"):
        queries.append(cal["ghl_user_id"])
    for uid in queries:
        kw = {} if uid is None else {"user_id": uid}
        evs = list(ghl.get_calendar_events(cal["ghl_calendar_id"], lo_ms, hi_ms, **kw))
        if hasattr(ghl, "get_blocked_slots"):
            # GHL keeps blocked slots apart from bookings: they only appear in this second list.
            evs += list(ghl.get_blocked_slots(cal["ghl_calendar_id"], lo_ms, hi_ms, **kw))
        for ev in evs:
            if ev.get("id") and ev["id"] not in seen:
                seen.add(ev["id"])
                out.append(ev)
    return out


def _patient_part(title):
    """The patient's name in a blocked slot's title ("Busy (Open Dental) - Op 1 | jane doe | T1356 Exam"), or ""."""
    parts = [p.strip().lower() for p in str(title or "").split("|")]
    return parts[1] if len(parts) > 1 else ""


def _find_blocks(ghl, cal, start, end, title, owned, moved=None):
    """Ids of "Busy (Open Dental)" slots already on this GHL calendar with exactly this start and end that no other
    appointment of ours owns. Ones with the same title come first.
    If `moved` is a list, it is filled with slots of the SAME PATIENT on the same day at another time that no
    appointment of ours owns (not in the past): where this appointment was before it was moved while the server had
    lost its notes. One look at GHL serves both."""
    day0 = start.replace(hour=0, minute=0, second=0, microsecond=0)
    lo = (min(start - timedelta(hours=1), day0)).replace(tzinfo=_tz()).timestamp() * 1000
    hi = (max(end + timedelta(hours=1), day0 + timedelta(days=1))).replace(tzinfo=_tz()).timestamp() * 1000
    exact, other, who = [], [], _patient_part(title)
    now = _now_local()
    for ev in _events_for(ghl, cal, lo, hi):
        t = str(ev.get("title", ""))
        if not ev.get("id") or ev["id"] in owned or ev.get("contactId") or not t.startswith(BLOCK_TITLE):
            continue
        try:
            s, e = _local(ev["startTime"]), _local(ev["endTime"])
        except (KeyError, ValueError):
            continue
        if s == start and e == end:
            (exact if t == title else other).append(ev["id"])
        elif (moved is not None and who and _patient_part(t) == who and s.date() == start.date() and s >= now):
            moved.append(ev["id"])
    return exact + other


def _contact_name(ghl, contact_id, cache=None):
    """"first last" (lower case) of a GHL contact, or "" when it can't be read."""
    if cache is not None and contact_id in cache:
        return cache[contact_id]
    try:
        c = ghl.get_contact(contact_id)
        c = c.get("contact", c) if isinstance(c, dict) else {}
        name = f"{c.get('firstName', '')} {c.get('lastName', '')}".strip().lower()
    except Exception:
        name = ""
    if cache is not None:
        cache[contact_id] = name
    return name


def _live_bookings(ghl, cal, lo_dt, hi_dt):
    """[(event, start, end)] of the real bookings (not blocked slots, not cancelled) on this calendar entry that
    lie between two clinic-local times."""
    lo = lo_dt.replace(tzinfo=_tz()).timestamp() * 1000
    hi = hi_dt.replace(tzinfo=_tz()).timestamp() * 1000
    out = []
    for ev in _events_for(ghl, cal, lo, hi):
        if (not ev.get("id") or not ev.get("contactId") or str(ev.get("title", "")).startswith(BLOCK_TITLE)
                or _event_status(ev) in ("cancelled", "canceled", "invalid", "noshow", "no_show")):
            continue
        try:
            out.append((ev, _local(ev["startTime"]), _local(ev["endTime"])))
        except (KeyError, ValueError):
            continue
    return out


def _booking_of_patient(ghl, od, cal, appt, start, end, st):
    """The GHL booking that already IS this Open Dental appointment, found again after the saved list was lost
    (the free plan wipes it at every restart). Returns (booking, its_start, its_end) or None.
      1. same calendar, same start and end, same patient name  -> the booking and the appointment agree;
      2. otherwise, if the appointment was MOVED in Open Dental since: the patient's only unlinked booking that
         day on this calendar with the same length.
    Such an appointment must not get a second, grey blocked slot next to its booking."""
    try:
        p = od.get_patient(appt.get("PatNum")) or {}
    except Exception:
        return None
    name = f"{p.get('FName', '')} {p.get('LName', '')}".strip().lower()
    if not name:
        return None
    day = start.replace(hour=0, minute=0, second=0, microsecond=0)
    names = {}
    mine = [(ev, s, e) for ev, s, e in _live_bookings(ghl, cal, day, day + timedelta(days=1))
            if ev["id"] not in st["ghl"] and _contact_name(ghl, ev["contactId"], names) == name]
    for ev, s, e in mine:
        if (s, e) == (start, end):
            return ev, s, e
    same_length = [(ev, s, e) for ev, s, e in mine if e - s == end - start]
    if len(same_length) == 1:
        return same_length[0]
    return None


def od_block_event(apt_num, od, ghl):
    """An Open Dental appointment was added/changed: keep its blocked slot in step."""
    with handlers.LOCK:
        _put_zone_right(ghl, apt=apt_num)
        st = _state()
        key = str(apt_num)
        if any(str(v.get("apt_num")) == key for v in st["ghl"].values()):
            # Booked from the GHL calendar: it already holds the time (no block), but if
            # Open Dental moved or resized it, the GHL booking follows.
            return _follow_od_change(key, st, od, ghl)
        if _from_ghl(apt_num):
            return _remove_block(key, st, ghl)  # booked from a GHL opportunity: no block needed
        try:
            appt = od.get_appointment(apt_num)
        except requests.HTTPError as e:
            if _is_404(e):
                return _remove_block(key, st, ghl)
            raise
        if isinstance(appt, list):
            appt = appt[0] if appt else None
        if not appt or appt.get("AptStatus") in config.NON_BLOCKING_APT_STATUSES or _undated(appt):
            return _remove_block(key, st, ghl)
        cal = calendar_for_op(appt.get("Op"))
        if not cal:
            log(f"Calendar: appointment {apt_num} is in operatory {appt.get('Op')}, which has no GHL calendar; not blocking.")
            return
        start, end = _od_span(appt)
        span = (_fmt(start), _fmt(end))
        have = st["od"].get(key)
        if have and have.get("to") and (have["start"], have["end"]) == span and have["calendar_id"] == cal["ghl_calendar_id"]:
            return    # moved in GHL and on its way into Open Dental: the block stays where staff put it
        title = _block_title(apt_num, appt, od)
        if (have and (have["start"], have["end"]) == span
                and have["calendar_id"] == cal["ghl_calendar_id"] and have.get("title") == title):
            return  # nothing changed
        try:
            found_booking = _booking_of_patient(ghl, od, cal, appt, start, end, st)
        except Exception as e:
            log(f"Calendar: couldn't check GHL for a booking of this patient ({e}).")
            found_booking = None
        if found_booking:
            booking, b_start, b_end = found_booking
            _remove_block(key, st, ghl)               # a grey slot next to its own booking would be a duplicate
            st["ghl"][booking["id"]] = {"apt_num": apt_num, "calendar_id": cal["ghl_calendar_id"],
                                        "start": _fmt(b_start), "end": _fmt(b_end),
                                        "status": _event_status(booking) or "confirmed"}
            _save(BLOCKS_FILE, st)
            log(f"Calendar: appointment {apt_num} is the GHL booking {booking['id']}; no blocked slot added.")
            if (b_start, b_end) != (start, end):
                _follow_od_change(key, st, od, ghl)   # it was moved in Open Dental: the booking follows
            return
        if have and have["calendar_id"] != cal["ghl_calendar_id"]:
            _remove_block(key, st, ghl)
            have = None
        _touched[key] = time.time()
        if have:
            try:
                ghl.update_block_slot(have["block_id"], cal["ghl_calendar_id"], _iso(start), _iso(end), title,
                                      user_id=cal.get("ghl_user_id"))
                have.update(start=span[0], end=span[1], title=title)
                have.pop("home", None)
                have.pop("to", None)         # changed in Open Dental meanwhile: that wins over a move made in GHL
                log(f"Calendar: appointment {apt_num} changed -> blocked slot updated ({span[0]} - {span[1][11:]}).")
            except requests.HTTPError as e:
                if not _is_404(e):
                    raise
                st["od"].pop(key, None)      # the slot was removed in GHL (e.g. by a duplicate clean-up): make it again
                have = None
        if not have:
            # GHL is the truth, not our saved list: a restart can wipe the list, and two servers can run at once for a
            # moment. So look for a slot that already has exactly this time before making one: never a duplicate.
            owned = {v.get("block_id") for k, v in st["od"].items() if k != key}
            moved = []
            try:
                found = _find_blocks(ghl, cal, start, end, title, owned, moved=moved)
            except Exception as e:
                log(f"Calendar: couldn't check GHL for an existing slot ({e}); making one.")
                found = []
            if not found and moved:
                # No slot at the new time, but this patient's unclaimed slot sits elsewhere that day: it is this
                # appointment's old place (moved while the notes were lost). Move that slot: never a second one.
                found = moved[:1]
                log(f"Calendar: appointment {apt_num} was moved while the server had lost its notes -> moving its "
                    f"old blocked slot instead of adding a second one.")
            if found:
                block_id = found[0]
                for extra in found[1:]:
                    try:
                        ghl.delete_calendar_event(extra)
                        log("Calendar: removed a duplicate blocked slot.")
                    except requests.HTTPError as e:
                        if not _is_404(e):
                            log(f"Calendar: couldn't remove duplicate slot {extra}: {e}")
                try:
                    ghl.update_block_slot(block_id, cal["ghl_calendar_id"], _iso(start), _iso(end), title,
                                          user_id=cal.get("ghl_user_id"))
                except requests.HTTPError as e:
                    if not _is_404(e):
                        log(f"Calendar: couldn't refresh slot {block_id}: {e}")
                st["od"][key] = {"block_id": block_id, "calendar_id": cal["ghl_calendar_id"],
                                 "start": span[0], "end": span[1], "title": title}
                log(f"Calendar: appointment {apt_num} already blocked on GHL calendar ({span[0]} - {span[1][11:]}); "
                    f"reusing that slot, no duplicate.")
            else:
                res = ghl.create_block_slot(cal["ghl_calendar_id"], _iso(start), _iso(end), title,
                                            user_id=cal.get("ghl_user_id"))
                block_id = (res.get("event") or res).get("id")
                if not block_id:
                    raise RuntimeError(f"GHL didn't return a block slot id: {res}")
                st["od"][key] = {"block_id": block_id, "calendar_id": cal["ghl_calendar_id"],
                                 "start": span[0], "end": span[1], "title": title}
                log(f"Calendar: appointment {apt_num} blocked on GHL calendar ({span[0]} - {span[1][11:]}).")
        _save(BLOCKS_FILE, st)


# ── A gray time moved in GHL (Dec 30, Patrice: "go with B": the real appointment in Open Dental moves too) ─────
# GHL tells nobody when a blocked slot is moved, so the server looks (webhook_server.start_gray_watch) and compares with its
# notes. One wrong move would be a real patient's, so a block counts as moved only when
#   * it's at the same new place in two looks (not while it's still being dragged),
#   * GHL showed it where it belongs since we last wrote it ("home": its list can be a moment behind, or show times in
#     a way we don't expect),
#   * no more than GRAY_MANY are moved at once (that's no person: a zone, a list read wrongly), and
#   * its appointment is still where our notes say when it's moved (else Open Dental wins).
# A block that's elsewhere without that (dragged before this existed, or right after our own change) is put back, at most
# GRAY_BACK times in a row. After our own change the next look comes soon (gray_pause), so a drag right after it counts.
GRAY_DAY = (7, 21)       # the clinic's hours in which staff move things: looked at more often
GRAY_EVERY = 3
GRAY_NIGHT = 10
GRAY_SOON = 1
GRAY_SETTLE = 120
GRAY_MANY = 5
GRAY_BACK = 3
GRAY_DAYS = 90
_touched = {}       # appointment -> when we last wrote its block
_backed = {}        # appointment -> how often its block was put back without GHL showing it there
_still = {}         # appointment -> where its block was in the last look ("began": this program has looked before)


def _gray_place(ev):
    """The one CALENDAR_MAP entry a blocked slot is on now, or None when GHL doesn't say it clearly. A slot belongs to a
    calendar or to a team member; a member with several calendars says nothing about the chair."""
    user = ev.get("assignedUserId")
    mine = [c for c in config.CALENDAR_MAP if user and c.get("ghl_user_id") == user]
    if not mine:
        mine = [c for c in config.CALENDAR_MAP if not c.get("ghl_user_id") and ev.get("calendarId")
                and c.get("ghl_calendar_id") == ev.get("calendarId")]
    return mine[0] if len(mine) == 1 else None


def _gray_times(ghl):
    """{block id: (event, start, end)} of our blocks in GHL, today to GRAY_DAYS on (and the week before: one dragged there).
    One question per team member / calendar."""
    now, out = datetime.now(timezone.utc), {}
    lo, hi = ((now + timedelta(days=d)).timestamp() * 1000 for d in (-7, GRAY_DAYS))

    def ask(q):
        return ghl.get_blocked_slots(q[1], lo, hi, **({"user_id": q[0]} if q[0] else {}))
    with ThreadPoolExecutor(5) as several:
        answers = list(several.map(ask, _gray_questions()))      # an error in one is raised
    for evs in answers:
        for ev, start, end, _t in _our_blocks(evs):
            out[ev["id"]] = (ev, start, end)
    return out


def moved_blocks(ghl):
    """One look at the gray times in GHL. Returns the appointments whose block was moved there, noted as "to" (then
    gray_block_event moves each in Open Dental). An error reading GHL is raised: nothing is concluded from half a list."""
    if not config.CALENDAR_MAP or not getattr(config, "GRAY_BLOCK_MOVES", True):
        return []
    if not _state()["od"]:
        return []
    asked, seen = time.time(), _gray_times(ghl)
    today, back = clinic_time.day(), []
    with handlers.LOCK:
        st = _state()
        if any((st.get("shift") or {}).values()) or st.get("zone", _zone_text()) != _zone_text():
            return []                          # the clinic's time zone was changed: its blocks are being put right
        began = _still.pop("began", None)
        before, moved, dirty = dict(_still), {}, False
        _still.clear()
        _still["began"] = True
        for key, v in st["od"].items():
            if v.get("block_id") not in seen or v["start"][:10] < today:
                continue                       # deleted there, or a day that's over: nothing to follow
            ev, start, end = seen[v["block_id"]]
            place, home = _gray_place(ev), v.get("home")
            on = v["calendar_id"]
            if place and home == "chair" and place.get("op") not in (None, "") and str(place["op"]) != ANY_CHAIR:
                on = place["ghl_calendar_id"]
            now = [_fmt(start), _fmt(end), on]
            if now == [v["start"], v["end"], v["calendar_id"]]:
                here = "chair" if place and place["ghl_calendar_id"] == v["calendar_id"] else home or "time"
                _backed.pop(key, None)
                if v.pop("to", None) or here != home:
                    v["home"], dirty = here, True      # (a "to" here: put back in GHL before Open Dental could be changed)
            elif now == v.get("to"):
                continue
            elif not home:
                if asked - _touched.get(key, 0) >= GRAY_SETTLE and _backed.get(key, 0) < GRAY_BACK:
                    _backed[key] = _backed.get(key, 0) + 1
                    back.append(key)
            else:
                _still[key] = now
                if before.get(key) == now:
                    moved[key] = now
        many = len([k for k in _still if k != "began"]) > GRAY_MANY
        if many:
            if not _many[0]:
                log(f"WARNING: {len(_still) - 1} gray times are somewhere else in GHL at once. That's no person, so nothing "
                    f"is moved in the practice system.")
                problems.record("failed", "gray_many", key="failed:gray_many", about={"job": "gray_many"})
        elif _many[0] or not began:
            problems.resolve("failed:gray_many")
        _many[0] = many
        for key, to in ({} if many else moved).items():
            st["od"][key]["to"], dirty = to, True
            _still.pop(key, None)
        if dirty:
            _save(BLOCKS_FILE, st)
        # A move noted before a restart is taken up again
        todo = [k for k, v in st["od"].items() if v.get("to") and (not began or (k in moved and not many))]
    for key in back:
        put_block_back(key, ghl)
    return todo


_many = [False]


def _gray_questions():
    """What one look asks GHL: (team member, None) or (None, calendar), each once."""
    return list(dict.fromkeys((c.get("ghl_user_id") or None, None if c.get("ghl_user_id") else c["ghl_calendar_id"])
                              for c in config.CALENDAR_MAP))


def gray_pause():
    """Seconds until the next look. GRAY_SOON when one is needed: a block was just seen somewhere else (the second look
    decides), or we just wrote one that GHL hasn't shown at its place yet (until then a drag of it can't be told apart).
    Else GRAY_EVERY, or 1 s per question; at night GRAY_NIGHT, or 3 s per question: about 62,000 questions a day at most
    (GHL allows 200,000 a day, and 100 in 10 s)."""
    now, od, n = time.time(), _state()["od"], len(_gray_questions())
    if (len(_still) > 1 and not _many[0]) or any(
            now - t < GRAY_SETTLE and k in od and not od[k].get("home") for k, t in list(_touched.items())):
        return max(GRAY_SOON, n / 5)
    return max(GRAY_EVERY, n) if GRAY_DAY[0] <= _now_local().hour < GRAY_DAY[1] else max(GRAY_NIGHT, 3 * n)


def put_block_back(key, ghl):
    """The block goes back to where its appointment is (our notes): Open Dental didn't take the move, or it's an old one."""
    with handlers.LOCK:
        st = _state()
        v = st["od"].get(str(key))
        if not v:
            return
        v.pop("to", None)
        v.pop("home", None)
        _save(BLOCKS_FILE, st)
        start, end = (datetime.strptime(v[x], "%Y-%m-%d %H:%M:%S") for x in ("start", "end"))
        _touched[str(key)] = time.time()
        try:
            ghl.update_block_slot(v["block_id"], v["calendar_id"], _iso(start), _iso(end), v.get("title") or BLOCK_TITLE,
                                  user_id=(calendar_by_id(v["calendar_id"]) or {}).get("ghl_user_id"))
            log(f"Calendar: the gray time of appointment {key} is back at {v['start']}, where the appointment is.")
        except Exception as e:                 # (its appointment's next change puts it right)
            log(f"Calendar: couldn't put the gray time of appointment {key} back: {str(e)[:150]}")


def gray_block_event(apt_num, od, ghl):
    """The gray time of this appointment was moved in GHL (moved_blocks): the appointment moves in Open Dental, with its
    length and chair. Onto a taken time too, like a booking moved in GHL (both stay). An error has .final = True when Open
    Dental refused: trying again makes no sense."""
    key = str(apt_num)
    with handlers.LOCK:
        st = _state()
        have = st["od"].get(key)
        if not have or not have.get("to"):
            return                             # done already, or put back in GHL meanwhile
        start, end, cal_id = have["to"]
        if start[:10] < clinic_time.day():
            log(f"Calendar: the gray time of appointment {key} was moved to a day that's over: not followed.")
            return put_block_back(key, ghl)
        try:
            appt = od.get_appointment(int(key))
        except requests.HTTPError as e:
            if _is_404(e):
                return _remove_block(key, st, ghl)
            raise
        appt = (appt[0] if appt else None) if isinstance(appt, list) else appt
        if not appt or appt.get("AptStatus") in config.NON_BLOCKING_APT_STATUSES or _undated(appt):
            return _remove_block(key, st, ghl)
        cal = calendar_for_op(appt.get("Op")) or {}
        is_at = [_fmt(x) for x in _od_span(appt)] + [cal.get("ghl_calendar_id")]
        if is_at != have["to"]:                # (it is when an earlier try went in and its answer got lost)
            if is_at != [have["start"], have["end"], have["calendar_id"]]:
                log(f"Calendar: appointment {key} was moved in GHL and in Open Dental at the same time: Open Dental's stays.")
                have.pop("to")
                _save(BLOCKS_FILE, st)
                return od_block_event(int(key), od, ghl)
            a, b, c, d = (datetime.strptime(x, "%Y-%m-%d %H:%M:%S") for x in (start, end, have["start"], have["end"]))
            what = {}
            if b - a != d - c:
                what["pattern"] = "X" * max(1, math.ceil((b - a).total_seconds() / 300))
            if cal_id != have["calendar_id"]:
                what["op"] = calendar_by_id(cal_id)["op"]
            try:
                od.update_appointment(int(key), start, **what)
            except requests.HTTPError as e:
                e.final = not _od_cannot_write(e) and getattr(e.response, "status_code", 500) in (400, 409, 422)
                raise
        have.update(start=start, end=end, calendar_id=cal_id)
        have.pop("to")
        _touched[key] = time.time()
        _save(BLOCKS_FILE, st)
        log(f"Calendar: the gray time of appointment {key} was moved in GHL -> the appointment is moved to {start} in Open Dental.")


def _follow_od_change(key, st, od, ghl):
    """A GHL-booked appointment was moved or resized in Open Dental: make the GHL
    booking show the same time and length."""
    for ev_id, v in st["ghl"].items():
        if str(v.get("apt_num")) != key:
            continue
        try:
            appt = od.get_appointment(int(key))
        except requests.HTTPError as e:
            if _is_404(e):
                # deleted in Open Dental (e.g. while the server was off): free the booking
                log(f"Calendar: appointment {key} no longer exists in Open Dental -> deleting GHL booking {ev_id}.")
                handlers.od_appointment_deleted(int(key), ghl)
                od_block_deleted(key, ghl)
                return
            raise
        if isinstance(appt, list):
            appt = appt[0] if appt else None
        if not appt or appt.get("AptStatus") in config.NON_BLOCKING_APT_STATUSES or _undated(appt):
            return
        if v.get("noshow"):
            # it was shown as No Show; the appointment is back on the book -> confirmed again
            ghl.set_calendar_appointment_status(ev_id, "confirmed")
            v.pop("noshow", None)
            _save(BLOCKS_FILE, st)
            log(f"Calendar: appointment {key} is scheduled again -> GHL booking {ev_id} back to confirmed.")
        start, end = _od_span(appt)
        span = (_fmt(start), _fmt(end))
        # The chair may have changed too (moved to another operatory): the booking follows to that calendar.
        new_cal = calendar_for_op(appt.get("Op"))
        chair_moved = bool(new_cal) and new_cal["ghl_calendar_id"] != v.get("calendar_id")
        if (v["start"], v["end"]) == span and not chair_moved:
            return
        cal = (new_cal if chair_moved else calendar_by_id(v.get("calendar_id"))) or new_cal or {}
        ghl.update_calendar_appointment_time(
            ev_id, cal.get("ghl_calendar_id") or v.get("calendar_id"), _iso(start), _iso(end),
            user_id=cal.get("ghl_user_id"))
        v.update(start=span[0], end=span[1])
        if chair_moved:
            v["calendar_id"] = new_cal["ghl_calendar_id"]
        _save(BLOCKS_FILE, st)  # saved first: GHL's echo then sees nothing new
        log(f"Calendar: appointment {key} changed in Open Dental -> GHL booking {ev_id} now {span[0]} - {span[1][11:]}"
            + (f" on calendar op {appt.get('Op')}." if chair_moved else "."))
        return


def _remove_block(key, st, ghl):
    have = st["od"].get(key)
    if not have:
        return
    try:
        ghl.delete_calendar_event(have["block_id"])
    except requests.HTTPError as e:
        if not _is_404(e):
            raise
    st["od"].pop(key, None)
    _save(BLOCKS_FILE, st)
    log(f"Calendar: appointment {key} gone -> its blocked slot removed, the time is bookable again.")


def od_block_deleted(apt_num, ghl):
    with handlers.LOCK:
        st = _state()
        _remove_block(str(apt_num), st, ghl)
        # A GHL-booked appointment deleted in Open Dental is DELETED from the GHL calendar too (not left behind
        # as a struck-through "cancelled" booking).
        for ev_id, v in list(st["ghl"].items()):
            if str(v.get("apt_num")) == str(apt_num):
                st["ghl"].pop(ev_id)
                _save(BLOCKS_FILE, st)   # saved first: GHL's echo of the deletion then finds nothing to do
                try:
                    ghl.delete_calendar_event(ev_id)
                    log(f"Calendar: appointment {apt_num} deleted in Open Dental -> GHL booking {ev_id} deleted.")
                except requests.HTTPError as e:
                    if _is_404(e):
                        continue
                    log(f"Calendar: couldn't delete GHL booking {ev_id} ({e}); cancelling it instead.")
                    try:
                        ghl.set_calendar_appointment_status(ev_id, "cancelled")
                    except requests.HTTPError as e2:
                        if not _is_404(e2):
                            raise


def booking_missed(apt_num, ghl):
    """Open Dental marked the appointment Missed (Break Appointment > Missed): the matching booking on
    the GHL calendar is set to "No Show", so both calendars say the same."""
    with handlers.LOCK:
        st = _state()
        for ev_id, v in st["ghl"].items():
            if str(v.get("apt_num")) == str(apt_num) and not v.get("noshow"):
                v["noshow"] = True
                _save(BLOCKS_FILE, st)  # saved first: GHL's echo then sees nothing new
                ghl.set_calendar_appointment_status(ev_id, "noshow")
                log(f"Calendar: appointment {apt_num} marked Missed in Open Dental -> GHL booking {ev_id} set to No Show.")
                return True
    return False


def booking_cancelled(apt_num, ghl):
    """Open Dental marked the appointment Cancelled (Break Appointment > Cancelled): the matching booking on
    the GHL calendar is cancelled too, which frees the slot there."""
    with handlers.LOCK:
        st = _state()
        for ev_id, v in list(st["ghl"].items()):
            if str(v.get("apt_num")) == str(apt_num):
                st["ghl"].pop(ev_id)
                _save(BLOCKS_FILE, st)  # saved first: GHL's echo then finds nothing to cancel in Open Dental
                try:
                    ghl.set_calendar_appointment_status(ev_id, "cancelled")
                except requests.HTTPError as e:
                    if not _is_404(e):
                        raise
                log(f"Calendar: appointment {apt_num} cancelled in Open Dental -> GHL booking {ev_id} cancelled.")
                return True
    return False


handlers.ON_MISSED.append(booking_missed)
handlers.ON_CANCELLED.append(booking_cancelled)


# ── GHL -> Open Dental: book the appointment ────────────────────────

def _procedure_labels(opp, contact, ids):
    """Procedures picked on the booking form (a contact custom field) or already
    on the opportunity, as the full dropdown labels, e.g. "T1356 Exam - $55.00"."""
    field = rs.find_custom_field(config.GHL_CUSTOM_FIELD_PROCEDURES, opp or {}, contact, ids)
    if not field:
        return []
    for name in ("fieldValueArray", "fieldValue", "value", "fieldValueString"):
        val = field.get(name)
        if val in (None, "", []):
            continue
        labels = val if isinstance(val, list) else [val]
        return list(dict.fromkeys(str(x) for x in labels if str(x).strip()))
    return []


def _type_codes(title):
    """The procedure codes of the online booking type this GHL booking was made as (SCHEDULER_TYPES "codes", matched
    by the booking's title, which the booking form sets to the type's name). [] if none."""
    want = str(title or "").strip().lower()
    for t in getattr(config, "SCHEDULER_TYPES", None) or []:
        if want and str(t.get("name", "")).strip().lower() == want:
            codes = t.get("codes") or ([t["code"]] if t.get("code") else [])
            return [str(c).strip() for c in codes if str(c).strip()]
    return []


def _booking_note(ev, labels, staff):
    """What the front desk reads on the appointment (Oryx, Dec 31): "Booked online: Dental Implants". Only the name of one of the
    clinic's own services or procedures: another title can hold a patient's name (GHL's own booking page writes it there)."""
    title = str(ev.get("title") or "").strip()
    known = [str(t.get("name", "")).strip() for t in getattr(config, "SCHEDULER_TYPES", None) or []]
    what = ", ".join(re.split(r"\s+-\s+\$", l)[0].strip() for l in labels) or next((n for n in known if n and n.lower() == title.lower()), "")
    return (("Booked in GHL" if staff else "Booked online") + (f": {what}" if what else ""))[:100]


def _label_fee(label):
    m = re.search(r"\$\s*([\d,]+(?:\.\d+)?)", label)
    return float(m.group(1).replace(",", "")) if m else 0.0


def _card_after_booking(ghl, contact_id, status, labels, start):
    """The contact booked: their card (made when the lead came in) moves to
    Appointment Booked and shows the procedures and date. In the default
    VALUE_MODE "fees" the fees of the chosen procedures are added to the card's
    Value (VALUE_MODE "payments": no fee value). Existing patients stay in their own column (the
    Open Dental echo fills in their card)."""
    if status != "new" or not CARDS:
        return
    stage_id = config.GHL_STAGE_ID_NEW_APPOINTMENT
    m = handlers.load_map()
    opp = handlers._opportunity_for_contact(ghl, m, contact_id)
    ids = handlers.get_field_ids(ghl).get("opportunity", {})
    fields = []
    proc_id = ids.get(handlers._field_key("GHL_CUSTOM_FIELD_PROCEDURES", "procedures"))
    appt_id = ids.get(handlers._field_key("GHL_CUSTOM_FIELD_APPT_DATETIME", "appointment_date_time"))
    if labels and proc_id:
        unavailable = ghl.ensure_dropdown_options(proc_id, labels) or []
        fields.append({"id": proc_id, "field_value": [l for l in labels if l not in unavailable]})
    if appt_id:
        fields.append({"id": appt_id, "field_value": _fmt(start)[:16]})
    total = 0.0  # booked is worth $0: fees are added when the patient arrives
    if not opp:
        ghl.create_opportunity(
            contact_id=contact_id, name=f"Appointment - {_fmt(start)[:16]}",
            monetary_value=total, source="GHL calendar", custom_fields=fields or None,
        )
        log(f"Calendar: no card existed -> created one in Appointment Booked (value ${total:.2f}).")
        return
    # (value stays $0; the fees are added once the patient arrives in Open Dental)
    moved = handlers.move_forward(ghl, opp, stage_id, custom_fields=fields or None)
    log(f"Calendar: card {opp['id']} " + ("moved to Appointment Booked." if moved else "updated."))


def _new_chair(have, cal, od):
    """(Dec 29, Patrice) The booking is on another chair's calendar in GHL now: the chair its appointment goes to, or None
    (the same calendar, one that isn't a single chair's, or the appointment is in that chair already)."""
    if cal["ghl_calendar_id"] == have.get("calendar_id") or cal.get("op") in (None, "") or str(cal.get("op")) == ANY_CHAIR:
        return None
    a = od.get_appointment(int(have["apt_num"]))
    a = (a[0] if a else {}) if isinstance(a, list) else (a or {})
    return None if str(a.get("Op")) == str(cal["op"]) else cal["op"]


def _by_staff(ev):
    """(Dec 29, Patrice: "if the clinic made it by hand, they want it that way") Did somebody of the clinic book this in GHL
    (its calendar or another page, or GHL's phone app)? Not a patient (the booking form, GHL's own booking page) and not a
    workflow. GHL says so on every booking: createdBy {source, userId}. Not said = not known = no."""
    by = ev.get("createdBy") if isinstance(ev.get("createdBy"), dict) else {}
    source = str(by.get("source") or "").strip().lower()
    return source.endswith("_page") or source == "mobile_app"


def _event_status(ev):
    return str(ev.get("appointmentStatus") or ev.get("status") or "").lower()


def _same_person(od, appt, first, last):
    """True if the patient of this Open Dental appointment has this first and last name (case ignored)."""
    if not (first or "").strip() or not (last or "").strip():
        return False
    try:
        p = od.get_patient(appt.get("PatNum")) or {}
    except Exception:
        return False
    if isinstance(p, list):
        p = p[0] if p else {}
    return (str(p.get("FName", "")).strip().lower() == first.strip().lower()
            and str(p.get("LName", "")).strip().lower() == last.strip().lower())


def ghl_appointment_event(event_id, ghl, od):
    """A GHL calendar appointment was booked, moved or cancelled."""
    import chair_rules
    if not event_id:
        return
    with handlers.LOCK:
        began = time.time()
        _put_zone_right(ghl, event_id=event_id)
        st = _state()
        if any(v.get("block_id") == event_id for v in st["od"].values()):
            return  # our own blocked slot echoing back
        try:
            ev = ghl.get_calendar_appointment(event_id)
        except requests.HTTPError as e:
            if _is_404(e):
                return _ghl_cancelled(event_id, st, od, "deleted in GHL")
            raise
        contact_id = ev.get("contactId")
        if not contact_id or str(ev.get("title", "")).startswith(BLOCK_TITLE):
            return  # a blocked slot, not a patient booking
        status = _event_status(ev)
        if status in ("cancelled", "canceled", "invalid"):
            return _ghl_cancelled(event_id, st, od, f"status {status}", ghl)
        linked = st["ghl"].get(event_id)
        if status in ("noshow", "no_show", "no-show"):
            if linked:
                _ghl_no_show(event_id, linked, st, od, ghl)  # staff marked it "No Show" in GHL
            return
        if status in ("showed", "show"):
            if linked:
                _ghl_showed(event_id, linked, st, od, ghl)   # staff marked it "Showed" in GHL
            return
        if linked and status in ("confirmed", "new"):
            _ghl_back_to_open(event_id, linked, status, st, od)
        cal = calendar_by_id(ev.get("calendarId"))
        if not cal:
            log(f"Calendar: GHL calendar {ev.get('calendarId')} isn't in CALENDAR_MAP; ignoring booking {event_id}.")
            return
        start, end = _local(ev["startTime"]), _local(ev["endTime"])
        span = (_fmt(start), _fmt(end))
        have = st["ghl"].get(event_id)

        if have:  # already booked in Open Dental: maybe it was moved in GHL
            chair = _new_chair(have, cal, od)
            moved = (have["start"], have["end"]) != span or chair is not None
            if moved and have.pop("yields", None):
                _save(BLOCKS_FILE, st)   # the clinic gave it another time: it doesn't have to leave the schedule any more
            if (have.get("yields") or have.get("drop")) and _give_way(event_id, contact_id, od, ghl):
                return    # its time was taken by the front desk, and taking it off had failed before
            if not moved:
                return
            # (Dec 29, Patrice: "let the clinic do what it wants without changing their edits") Also onto a time that's taken:
            # it moves there, both stay, and the Problems page says so (od_overlap_guard). Before, it was cancelled.
            old_len = (datetime.strptime(have["end"], "%Y-%m-%d %H:%M:%S")
                       - datetime.strptime(have["start"], "%Y-%m-%d %H:%M:%S"))
            pattern = None
            if end - start != old_len:  # resized in GHL: Open Dental gets the new length too
                pattern = "X" * (max(5, math.ceil((end - start).total_seconds() / 300) * 5) // 5)
            what = dict({"pattern": pattern} if pattern else {}, **({"op": chair} if chair is not None else {}))
            od.update_appointment(int(have["apt_num"]), _fmt(start), **what)
            have.update(start=span[0], end=span[1])
            if chair is not None:
                have["calendar_id"] = cal["ghl_calendar_id"]
            _save(BLOCKS_FILE, st)
            log(f"Calendar: GHL booking {event_id} moved -> appointment {have['apt_num']} moved to {span[0]}"
                + (f", chair {chair}." if chair is not None else "."))
            return

        contact = _with_typed(contact_id, ghl.get_contact(contact_id))
        first, last = contact.get("firstName", ""), contact.get("lastName", "")
        ids_all = handlers.get_field_ids(ghl)
        try:
            overlaps = _active_overlaps(od, start, end)
            pat_known = _known_patient(od, contact_id, contact)
        except Exception as e:
            # Dec 20: the clinic's computer is off, so even this first read fails: the booking still gets its own
            # Problems entry with the patient's name, phone and email (not the general "a change made in GHL").
            if _od_cannot_write(e):
                _waiting(event_id, first, last, span[0][:16], contact, e)
            raise
        linked = {str(v.get("apt_num")) for v in st["ghl"].values()}
        twin = next((a for a in overlaps
                     if pat_known and str(a.get("PatNum")) == str(pat_known)
                     and str(a.get("Op")) == str(cal["op"]) and _od_span(a)[0] == start
                     and str(a.get("AptNum")) not in linked), None)
        if not twin:
            # The server may have forgotten who this contact is (a restart wipes its notes). The same chair, the
            # same start and a patient with the SAME NAME is still this booking's own appointment.
            for a in overlaps:
                if (str(a.get("Op")) == str(cal["op"]) and _od_span(a)[0] == start
                        and str(a.get("AptNum")) not in linked and _same_person(od, a, first, last)):
                    twin = a
                    break
        labels = _procedure_labels({}, contact, ids_all)
        if not labels:  # staff may have picked the procedures on the card instead
            try:
                labels = _procedure_labels(
                    handlers._opportunity_for_contact(ghl, handlers.load_map(), contact_id) or {},
                    {}, ids_all)
            except Exception as e:
                log(f"WARNING: couldn't read procedures from the card: {e}")
        if twin:
            # The patient already has exactly this appointment in Open Dental (made by staff, or a
            # retry of this very booking): this GHL booking IS that appointment. No second one.
            _booked_now(event_id, contact_id)
            apt_num = twin.get("AptNum")
            _remove_block(str(apt_num), st, ghl)
            st["ghl"][event_id] = {"apt_num": apt_num, "calendar_id": cal["ghl_calendar_id"],
                                   "start": span[0], "end": span[1], "status": status}
            _save(BLOCKS_FILE, st)
            if _give_way(event_id, contact_id, od, ghl):
                return          # saved by an earlier try whose answer got lost, and the front desk took the time meanwhile
            pat_num, pstatus, _c = handlers._resolve_patient(
                od, contact_id, first, last, contact.get("phone", ""), contact.get("email", ""),
                birthdate=contact.get("dateOfBirth"), ghl=ghl, tags=contact.get("tags"))
            try:
                _card_after_booking(ghl, contact_id, pstatus, labels, start)
            except Exception as e:
                log(f"WARNING: couldn't move the card for {first} {last}: {e}")
            log(f"Calendar: {first} {last} booked {span[0]} in GHL -> that is already appointment {apt_num} "
                f"in {PMS_NAME}: linked, no second appointment made.")
            return
        chair_taken = not chair_rules.double_ok(cal["op"]) and any(str(a.get("Op")) == str(cal["op"]) for a in overlaps)
        staff = _by_staff(ev)
        same = pat_known and any(str(a.get("PatNum")) == str(pat_known) for a in overlaps)
        if same or (chair_taken and not staff):
            ghl.set_calendar_appointment_status(event_id, "cancelled")
            log(f"Calendar: {first} {last} booked {span[0]} but the slot is taken in {PMS_NAME} "
                f"(same chair or the patient already has an appointment then) -> GHL booking cancelled.")
            # Its time was taken while it waited (Open Dental couldn't be written) or just now: the front desk calls.
            _tell_taken(event_id, span[0], "same" if same else "waited" if _was_waiting(event_id) else "just",
                        contact_id=contact_id, contact=contact)
            return

        # Link to the patient's record, or create it (only GHL bookings do this).
        picked = [l.split()[0] for l in labels] or _type_codes(ev.get("title"))
        codes = picked or [config.OPENDENTAL_DEFAULT_PROC_CODE]
        minutes = max(5, math.ceil((end - start).total_seconds() / 300) * 5)
        slot = {"prov_num": cal.get("prov", config.OPENDENTAL_DEFAULT_PROV_NUM), "op": cal["op"],
                "pattern": "X" * (minutes // 5)}
        def put_in(beside):
            with booking(od, _fmt(start), codes=codes, picked=picked, note=_booking_note(ev, labels, staff), beside=beside, **slot):
                pat_num, pstatus, created = handlers._resolve_patient(
                    od, contact_id, first, last, contact.get("phone", ""), contact.get("email", ""),
                    birthdate=contact.get("dateOfBirth"), ghl=ghl, tags=contact.get("tags"), looked=not pat_known,
                )
                log(f"Calendar: {first} {last} -> " + (f"new patient created in {PMS_NAME}." if created
                    else f"linked to their existing {PMS_NAME} record ({pstatus})."))
                return pat_num, pstatus, od.create_appointment(pat_num=pat_num, apt_datetime=_fmt(start),
                                                               is_new_patient=(pstatus == "new"), **slot)
        try:
            try:
                pat_num, pstatus, appt = put_in(chair_taken)
            except requests.HTTPError as e:
                if not staff or chair_taken or (getattr(e, "answer", None) or {}).get("result") != "taken":
                    raise
                pat_num, pstatus, appt = put_in(True)   # booked by hand in GHL, and the time was taken meanwhile: next to it
        except Exception as e:
            if (getattr(e, "answer", None) or {}).get("result") == "taken":
                # The front desk took the time while the program was adding this: it saw that right before Save (Dec 26).
                ghl.set_calendar_appointment_status(event_id, "cancelled")
                log(f"Calendar: {first} {last} booked {span[0]}, and that time was taken in {PMS_NAME} while it was being added "
                    f"-> no appointment made, GHL booking cancelled.")
                _tell_taken(event_id, span[0], "just", contact_id=contact_id, contact=contact)
                return
            if _od_cannot_write(e):
                _waiting(event_id, first, last, span[0][:16], contact, e)
            else:                       # refused: if every try is, the Problems screen says whose booking it is
                e.booking = {"when": span[0][:16], "patient": _who(first, last, contact), "contact": contact_id}
            raise
        _booked_now(event_id, contact_id)
        apt_num = appt.get("AptNum")
        took = time.time() - began
        st["ghl"][event_id] = {"apt_num": apt_num, "calendar_id": cal["ghl_calendar_id"],
                               "start": span[0], "end": span[1], "status": status, "ours": True, **({"staff": True} if staff else {})}
        _save(BLOCKS_FILE, st)  # saved BEFORE procedures, so the Open Dental echo is recognised
        if _give_way(event_id, contact_id, od, ghl):
            return              # the front desk took the time meanwhile
        apt_num = (_state()["ghl"].get(event_id) or {}).get("apt_num") or apt_num
        for code in ([] if whole_jobs(od) else dict.fromkeys(codes)):   # a whole booking has them already
            try:
                od.attach_procedure(pat_num, apt_num, code, proc_date=span[0][:10])
            except Exception as e:
                log(f"WARNING: appointment {apt_num} booked but procedure {code} failed: {e}")
        try:
            _card_after_booking(ghl, contact_id, pstatus, labels, start)
        except Exception as e:
            log(f"WARNING: couldn't move the card for {first} {last}: {e}")
        log(f"Calendar: {first} {last} booked {span[0]} in GHL -> appointment {apt_num} created in {PMS_NAME} "
            f"({took:.0f} s after the sync began).")


_OD_OUTAGE_TEXTS = ("an unexpected error occurred", "econnector is not running", "unable to process request")


def _od_cannot_write(e):
    """Open Dental can't be written right now (not answering, its eConnector / API Service down, the clinic's agent
    offline): the booking waits and is written later (the 15-minute catch-up)."""
    if isinstance(e, (requests.Timeout, requests.ConnectionError)):
        return True
    resp = getattr(e, "response", None)
    if isinstance(e, requests.HTTPError) and resp is not None:
        try:
            return any(t in (resp.text or "").lower() for t in _OD_OUTAGE_TEXTS)
        except Exception:
            return False
    return False


def _who(first, last, contact):
    """The patient of an online booking for the Problems screen: name, and how to reach them."""
    return {"name": f"{first} {last}".strip(), "detail": " / ".join(
        x for x in (contact.get("phone"), contact.get("email")) if x)}


def _with_typed(contact_id, contact):
    """The contact, with the phone / email typed on the booking form where GHL has none: another contact (a family member)
    has it, and GHL never saves one twice (scheduler._typed_only). What GHL does have always wins."""
    typed = (handlers.load_contacts().get(contact_id) or {}).get("typed") or {}
    return dict(contact or {}, **{k: v for k, v in typed.items() if v and not (contact or {}).get(k)})


def _booked_now(event_id, contact_id=None):
    """The online booking is in Open Dental: nothing left on the Problems screen about it, and what was typed on the form
    isn't needed any more."""
    contacts = handlers.load_contacts()
    if contact_id and "typed" in (contacts.get(contact_id) or {}):
        contacts[contact_id].pop("typed")
        handlers.save_contacts(contacts)
    problems.resolve(f"waiting:{event_id}")
    problems.resolve(f"failed:ghl_appt:{event_id}")


def _waiting(event_id, first, last, when, contact, why=""):
    """The online booking is in GHL but can't be written into Open Dental yet: on the Problems screen (front desk)."""
    problems.record("waiting", f"Online booking for {when} is saved in GHL but isn't in {PMS_NAME} yet ({PMS_NAME} "
                               f"can't be written right now). It's added automatically when it can be.",
                    key=f"waiting:{event_id}", patient=_who(first, last, contact),
                    about={"job": "ghl_appt", "new": True, "when": when, "contact": contact.get("id"), "reason": str(why)[:300]})


def _was_waiting(event_id):
    try:
        return f"waiting:{event_id}" in problems._load()
    except Exception:
        return False


_OD_CONFIRMATION = {"confirmed": "Confirmed", "new": "Unconfirmed"}


def _ghl_no_show(event_id, v, st, od, ghl):
    """GHL says No Show: the Open Dental appointment is broken as Missed and stays on the schedule
    (drawn with a cross through it), and a new patient's card moves to No Show / Missed Appt."""
    if v.get("noshow"):
        return  # already done (or it came from Open Dental in the first place)
    apt = int(v["apt_num"])
    handlers.no_show_marked_in_ghl(apt, ghl)  # the card
    m = handlers.load_map()
    if str(apt) in m:
        m[str(apt)]["sync_break"] = "missed"  # saved first: Open Dental's echo is not treated as a new break
        handlers.save_map(m)
    try:
        cur = od.get_appointment(apt)
        cur = cur[0] if isinstance(cur, list) and cur else cur
        if (cur or {}).get("AptStatus") not in ("Broken", "UnschedList"):
            od.break_appointment(apt, send_to_unscheduled_list=False, break_type="Missed")
            log(f"Calendar: GHL booking {event_id} marked No Show -> appointment {apt} crossed out (Missed) in Open Dental.")
    except requests.HTTPError as e:
        if not _is_404(e):
            if e.response is not None and e.response.status_code == 400:
                log(f"WARNING: Open Dental wouldn't break appointment {apt} as Missed: {e}")
            else:
                raise
    v["noshow"] = True
    v["status"] = "noshow"
    _save(BLOCKS_FILE, st)


def _ghl_showed(event_id, v, st, od, ghl):
    """GHL says Showed: Open Dental gets Arrived and the card moves to Treatment Started."""
    if v.get("showed"):
        return
    handlers.showed_marked_in_ghl(int(v["apt_num"]), od, ghl)
    v["showed"] = True
    v["status"] = "showed"
    _save(BLOCKS_FILE, st)


def _ghl_back_to_open(event_id, v, status, st, od):
    """The booking is Confirmed / Unconfirmed again in GHL: Open Dental's confirmation status follows
    (best effort). A visit that was set to Showed / No Show is only noted: Open Dental keeps what it has."""
    if v.get("noshow") or v.get("showed"):
        log(f"Calendar: GHL booking {event_id} is {status} again; Open Dental keeps the appointment as it is "
            f"(change it there if that was a mistake).")
        v.pop("noshow", None)
        v.pop("showed", None)
        v["status"] = status
        _save(BLOCKS_FILE, st)
        return
    if v.get("status") in (None, status):
        v["status"] = status
        return
    e = handlers.load_map().get(str(v["apt_num"])) or {}
    if e.get("arrived"):
        return  # never turn "Arrived" back
    try:
        od.set_confirmed(int(v["apt_num"]), _OD_CONFIRMATION[status])
        log(f"Calendar: GHL booking {event_id} is now {status} -> appointment {v['apt_num']} set to {_OD_CONFIRMATION[status]}.")
    except Exception as ex:
        log(f"WARNING: couldn't set {_OD_CONFIRMATION[status]} on appointment {v['apt_num']}: {ex}")
    v["status"] = status
    _save(BLOCKS_FILE, st)


def _ghl_cancelled(event_id, st, od, reason, ghl=None):
    """Cancelled in GHL: the appointment is cancelled in Open Dental. The booking is forgotten only once that's done (Dec 23):
    forgotten first, a cancellation Open Dental didn't take was never tried again, and its Problems entry went away."""
    have = st["ghl"].get(event_id)
    if not have:
        return
    apt = int(have["apt_num"])
    if ghl is not None and reason.startswith("status"):
        try:  # staff cancelled it in GHL: a new patient's card goes to No Show / Missed Appt, like a miss
            handlers._mark_no_show(apt, ghl, "cancelled in GHL")
        except Exception as e:
            log(f"WARNING: couldn't move the card after the GHL cancellation: {e}")
    said = f"cancelled in {PMS_NAME}"
    try:
        od.break_appointment(apt, break_type="Cancelled")
    except requests.HTTPError as e:
        over = "deleted" if _is_404(e) else _over_already(od, apt)
        if not over:
            raise          # tried again: by the server's own retries, then by the catch-up
        said = f"nothing to cancel, it's {over} in {PMS_NAME} already"
    st["ghl"].pop(event_id, None)
    _save(BLOCKS_FILE, st)
    problems.resolve(f"waiting:{event_id}")
    problems.resolve(f"failed:ghl_appt:{event_id}")
    log(f"Calendar: GHL booking {event_id} ({reason}) -> appointment {apt}: {said}.")


def _over_already(od, apt):
    """What an appointment is that doesn't stand on the schedule any more (broken, unscheduled, complete), else None."""
    try:
        a = od.get_appointment(apt)
    except Exception as e:
        return "deleted" if _is_404(e) else None
    a = (a[0] if a else {}) if isinstance(a, list) else a
    return {"Broken": "broken", "UnschedList": "on the Unscheduled List", "Complete": "complete"}.get((a or {}).get("AptStatus"))


# ── Catch-up: GHL bookings that never reached Open Dental ──────────

def _now_local():
    return clinic_time.now()


def _our_blocks(events):
    """[(event, start, end, title)] of the "Busy (Open Dental)" blocked slots among GHL events."""
    out = []
    for ev in events:
        t = str(ev.get("title", ""))
        if not ev.get("id") or ev.get("contactId") or not t.startswith(BLOCK_TITLE):
            continue
        try:
            out.append((ev, _local(ev["startTime"]), _local(ev["endTime"]), t))
        except (KeyError, ValueError):
            continue
    return out


def _clean_blocks(ghl, events, orphans):
    """Remove surplus blocked slots of ours. A slot that is already over is never touched.
      * identical copies (same calendar entry, start, end, title): one stays, preferably the one in our list;
      * orphans=True also removes a slot that nobody owns and nobody has a copy of. Only safe right after a
        COMPLETE pass over every Open Dental appointment (catch_up), because only then is "nobody owns it" true."""
    now = _now_local()
    with handlers.LOCK:      # no block can be half-created while we compare
        owned = {v.get("block_id") for v in _state()["od"].values()}
        groups = {}
        for ev, s, e, t in _our_blocks(events):
            if e > now:
                groups.setdefault((s, e, t), []).append(ev)
        for evs in groups.values():
            keep = next((x for x in evs if x["id"] in owned), None)
            if keep is None and not orphans:
                keep = evs[0]            # none owned yet: keep one, its appointment will claim it
            for ev in evs:
                if ev is keep or ev["id"] in owned:
                    continue
                try:
                    ghl.delete_calendar_event(ev["id"])
                    log(f"Calendar: removed a stray duplicate blocked slot ({ev.get('title')}).")
                except requests.HTTPError as e:
                    if not _is_404(e):
                        log(f"Calendar: couldn't remove stray block {ev['id']}: {e}")


def remove_orphan_blocks(ghl, days=60):
    """After a complete catch-up pass: remove coming blocked slots that belong to no Open Dental appointment."""
    if not getattr(config, "CLEAN_STRAY_BLOCKS", True):
        return
    now = datetime.now(timezone.utc)
    start_ms, end_ms = now.timestamp() * 1000, (now + timedelta(days=days)).timestamp() * 1000
    for cal in config.CALENDAR_MAP:
        try:
            _clean_blocks(ghl, _events_for(ghl, cal, start_ms, end_ms), orphans=True)
        except Exception as e:
            log(f"Calendar: couldn't check calendar {cal['ghl_calendar_id']} for leftover slots: {e}")


def catch_up_ghl(od, ghl, days=60):
    """Find GHL calendar bookings that have no Open Dental appointment yet (the
    server was off, the workflow didn't fire, or Open Dental timed out on every
    retry) and book them. Runs at startup and on the light timer."""
    if not config.CALENDAR_MAP:
        return
    _put_zone_right(ghl)
    now = datetime.now(timezone.utc)
    start_ms = (now - timedelta(hours=12)).timestamp() * 1000
    end_ms = (now + timedelta(days=days)).timestamp() * 1000
    for cal in config.CALENDAR_MAP:
        try:
            events = _events_for(ghl, cal, start_ms, end_ms)
        except Exception as e:
            log(f"Calendar catch-up (GHL bookings) failed for calendar {cal['ghl_calendar_id']}: {e}")
            continue
        if getattr(config, "CLEAN_STRAY_BLOCKS", True):
            _clean_blocks(ghl, events, orphans=False)   # only identical copies; never a slot nobody has copies of
        st = _state()
        ours = {v.get("block_id") for v in st["od"].values()}
        for ev in events:
            eid = ev.get("id")
            title = str(ev.get("title", ""))
            if (not eid or eid in st["ghl"] or eid in ours or not ev.get("contactId")
                    or title.startswith(BLOCK_TITLE)):
                continue
            if _event_status(ev) in ("cancelled", "canceled", "invalid", "noshow"):
                continue
            if ev.get("calendarId") and not calendar_by_id(ev.get("calendarId")):
                # Asked by team member, GHL also lists that person's bookings on OTHER calendars (e.g. the booking
                # form's own calendar, whose bookings the form already wrote into Open Dental): not ours to book.
                continue
            try:
                log(f"Calendar catch-up: GHL booking {eid} ({title}) has no Open Dental appointment yet -> booking it.")
                ghl_appointment_event(eid, ghl, od)
            except Exception as e:
                log(f"Calendar catch-up: GHL booking {eid} failed: {e}")

    # Bookings already linked whose time or length drifted apart: make them match.
    # One at a time, letting go of the lock in between: an online booking made meanwhile doesn't wait for all of them.
    today = clinic_time.day()
    for eid in list(_state()["ghl"]):
        with handlers.LOCK:
            v = _state()["ghl"].get(eid)
            if v:                                    # (it can be gone by now)
                _compare_linked(eid, v, today, od, ghl)


def _compare_linked(eid, v, today, od, ghl):
    e_ = handlers.load_map().get(str(v.get("apt_num")))
    if e_ and e_.get("noshow") and not v.get("noshow"):
        try:  # missed before this version: the booking still needs its No Show status
            booking_missed(v["apt_num"], ghl)
        except Exception as ex:
            log(f"Calendar catch-up: couldn't set No Show on booking {eid}: {ex}")
    if v.get("start", "")[:10] < today:
        return
    try:
        ghl_appointment_event(eid, ghl, od)           # moved/resized in GHL -> Open Dental
        _follow_od_change(str(v["apt_num"]), _state(), od, ghl)  # moved/resized in Open Dental -> GHL
    except requests.HTTPError as e:
        gone = False
        if _is_404(e):
            try:                       # which side said "not found"? ask Open Dental
                od.get_appointment(v["apt_num"])
            except requests.HTTPError as e2:
                gone = _is_404(e2)
        if gone:
            # The Open Dental appointment was deleted while we weren't
            # listening: free the GHL booking and update the card.
            log(f"Calendar catch-up: appointment {v['apt_num']} no longer exists in "
                f"Open Dental -> deleting GHL booking {eid}.")
            try:
                handlers.od_appointment_deleted(int(v["apt_num"]), ghl)
                od_block_deleted(v["apt_num"], ghl)
            except Exception as e3:
                log(f"Calendar catch-up: cleanup of booking {eid} failed: {e3}")
        else:
            log(f"Calendar catch-up: couldn't compare booking {eid}: {e}")
    except Exception as e:
        log(f"Calendar catch-up: couldn't compare booking {eid}: {e}")


# ── Startup catch-up ────────────────────────────────────────────────

def catch_up(od, ghl, days=60):
    """Block every upcoming Open Dental appointment that has no blocked slot yet."""
    if not config.CALENDAR_MAP:
        log("Calendar catch-up skipped: CALENDAR_MAP in config.py is empty.")
        return
    _put_zone_right(ghl)
    start = _now_local().strftime("%Y-%m-%d")                      # the CLINIC's today (the host runs in UTC)
    end = (_now_local() + timedelta(days=days)).strftime("%Y-%m-%d")
    appts = od.get_appointments(date_start=start, date_end=end)    # an error stops here: nothing is cleaned
    failures = 0
    try:
        report_overlaps(appts)
    except Exception as e:
        log(f"Calendar catch-up: overlap report failed: {e}")
    for a in appts:
        try:
            st = _state()
            k = str(a.get("AptNum"))
            known = (k in st["od"] or k in handlers.load_map()
                     or any(str(v.get("apt_num")) == k for v in st["ghl"].values()))
            if not known and od_overlap_guard(a.get("AptNum"), od, ghl):
                continue  # a newcomer on an already-taken slot
            od_block_event(a.get("AptNum"), od, ghl)
        except Exception as e:
            failures += 1
            log(f"Calendar catch-up: appointment {a.get('AptNum')} failed: {e}")
    catch_up_ghl(od, ghl, days=days)
    if failures == 0:
        remove_orphan_blocks(ghl, days=days)   # every appointment was just checked, so leftovers belong to none
    else:
        log("Calendar catch-up: some appointments failed, so leftover blocked slots are not removed this time.")
    try:
        overlap_sweep(od, ghl, days=days)
    except Exception as e:
        log(f"Calendar catch-up: overlap sweep failed: {e}")
    log("Calendar catch-up done.")
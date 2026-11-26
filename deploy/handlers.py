"""
Event handlers for the instant (webhook) sync between Open Dental and GHL.

Every function here handles ONE change and returns. Nothing polls (apart from
a light timer that only looks at payments and open leads).

LEADS, PATIENTS AND THE CARD
  A lead (website / ad / AI / phone) is a GHL contact with ONE opportunity
  card in a Lead stage. Nothing is created in Open Dental for a lead.
  contact_map.json remembers each contact:
    "lead"      not in Open Dental (yet). Waiting for the clinic.
    "new"       became a patient through us (their lead matched a patient the
                clinic added in Open Dental, or they booked from GHL and we
                created them). Their payments count as revenue.
    "existing"  was already in Open Dental before the lead came in. Gets the
                "Existing Patient" box (and column, if configured); no revenue.

  Card movement (forward only, never backwards):
    lead stages -> Appointment Booked   an appointment exists for the contact
                                        (booked in GHL, or added in Open Dental)
    Appointment Booked -> Treatment Started   the first real payment is recorded
  Existing patients stay in their own column.

  Card VALUE = the cumulative payments actually collected in Open Dental
  (payments minus refunds) for "new" patients. Creating a patient or an
  appointment adds no revenue; every later payment adds to the value.
  Payments don't fire Open Dental events, so they're re-checked on every
  appointment event for the patient and by a light timer.

  The ONLY time a patient is created in Open Dental is when a GHL calendar
  booking (or the tagged-opportunity booking) is made by someone who isn't
  there yet. Otherwise we only match existing patients, never duplicate them.

GHL -> Open Dental, for the contact's opportunity:
  - Appointment Date Time changed   -> the current appointment is moved
  - Procedures dropdown changed     -> procedures are attached / removed
  - status set to Lost / Abandoned  -> all its appointments are broken
  - opportunity DELETED in GHL      -> all its appointments are broken
  - tagged + dated                  -> a new appointment is booked

Open Dental -> GHL:
  - new appointment for a known contact -> attached to their existing card
  - appointment cancelled/deleted       -> the card is only closed when NO
                                           active appointment is left (cards of
                                           "new" patients just stay open)

LINKING: apt_map.json remembers which Open Dental appointment belongs to
which GHL opportunity. That is what makes update and delete possible and what
stops the two directions from echoing each other forever.
"""

import json
import os
import re
import sys
import threading
from datetime import datetime, timedelta

import requests

import config
import problems
import reverse_sync as rs

MAP_FILE = "apt_map.json"
CONTACTS_FILE = "contact_map.json"
LOCK = threading.RLock()

CANCELLED_APT_STATUSES = {"Broken", "UnschedList"}
# Not visits at all: a treatment plan's planned appointment (no time yet, Open Dental shows it as 00:00) and patient
# notes. They never get a contact, a card or a blocked slot; a card made for one earlier is left as it is.
IGNORED_APT_STATUSES = {"Planned", "PtNote", "PtNoteCompleted"}


def cards_for_existing():
    """CARDS_FOR_EXISTING_PATIENTS (default True): make a pipeline card for a patient the clinic already had
    before GoHighLevel knew them. False = the clinic's own patients get a CONTACT and their time is still blocked
    on the GHL calendar, but no card, so the pipeline stays a marketing pipeline. If one of them later reaches
    GHL (a form, a tracked call), the card GHL makes is moved to the Existing Patient column as usual."""
    return bool(getattr(config, "CARDS_FOR_EXISTING_PATIENTS", True))
CLOSED_OPP_STATUSES = {"lost", "abandoned"}


def _pms_sync_label():
    """What a card says when the clinic has no patient source for the patient: "Open Dental Sync" or "Oryx Sync",
    whichever system the card actually came from. (Every card used to say "Open Dental Sync", including an
    Oryx clinic's.)"""
    try:
        import pms
        return f"{pms.capabilities().label} Sync"
    except Exception:
        return "Open Dental Sync"


def _patient_source(od, pat_num):
    """The PATIENT SOURCE the practice management system records for this patient ("Google search", "Instagram",
    "Friend or family"), or "". Never raises: a missing source must never stop an appointment from syncing.
    (Not "referral": a referral is a dentist sending a patient to another dentist.)"""
    try:
        fn = getattr(od, "patient_source_of", None)
        return str(fn(pat_num) or "").strip()[:255] if callable(fn) else ""
    except Exception as e:
        log(f"WARNING: couldn't read the patient source of patient {pat_num}: {str(e)[:120]}")
        return ""


def _card_source(od, pat_num):
    """What goes in the card's Source in GHL -- what the clinic's own reporting attributes it to.

    The PATIENT SOURCE when the practice management system has one: then the pipeline shows real channels next to
    the Phone Call and Website Form cards GHL makes itself, instead of every card naming this program.
    Falls back to the PMS label when the clinic didn't ask. Off with "CFG_CARD_SOURCE_FROM_PMS": false."""
    if not bool(getattr(config, "CARD_SOURCE_FROM_PMS", True)):
        return _pms_sync_label()
    # GHL's own reporting groups by this string, so it is kept exactly as the clinic typed it, only trimmed.
    return _patient_source(od, pat_num) or _pms_sync_label()


# A contact source that would start a clinic's "Contact Created / Lead Source is ..." DM workflow: never written.
WORKFLOW_SOURCES = {"instagram dm", "facebook dm"}


def _sync_contact_source(ghl, od, contact_id, pat_num):
    """Put the PATIENT SOURCE on the GHL contact's Source too. Only when the contact's source is empty or one this
    program wrote: a lead's own attribution (a form, an ad, a call) is never replaced. Remembered per contact, so
    it costs GHL one look per contact, not one per appointment change. Never raises."""
    if not bool(getattr(config, "CARD_SOURCE_FROM_PMS", True)) or not contact_id:
        return
    src = _patient_source(od, pat_num)
    if not src or src.lower() in WORKFLOW_SOURCES:
        return
    contacts = load_contacts()
    known = contacts.get(contact_id) or {}
    if known.get("patient_source") == src:
        return
    try:
        if ghl.set_contact_source(contact_id, src):
            log(f"Contact {contact_id}: Source set to the patient source '{src}'.")
    except Exception as e:
        log(f"WARNING: couldn't set the patient source on contact {contact_id}: {str(e)[:120]}")
        return
    contacts = load_contacts()
    if contact_id in contacts:      # remembered once the contact is linked (never a bare entry of its own)
        contacts[contact_id]["patient_source"] = src
        save_contacts(contacts)


def log(msg):
    print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}", flush=True)


# ── State ───────────────────────────────────────────────────────────

def _load(path):
    if os.path.exists(path):
        with open(path) as f:
            return json.load(f)
    return {}


def _save(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)


def load_map():
    return _load(MAP_FILE)


def save_map(m):
    _save(MAP_FILE, m)


def load_contacts():
    """contact_id -> {"status": "lead" | "new" | "existing", "pat_num": N,
    "counted_payments": {PayNum: amount}, "paid_total": float}"""
    return _load(CONTACTS_FILE)


def save_contacts(c):
    _save(CONTACTS_FILE, c)


def synced_apt_nums():
    if os.path.exists(config.STATE_FILE):
        with open(config.STATE_FILE) as f:
            return set(json.load(f).get("synced_apt_nums", []))
    return set()


def _opp_id_from(result):
    if not isinstance(result, dict):
        return None
    return (result.get("opportunity") or {}).get("id") or result.get("id")


def _opp_name(first, last, apt_dt):
    return f"Appointment - {first} {last} - {apt_dt}"


def _is_404(e):
    return isinstance(e, requests.HTTPError) and e.response is not None and e.response.status_code == 404


# ── Appointments linked to one opportunity ──────────────────────────

def _entries(m, opp_id):
    return [(k, e) for k, e in m.items() if e.get("opp_id") == opp_id]


def _active(m, opp_id):
    return [(k, e) for k, e in _entries(m, opp_id) if not e.get("cancelled")]


def _entry_dt(e):
    return _norm_dt(e.get("datetime")) or _norm_dt(e.get("ghl_dt")) or ""


def _current_key(m, opp_id):
    """The latest active appointment on this opportunity (None if none)."""
    act = _active(m, opp_id)
    if not act:
        return None
    return max(act, key=lambda ke: (_entry_dt(ke[1]), int(ke[0])))[0]


def fees_mode():
    """VALUE_MODE "fees" (default): the card Value is the total of the fees of the
    procedures chosen for the contact's appointments (stacking, existing patients
    excluded). "payments": the Value is the cumulative payments collected in
    Open Dental instead."""
    return getattr(config, "VALUE_MODE", "fees") != "payments"


# ── Patient status kept in GHL (so a restart never forgets it) ──────
# The server's own notes (contact_map.json) are lost whenever the host wipes its files. The status is therefore
# also written as a tag on the GHL contact, and read back from there whenever the notes don't have it.

def _status_tag(status):
    return {"lead": getattr(config, "GHL_TAG_LEAD", "od lead"),
            "new": getattr(config, "GHL_TAG_NEW_PATIENT", "od new patient"),
            "existing": getattr(config, "GHL_TAG_EXISTING_PATIENT", "od existing patient")}.get(status)


_DEFAULT_STATUS_TAGS = {"lead": "od lead", "new": "od new patient", "existing": "od existing patient"}


def _tagged_statuses(tags):
    """The statuses a contact's tags show. A clinic can rename the tags (CFG_GHL_TAG_LEAD / CFG_GHL_TAG_NEW_PATIENT /
    CFG_GHL_TAG_EXISTING_PATIENT); the original "od ..." names are still recognised, so no contact loses its status."""
    have = {str(t).strip().lower() for t in (tags or [])}
    return {st for st in ("lead", "new", "existing")
            if str(_status_tag(st) or "").strip().lower() in have or _DEFAULT_STATUS_TAGS[st] in have}


def _merge_status(local, tagged):
    """What the patient really is, from our notes (local) and the contact's tags (tagged, a set).
    Once a lead or a new patient, always a new patient: the tags of a lead or new patient win over a note saying
    "existing" (that note is what a restart produces when a new patient is found already in Open Dental)."""
    if "new" in tagged:
        return "new"
    if "lead" in tagged:
        return "new" if local in ("new", "existing") else (local or "lead")
    if "existing" in tagged:
        return local or "existing"
    return local


def remember_status(ghl, contact_id, status, tags=None):
    """Write the status as a tag on the GHL contact (skipped when tags shows it's already there)."""
    tag = _status_tag(status)
    if not tag or ghl is None or not contact_id or not hasattr(ghl, "add_contact_tags"):
        return
    if tags is not None and status in _tagged_statuses(tags):
        return
    try:
        ghl.add_contact_tags(contact_id, [tag])
    except Exception as e:
        log(f"WARNING: couldn't tag contact {contact_id} '{tag}' ({e}); the status is only in the server's notes.")


def contact_status(ghl, contact_id, tags=None):
    """lead / new / existing for a contact: our notes, corrected or restored from the contact's tags in GHL.
    Saves what it found, so the notes are right again after a restart."""
    contacts = load_contacts()
    known = contacts.get(contact_id) or {}
    local = known.get("status")
    if tags is None and ghl is not None and contact_id:
        try:
            tags = (ghl.get_contact(contact_id) or {}).get("tags")
        except Exception:
            tags = None
    if tags is None:
        return local
    merged = _merge_status(local, _tagged_statuses(tags))
    if merged and merged != local:
        known["status"] = merged
        if merged == "new":
            known.setdefault("since", datetime.now().strftime("%Y-%m-%d"))   # the day we learned it's a win
        contacts[contact_id] = known
        save_contacts(contacts)
        log(f"Contact {contact_id}: status restored from GHL -> {merged} (the server's notes said {local or 'nothing'}).")
    if merged:
        remember_status(ghl, contact_id, merged, tags)
    return merged


# ── Card value worked out from Open Dental itself ───────────────────

def _arrived_total_from_od(od, m, opp_id, opp):
    """Total fees of every arrived (or Complete) appointment, since the card was made, of the new patient(s) on
    this card, read from Open Dental. It doesn't depend on the server's notes, so a restart can neither count a visit
    twice nor forget one. None when it can't be worked out (the caller then uses the notes)."""
    if od is None or not opp:
        return None
    pats = {str(e.get("pat_num")) for _, e in _entries(m, opp_id) if e.get("pat_num") and e.get("count_value", True)}
    if not pats:
        return None
    from datetime import date, timedelta
    since = str((opp or {}).get("createdAt") or (opp or {}).get("dateAdded") or "")[:10]
    try:
        date.fromisoformat(since)
    except ValueError:
        since = (date.today() - timedelta(days=365)).isoformat()
    linked = [str(_entry_dt(e))[:10] for _, e in _entries(m, opp_id) if _entry_dt(e)]
    if linked and min(linked) < since:
        since = min(linked)   # a visit already linked to this card always counts, whatever the card's date
    until = (date.today() + timedelta(days=400)).isoformat()
    try:
        seen, total = set(), 0.0
        for pat in pats:
            offset = 0
            while True:
                try:
                    page = od.get_appointments(date_start=since, date_end=until, offset=offset, pat_num=int(pat))
                except TypeError:   # an Open Dental client without the patient filter
                    page = od.get_appointments(date_start=since, date_end=until, offset=offset)
                page = page if isinstance(page, list) else []
                for a in page:
                    num = a.get("AptNum")
                    if (str(a.get("PatNum")) != pat or num in seen or str(a.get("AptDateTime", ""))[:10] < since
                            or a.get("AptStatus") in CANCELLED_APT_STATUSES or not _trigger_reached(a)):
                        continue
                    seen.add(num)
                    total += sum(float(p.get("ProcFee", 0) or 0) for p in od.get_procedures_for_appointment(num))
                if len(page) < 100:
                    break
                offset += 100
        return round(total, 2)
    except Exception as e:
        log(f"WARNING: couldn't add up the arrived visits from Open Dental ({e}); using the server's notes.")
        return None


def _value_after_arrivals(m, opp_id, current, od=None, opp=None):
    """The card's Value once patients have arrived: the TOTAL of the fees of the card's arrived
    appointments (a $100 visit, then a $50 visit arrives -> $150). It is a total worked out
    from the appointments, never "what the card holds + this fee": adding to the card's current
    Value counted the same visit again every time the server restarted and forgot it had counted it
    (one $192 visit showed $960 after five restarts). Returns None when nothing arrived yet or the Value
    is already right, so it is never reset to 0."""
    total, any_arrived = 0.0, False
    for _, e in _active(m, opp_id):
        if e.get("arrived") and e.get("count_value", True):
            fee = float(e.get("fee") or 0)
            total += fee
            e["counted_fee"] = fee
            any_arrived = True
    if fees_mode():
        od_total = _arrived_total_from_od(od, m, opp_id, opp)
        if od_total is not None and (od_total > 0 or any_arrived):
            # Both are totals of real arrived visits (neither can count a visit twice); the notes may have lost
            # some after a restart, Open Dental may not show one the notes have: the larger is the complete one.
            total, any_arrived = max(od_total, total), True
    if not any_arrived:
        return None
    total = round(total, 2)
    if total <= 0 and float(current or 0) > 0:
        return None   # never reset a card to 0
    return None if total == round(float(current or 0), 2) else total


STAGE_SETTINGS = ("GHL_STAGE_ID_NEW_APPOINTMENT", "GHL_STAGE_ID_TREATMENT_STARTED", "GHL_STAGE_ID_EXISTING_PATIENT",
                  "GHL_STAGE_ID_NO_SHOW")


def check_stage_settings(ghl):
    """At start-up: each stage setting must be a stage of GHL_PIPELINE_ID. A wrong one (e.g. another clinic's id
    left in config.py) is named in the log, instead of only failing later with GHL's "stageId must be one of"."""
    try:
        order = list(ghl.get_pipeline_stage_ids(config.GHL_PIPELINE_ID) or [])
    except Exception as e:
        log(f"Stage check: couldn't read pipeline {config.GHL_PIPELINE_ID} ({str(e)[:150]}).")
        return False
    if not order:
        log(f"WARNING: Stage check: pipeline GHL_PIPELINE_ID = {config.GHL_PIPELINE_ID} wasn't found in this GHL "
            f"location (or has no stages).")
        return False
    ok = True
    for name in STAGE_SETTINGS:
        val = str(getattr(config, name, "") or "")
        if not val:
            log(f"Stage check: {name} is not set.")
        elif val in order:
            log(f"Stage check: {name} = {val} OK.")
        else:
            ok = False
            log(f"WARNING: Stage check: {name} = {val} is NOT a stage of pipeline {config.GHL_PIPELINE_ID}. "
                f"Cards can't be moved there. Set CFG_{name} in this clinic's settings (CFG_ wins over config.py).")
    return ok


def _no_show_stage():
    return getattr(config, "GHL_STAGE_ID_NO_SHOW", "") or ""


def _stage_order(ghl):
    try:
        return list(ghl.get_pipeline_stage_ids(config.GHL_PIPELINE_ID))
    except Exception as e:
        log(f"WARNING: couldn't read the pipeline's stage order: {e}")
        return []


def _should_move(ghl, opp, stage_id):
    """True if the card should move to stage_id: never backwards."""
    cur = (opp or {}).get("pipelineStageId")
    if not stage_id or cur == stage_id:
        return False
    if _no_show_stage() and cur == _no_show_stage():
        return True  # a no-show who re-books or turns up late may leave that column
    order = _stage_order(ghl)
    if cur in order and stage_id in order and order.index(cur) > order.index(stage_id):
        return False
    return True


def move_forward(ghl, opp, stage_id, **update):
    """Move the card to stage_id if that's forward (plus any other update
    fields). Returns True if the stage changed."""
    move = _should_move(ghl, opp, stage_id)
    if move or any(v for v in update.values()):
        if move and _in_other_pipeline(opp):
            update["pipeline_id"] = config.GHL_PIPELINE_ID   # back from a follow-up pipeline into the main one
        ghl.update_opportunity(opp["id"], stage_id=stage_id if move else None, **update)
        if move:
            opp["pipelineStageId"] = stage_id
            if update.get("pipeline_id"):
                opp["pipelineId"] = config.GHL_PIPELINE_ID
                log(f"Opportunity {opp['id']} moved back from a follow-up pipeline into the main pipeline.")
    return move


def _in_other_pipeline(opp):
    pid = (opp or {}).get("pipelineId")
    return bool(pid) and pid != config.GHL_PIPELINE_ID


def _in_lead_stage(ghl, opp):
    """True while the card still sits before Appointment Booked."""
    order = _stage_order(ghl)
    cur = (opp or {}).get("pipelineStageId")
    target = config.GHL_STAGE_ID_NEW_APPOINTMENT
    return cur in order and target in order and order.index(cur) < order.index(target)


def _is_past(entry):
    dt = _entry_dt(entry)
    return bool(dt) and dt < datetime.now().strftime("%Y-%m-%d %H:%M:%S")


APT_FMT = "%Y-%m-%d %H:%M:%S"


def _apt_span(a):
    """(start, end) of an Open Dental appointment, or None. One Pattern character = 5 minutes."""
    try:
        start = datetime.strptime(str(a.get("AptDateTime") or "")[:19], APT_FMT)
    except ValueError:
        return None
    pat = a.get("Pattern")
    return start, start + timedelta(minutes=5 * len(pat) if pat else 60)


def _default_minutes():
    return 5 * len(getattr(config, "OPENDENTAL_DEFAULT_APPT_PATTERN", "//XXXXXXXX//"))


def _patient_overlaps(od, pat_num, apt_datetime):
    """[(appointment, start)] of this patient's ACTIVE appointments that overlap a new one
    starting at apt_datetime. Used so one patient never gets two appointments in the same slot."""
    try:
        start = datetime.strptime(apt_datetime[:19], APT_FMT)
    except ValueError:
        return []
    end = start + timedelta(minutes=_default_minutes())
    out = []
    for a in od.get_appointments(date_start=start.strftime("%Y-%m-%d"), date_end=end.strftime("%Y-%m-%d")):
        if str(a.get("PatNum")) != str(pat_num) or a.get("AptStatus") in config.NON_BLOCKING_APT_STATUSES:
            continue
        span = _apt_span(a)
        if span and start < span[1] and end > span[0]:
            out.append((a, span[0]))
    return out


def _ghl_booked_apts():
    """AptNums that were booked from a GHL calendar booking (calendar_sync's block_map.json)."""
    cs = sys.modules.get("calendar_sync")
    path = getattr(cs, "BLOCKS_FILE", "block_map.json")
    return {str(v.get("apt_num")) for v in (_load(path).get("ghl") or {}).values()}


# ── Open Dental -> GHL ──────────────────────────────────────────────

def _field_key(config_name, default):
    return (getattr(config, config_name, default) or default).split(".", 1)[-1]


def _existing_label():
    return getattr(config, "GHL_EXISTING_PATIENT_LABEL", "Existing Patient")


def _is_new_patient(appt):
    """Open Dental's appointment "New Patient" checkbox: True / False / None (unknown)."""
    v = appt.get("IsNewPatient") if isinstance(appt, dict) else None
    return None if v is None else str(v).strip().lower() == "true"


def _field_list(opp, field_id):
    """Selected values of a checkbox/dropdown custom field on an opportunity."""
    for f in (opp or {}).get("customFields") or []:
        if f.get("id") == field_id:
            for name in ("fieldValueArray", "fieldValue", "value", "fieldValueString"):
                val = f.get(name)
                if val in (None, "", []):
                    continue
                return [str(v) for v in val] if isinstance(val, list) else [str(val)]
    return []


def _proc_code(p):
    return p.get("ProcCode") or p.get("procCode") or ""


def _od_codes(procs):
    return sorted({_proc_code(p) for p in procs if _proc_code(p)})


def _norm_dt(raw):
    """Any date GHL/Open Dental gives us -> "YYYY-MM-DD HH:MM:SS" (or None)."""
    if not raw:
        return None
    try:
        return rs.parse_appt_datetime(raw)
    except (ValueError, TypeError):
        return None


def _ghl_values(opp, contact, ids):
    """(appointment datetime, sorted procedure codes) currently on a GHL opportunity."""
    raw = rs.get_appt_datetime_raw(opp, contact, ids)
    g_dt = _norm_dt(raw)
    if raw and not g_dt:
        log(f"WARNING: can't read appointment date '{raw}' on opportunity {opp.get('id')}.")
    g_codes = sorted(set(rs.get_selected_proc_codes(opp, contact, ids)))
    return g_dt, g_codes


_WARNED_NO_PROC_FIELD = []


def _opportunity_fields(od, ghl, apt_num, apt_dt, include_date, include_procs=True,
                        is_new_patient=None, current_opp=None):
    """Work out what to write on the GHL opportunity for this appointment.
    Returns a dict:
      fee            total fee of THIS appointment's procedures
      custom_fields  Procedures dropdown (each option carries its fee, e.g.
                     "T1356 Exam - $55.00"), the Existing Patient box and, if
                     include_date, the Appointment Date Time field
      codes          procedure codes written to the dropdown (None if not written)
      labels         the dropdown labels written (None if not written)
      date           date written to the date field (None if not written)"""
    procs = od.get_procedures_for_appointment(apt_num)
    total = 0.0
    labels = []
    for p in procs:
        fee = float(p.get("ProcFee", 0) or 0)
        desc = p.get("descript") or p.get("Descript") or ""
        labels.append(f"{_proc_code(p)} {desc}".strip() + f" - ${fee:.2f}")
        total += fee
    # A dropdown can't hold the same option twice; the fee above still
    # counts every procedure.
    labels = list(dict.fromkeys(labels))

    ids = get_field_ids(ghl).get("opportunity", {})
    proc_id = ids.get(_field_key("GHL_CUSTOM_FIELD_PROCEDURES", "procedures"))
    appt_id = ids.get(_field_key("GHL_CUSTOM_FIELD_APPT_DATETIME", "appointment_date_time"))

    custom_fields, codes_written, labels_written, date_written = [], None, None, None
    if include_procs:
        if proc_id:
            try:
                to_write = labels
                if labels:
                    # Options must exist before they can be selected.
                    unavailable = ghl.ensure_dropdown_options(proc_id, labels) or []
                    if unavailable:
                        log(
                            "WARNING: these Procedures options don't exist in GHL and the token "
                            "isn't allowed to create them (it needs the 'edit custom fields' "
                            "scope). Add them under Settings > Custom Fields > Procedures, "
                            "exactly as written: " + " | ".join(unavailable)
                        )
                        to_write = [l for l in labels if l not in unavailable]
                custom_fields.append({"id": proc_id, "field_value": to_write})
                # Remember what GHL really holds (the code is each label's first word),
                # so a partial list is never mistaken for a staff edit later.
                codes_written = sorted({l.split()[0] for l in to_write})
                labels_written = list(to_write)
            except Exception as e:
                log(f"WARNING: couldn't set Procedures for appointment {apt_num}: {e}")
        elif not _WARNED_NO_PROC_FIELD:
            _WARNED_NO_PROC_FIELD.append(True)   # once: a clinic without this field would see it on every update
            log("WARNING: no 'Procedures' custom field found on opportunities -- skipping it (the card's Value is "
                "still set).")

    existing_id = ids.get(_field_key("GHL_CUSTOM_FIELD_EXISTING_PATIENT", "existing_patient"))
    if is_new_patient is not None and existing_id:
        want = [] if is_new_patient else [_existing_label()]
        have = _field_list(current_opp, existing_id) if current_opp is not None else []
        # New opportunity: only tick it when needed. Existing one: write only if it differs.
        if want != have and (want or current_opp is not None):
            custom_fields.append({"id": existing_id, "field_value": want})

    if include_date and appt_id and apt_dt:
        n = _norm_dt(apt_dt)
        if n:
            custom_fields.append({"id": appt_id, "field_value": n[:16]})
            date_written = n
        else:
            log(f"WARNING: couldn't read appointment date '{apt_dt}'.")
    return {
        "fee": total,
        "custom_fields": custom_fields,
        "codes": codes_written,
        "labels": labels_written,
        "date": date_written,
    }


def _create_or_reuse_opportunity(ghl, m, contact_id, name, fee, custom_fields, stage_id=None,
                                 source=None):
    """Create the opportunity. GHL normally allows only ONE opportunity per
    contact per pipeline, so if one already exists and isn't tied to an
    active appointment (e.g. it was marked abandoned when the previous
    appointment was deleted), reopen and reuse it. Returns the opportunity
    id, or None if it can't be created."""
    try:
        result = ghl.create_opportunity(
            contact_id=contact_id,
            name=name,
            monetary_value=fee,
            source=source or _pms_sync_label(),
            custom_fields=custom_fields or None,
            stage_id=stage_id,
        )
        opp_id = _opp_id_from(result)
        if not opp_id:
            raise RuntimeError(f"GHL didn't return an opportunity id: {result}")
        return opp_id
    except requests.HTTPError as e:
        existing = None
        if e.response is not None and e.response.status_code == 400:
            try:
                existing = (e.response.json().get("meta") or {}).get("existingId")
            except ValueError:
                pass
        if not existing:
            raise

        if _active(m, existing):
            log(
                f"NOT SYNCED: this patient already has an open opportunity ({existing}) "
                f"that isn't linked the way we expected; fix it in GHL and retry."
            )
            return None

        for k in [k for k, v in m.items() if v.get("opp_id") == existing]:
            m.pop(k)  # stale links from earlier, cancelled appointments
        # The source is deliberately left alone here: this card already existed, and if GHL made it the
        # source is real attribution ("Website Form", "Phone Call") that must not be overwritten with ours.
        ghl.update_opportunity(
            existing, name=name, custom_fields=custom_fields or None
        )
        ghl.update_opportunity_status(existing, "open")
        log(f"Reusing opportunity {existing} (contact's previous appointment was cancelled).")
        return existing


def _opportunity_for_contact(ghl, m, contact_id):
    """The contact's single opportunity: a linked one from our map first,
    otherwise whatever GHL has for them in the pipeline. None if there isn't one."""
    seen = []
    for e in m.values():
        if e.get("contact_id") == contact_id and e.get("opp_id") not in seen:
            seen.append(e["opp_id"])
    for oid in reversed(seen):
        try:
            return ghl.get_opportunity(oid)
        except requests.HTTPError as e:
            if not _is_404(e):
                raise
    # Every card of theirs, whatever its status: a lead whose card was marked lost / abandoned (they didn't finish
    # booking) and who now comes to the clinic is still a marketing win - that card is theirs and is reopened
    # (Patrice, Nov 19). GHL's search leaves closed cards out unless asked for status "all".
    found = [o for o in ghl.search_opportunities_by_contact(contact_id, config.GHL_PIPELINE_ID, status="all") or []
             if o.get("id")]
    if found:
        found.sort(key=lambda o: str(o.get("updatedAt") or o.get("createdAt") or ""), reverse=True)  # newest first
        found.sort(key=lambda o: str(o.get("status") or "open").lower() != "open")                  # open ones first
        return ghl.get_opportunity(found[0]["id"])
    # A clinic's workflows may move a lead's card to a follow-up pipeline (e.g. "No Answer (Follow-up)"): it is
    # still that lead's card. GHL_FOLLOWUP_PIPELINE_IDS lists those pipelines; booking brings the card back.
    for pid in getattr(config, "GHL_FOLLOWUP_PIPELINE_IDS", None) or []:
        found = ghl.search_opportunities_by_contact(contact_id, pid)
        open_ones = [o for o in found or [] if o.get("id") and str(o.get("status") or "open").lower() == "open"]
        if open_ones:
            return ghl.get_opportunity(open_ones[0]["id"])
    return None


def _od_contact_status(contact_id, pat_num, appt, has_card=False, ghl=None):
    """lead / new / existing for an appointment created in Open Dental.
    Remembered per contact.
      known "lead"            the clinic has now added them -> "new"
      known "new"/"existing"  unchanged
      unknown, has a GHL card a lead we hadn't classified yet -> "new"
      unknown, no GHL history already a patient before any lead -> "existing"
    """
    if ghl is not None and contact_id:
        contact_status(ghl, contact_id)   # restores / corrects the notes from the contact's tags first
    contacts = load_contacts()
    known = contacts.get(contact_id)
    if known and known.get("status") in ("new", "existing"):
        if not known.get("pat_num"):
            known["pat_num"] = pat_num
            save_contacts(contacts)
        return known["status"]
    # a contact we only know by its link name (no status: e.g. the contacts import's contact, just linked) is not a
    # lead: only a known LEAD or a GHL card makes them "new"
    status = "new" if ((known and known.get("status") == "lead") or has_card) else "existing"
    c = contacts.setdefault(contact_id, {})
    c.update(status=status, pat_num=pat_num)
    if status == "new":
        c.setdefault("since", datetime.now().strftime("%Y-%m-%d"))
    save_contacts(contacts)
    remember_status(ghl, contact_id, status)
    return status


def _contact_without_refused(ghl, od, err, first, last, phone, email):
    """GHL refused a new contact (400/422). Try again WITHOUT only the detail it refused: an email that isn't a
    valid address ("email must be an email"), a phone it doesn't accept, or a phone that already belongs to
    another contact (then it links by email). If GHL doesn't say which, the phone goes first, then the email.
    Anything else is raised as before."""
    resp = getattr(err, "response", None)
    if not (resp is not None and resp.status_code in (400, 422) and (phone or email)):
        raise err
    text = (resp.text or "").lower()
    try:
        meta = (resp.json() or {}).get("meta") or {}
    except ValueError:
        meta = {}
    tags = [getattr(od, "PATIENT_TAG", "Open Dental Patient")]
    if meta.get("contactId") and phone:
        log(f"WARNING: two GHL contacts match {first} {last} from Open Dental: one by email ({email or '-'}), "
            f"and '{meta.get('contactName', '')}' ({meta['contactId']}) by phone {phone}. Linking to the "
            f"email one. If they are the same person, merge the two contacts in GHL.")
        drops = [("phone",), ("phone", "email")]
    elif "email" in text and email and "phone" not in text:
        drops = [("email",), ("email", "phone")]
    elif "phone" in text and phone and "email" not in text:
        drops = [("phone",), ("phone", "email")]
    else:
        drops = [d for d in (("phone",), ("email",), ("phone", "email"))
                 if (phone or "phone" not in d) and (email or "email" not in d)]
    last_err = err
    for drop in drops:
        p, m = ("" if "phone" in drop else phone), ("" if "email" in drop else email)
        if (p, m) == (phone, email):
            continue
        try:
            res = ghl.upsert_contact(first_name=first, last_name=last, phone=p, email=m, tags=tags)
        except requests.HTTPError as e2:
            r2 = getattr(e2, "response", None)
            if r2 is None or r2.status_code not in (400, 422):
                raise
            last_err = e2
            continue
        gone = " and ".join(f"{k} '{phone if k == 'phone' else email}'" for k in drop)
        log(f"GHL refused {first} {last}'s {gone}; created the contact without it. "
            f"Please correct it in Open Dental.")
        problems.record("refused_detail", "GHL refused the patient's " + " and ".join(drop) + " (not valid, or on "
                        "another contact): the contact was made without it. Correct it in the practice system.",
                        key=f"refused_detail:{first} {last}".lower(),
                        patient={"name": f"{first} {last}".strip(), "detail": " / ".join(
                            (phone if k == "phone" else email) for k in drop)})
        return res
    raise last_err


def _od_appointment_core(apt_num, od, ghl, contact_id=None):
    """An appointment was added or changed in Open Dental."""
    with LOCK:
        try:
            appt = od.get_appointment(apt_num)
        except requests.HTTPError as e:
            if _is_404(e):
                return od_appointment_deleted(apt_num, ghl)
            raise
        if isinstance(appt, list):
            appt = appt[0] if appt else None
        if not appt:
            return od_appointment_deleted(apt_num, ghl)

        status = appt.get("AptStatus")
        apt_dt = appt.get("AptDateTime", "")
        key = str(apt_num)
        if status in IGNORED_APT_STATUSES:
            log(f"Appointment {apt_num}: status {status} (not a visit) -> ignored.")
            return
        m = load_map()
        entry = m.get(key)
        recreate = False
        log(
            f"Appointment {apt_num}: status {status}, {apt_dt} -> "
            f"{'already linked, checking for changes' if entry else 'new, linking it to the contact'}"
        )

        # Broken / sent to the unscheduled list = cancelled.
        if status in CANCELLED_APT_STATUSES:
            return _cancel_in_ghl(key, m, ghl, f"status is {status}")

        # ---- UPDATE: we already track this appointment -------------
        if entry:
            if entry.get("contact_id") and str(entry.get("pat_num") or appt.get("PatNum")) == str(appt.get("PatNum")):
                try:
                    follow_od_name(od, ghl, entry["contact_id"], appt.get("PatNum"))
                except Exception as e:
                    log(f"WARNING: couldn't check the contact's name for appointment {apt_num}: {e}")
                try:   # a phone / email the clinic added since: onto the contact (no-op once done)
                    _p = od.get_patient(appt.get("PatNum")) or {}
                    _p = _p[0] if isinstance(_p, list) and _p else _p
                    _fill_contact_details(ghl, entry["contact_id"], appt.get("PatNum"),
                                          str(_p.get("WirelessPhone") or _p.get("HmPhone") or "").strip(),
                                          str(_p.get("Email") or "").strip(), _p.get("FName", ""), _p.get("LName", ""))
                except Exception as e:
                    log(f"WARNING: couldn't check the contact's phone/email for appointment {apt_num}: {e}")
            origin = entry.get("origin")
            opp_id = entry["opp_id"]
            was_cancelled = bool(entry.get("cancelled"))
            entry["cancelled"] = False  # it's scheduled again
            try:
                opp = ghl.get_opportunity(opp_id)
                is_current = _current_key(m, opp_id) in (key, None)

                # If staff have just changed the date or procedures in GHL and
                # that change hasn't been processed yet, don't overwrite it:
                # the GHL event will apply it to Open Dental first.
                g_dt, g_codes = _ghl_values(opp, {}, get_field_ids(ghl))
                last_dt = entry.get("ghl_dt") or _norm_dt(entry.get("datetime"))
                last_codes = entry.get("ghl_codes")
                pending_dt = is_current and bool(g_dt) and g_dt != last_dt
                pending_codes = (
                    is_current and bool(g_codes) and last_codes is not None and g_codes != last_codes
                )

                ps = entry.get("patient_status")
                info = _opportunity_fields(
                    od, ghl, apt_num, apt_dt,
                    include_date=is_current and not pending_dt,
                    include_procs=is_current and not pending_codes,
                    is_new_patient=None if ps is None else ps == "new",
                    current_opp=opp,
                )
                entry["fee"] = info["fee"]
                name = None
                if origin == "od" and is_current and not pending_dt:
                    patient = od.get_patient(appt.get("PatNum"))
                    name = _opp_name(patient.get("FName", ""), patient.get("LName", ""), apt_dt)

                # Value only changes when an arrived appointment's fee is not on the card yet.
                value = (_value_after_arrivals(m, opp_id, opp.get("monetaryValue"), od=od, opp=opp)
                         if fees_mode() else None)
                ghl.update_opportunity(
                    opp_id,
                    name=name,
                    monetary_value=value,
                    custom_fields=info["custom_fields"] or None,
                )
                if entry.get("noshow") and _norm_dt(entry.get("datetime")) != _norm_dt(apt_dt):
                    # the missed appointment was moved to a new time: the card goes back to Booked
                    move_forward(ghl, opp, config.GHL_STAGE_ID_NEW_APPOINTMENT)
                    entry.pop("noshow", None)
            except requests.HTTPError as e:
                if not _is_404(e):
                    raise
                log(f"Opportunity {opp_id} no longer exists in GHL; creating a new one.")
                m.pop(key, None)
                save_map(m)
                recreate = True
            else:
                if was_cancelled:
                    ghl.update_opportunity_status(opp_id, "open")
                entry["datetime"] = apt_dt
                if info["date"]:
                    entry["ghl_dt"] = info["date"]
                if info["codes"] is not None:
                    entry["ghl_codes"] = info["codes"]
                    entry["labels"] = info["labels"]
                save_map(m)
                log(f"Updated opportunity {opp_id} for appointment {apt_num}.")
                return

        # ---- Appointment from before the map existed: leave alone --
        if not recreate and apt_num in synced_apt_nums():
            log(f"Appointment {apt_num} was synced before linking existed; not touching it.")
            return

        # ---- ADD ----------------------------------------------------
        pat_num = appt.get("PatNum")
        patient = od.get_patient(pat_num)
        first = patient.get("FName", "")
        last = patient.get("LName", "")
        phone = str(patient.get("WirelessPhone") or patient.get("HmPhone") or "").strip()
        email = str(patient.get("Email") or "").strip()

        if not contact_id:
            # The contact already linked to this patient (a GHL booking created the patient and remembered the link)
            # comes first: a family member booked with a shared phone / email has a contact WITHOUT them, so a
            # search by phone / email would never find it and would make a second contact.
            contact_id = _linked_contact(ghl, pat_num, first, last) or _imported_contact(ghl, pat_num, first, last)
            if contact_id:
                try:
                    follow_od_name(od, ghl, contact_id, pat_num)     # a name the clinic changed: GHL follows
                except Exception as e:
                    log(f"WARNING: couldn't update contact {contact_id}'s name: {str(e)[:120]}")
                _fill_contact_details(ghl, contact_id, pat_num, phone, email, first, last)
        if ghl.is_dup_record(first, last):
            # The clinic marked this record as a duplicate ("..._dup2"): not a real patient, never put in GHL
            log(f"Appointment {apt_num}: patient {pat_num} is a record marked as a duplicate -> not put in GHL.")
            return
        if not contact_id and (phone or email):
            # A LEAD holding their phone (else email) under another name ("Mike" on the form, "Michael" at the
            # clinic) is this patient: the phone decides, a marketing win (Patrice, Nov 19). Never a contact that is
            # another patient's (a family member sharing the phone).
            lead = ghl.lead_holding(phone, email, first, last, taken=lambda cid: _belongs_to_other(cid, pat_num))
            if lead:
                contact_id = lead["id"]
                was = f"{lead.get('firstName') or ''} {lead.get('lastName') or ''}".strip() or lead.get("contactName") or "?"
                log(f"Appointment {apt_num}: {first} {last}'s phone / email is on lead '{was}' ({contact_id}) -> "
                    f"the same person (marketing win); using that contact with the clinic's name.")
                try:
                    if first and last:
                        ghl.update_contact_name(contact_id, first, last)
                    ghl.add_contact_tags(contact_id, [getattr(od, "PATIENT_TAG", "Open Dental Patient")])
                except Exception as e:
                    log(f"WARNING: couldn't name / tag contact {contact_id}: {str(e)[:120]}")
                _fill_contact_details(ghl, contact_id, pat_num, phone, email, first, last)
        if not contact_id and not phone and not email:
            # Only patients with a phone or an email go to GHL: without either they can't be matched to a lead, and
            # a nameless-detail contact helps nobody. The time is still blocked on the calendar; once the clinic adds
            # a phone or email, the next change to this appointment brings the patient in.
            log(f"Appointment {apt_num}: {first} {last} has no phone and no email in {_pms_sync_label()[:-5]} -> "
                f"no contact or card yet.")
            problems.record("no_details", f"No phone and no email in {_pms_sync_label()[:-5]}: no contact or card in "
                            f"GHL until the clinic adds one", key=f"no_details:{pat_num}",
                            patient={"pat_num": pat_num, "name": f"{first} {last}".strip()})
            return
        if not contact_id:
            try:
                contact_result = ghl.upsert_contact(
                    first_name=first, last_name=last, phone=phone, email=email,
                    tags=[getattr(od, "PATIENT_TAG", "Open Dental Patient")],
                )
            except requests.HTTPError as e:
                contact_result = _contact_without_refused(ghl, od, e, first, last, phone, email)
            contact_id = (contact_result.get("contact") or {}).get("id") or contact_result.get("id")
        problems.resolve(f"no_details:{pat_num}")   # the clinic added a phone / email since: fixed
        _sync_contact_source(ghl, od, contact_id, pat_num)

        # One opportunity per contact: attach to theirs if they already have one.
        opp = _opportunity_for_contact(ghl, m, contact_id)
        patient_status = _od_contact_status(contact_id, pat_num, appt, has_card=bool(opp and opp.get("id")), ghl=ghl)
        _store_link_name(contact_id, first, last, pat_num=pat_num)
        is_new_flag = patient_status == "new"

        # The clinic's own patient, and this clinic doesn't want them in the pipeline: the contact is made and
        # their time is still blocked on the calendar, but no card. A card GHL makes for them later still works.
        if patient_status == "existing" and not (opp and opp.get("id")) and not cards_for_existing():
            log(f"Appointment {apt_num}: {first} {last} was already the clinic's patient -> contact kept, no card "
                f"(CARDS_FOR_EXISTING_PATIENTS is off).")
            return

        if opp and opp.get("id"):
            opp_id = opp["id"]
            act = _active(m, opp_id)
            n_dt = _norm_dt(apt_dt) or ""
            is_current = not act or all(n_dt >= _entry_dt(e) for _, e in act)

            info = _opportunity_fields(
                od, ghl, apt_num, apt_dt,
                include_date=is_current, include_procs=is_current,
                is_new_patient=is_new_flag, current_opp=opp,
            )
            m[key] = {
                "opp_id": opp_id,
                "contact_id": contact_id,
                "origin": "od",
                "datetime": apt_dt,
                "ghl_dt": info["date"],
                "ghl_codes": info["codes"],
                "labels": info["labels"],
                "cancelled": False,
                "fee": info["fee"],
                "count_value": is_new_flag,
                "patient_status": patient_status,
                "pat_num": pat_num,
            }
            # A lead whose appointment now exists moves to Appointment Booked.
            # Existing patients stay in their own column.
            moved = move_forward(
                ghl, opp,
                config.GHL_STAGE_ID_NEW_APPOINTMENT if patient_status == "new" else None,
                name=_opp_name(first, last, apt_dt) if is_current else None,
                custom_fields=info["custom_fields"] or None,
            )
            if (opp.get("status") or "").lower() in CLOSED_OPP_STATUSES:
                ghl.update_opportunity_status(opp_id, "open")
            save_map(m)
            rs.mark_apt_as_synced(apt_num)
            log(
                f"Appointment {apt_num} added to {first} {last}'s opportunity {opp_id}"
                + (" -> moved to Appointment Booked." if moved else ".")
            )
            return

        info = _opportunity_fields(
            od, ghl, apt_num, apt_dt, include_date=True, is_new_patient=is_new_flag
        )
        opp_id = _create_or_reuse_opportunity(
            ghl, m, contact_id, _opp_name(first, last, apt_dt),
            0, info["custom_fields"],
            stage_id=(config.GHL_STAGE_ID_EXISTING_PATIENT or None) if patient_status == "existing" else None,
            source=_card_source(od, pat_num),
        )
        if not opp_id:
            return

        m[key] = {
            "opp_id": opp_id,
            "contact_id": contact_id,
            "origin": "od",
            "datetime": apt_dt,
            "ghl_dt": info["date"],
            "ghl_codes": info["codes"],
            "labels": info["labels"],
            "cancelled": False,
            "fee": info["fee"],
            "count_value": is_new_flag,
            "patient_status": patient_status,
            "pat_num": pat_num,
        }
        save_map(m)
        rs.mark_apt_as_synced(apt_num)
        log(f"Added opportunity {opp_id} for appointment {apt_num} ({first} {last}, {patient_status} patient).")


_WARNED_NO_CONFIRMED = False


def _confirmed_values(appt):
    """Every 'confirmed' value Open Dental sends. The API returns BOTH the number
    ("Confirmed": 22) and the name ("confirmed": "Arrived")."""
    return [v for k, v in (appt or {}).items() if str(k).lower() == "confirmed"]


def _trigger_reached(appt):
    """True once the patient has arrived: the appointment's Confirmed name is
    config.TREATMENT_CONFIRMED_VALUE ("Arrived"), or the appointment is already Complete."""
    global _WARNED_NO_CONFIRMED
    if (appt or {}).get("AptStatus") == "Complete":
        return True
    vals = _confirmed_values(appt)
    if not vals:
        if not _WARNED_NO_CONFIRMED:
            _WARNED_NO_CONFIRMED = True
            log("WARNING: Open Dental's appointment data has no 'Confirmed' field, so 'Arrived' can't be "
                f"detected (only Complete). Fields seen: {sorted(appt or {})}")
        return False
    want = str(getattr(config, "TREATMENT_CONFIRMED_VALUE", "Arrived")).strip().lower()
    defnum = str(getattr(config, "TREATMENT_CONFIRMED_DEFNUM", "") or "").strip()
    got = [str(v).strip().lower() for v in vals]
    return want in got or (bool(defnum) and defnum in got)


def _treatment_if_arrived(apt_num, od, ghl, force=False):
    """The patient arrived (Confirmed = Arrived in Open Dental, or the appointment
    is Complete): a NEW patient's card moves to Treatment Started. The card's Value
    already holds the fees of their appointments (including this one). Existing
    patients stay put."""
    with LOCK:
        e = load_map().get(str(apt_num))
        if not e or e.get("cancelled"):
            log(f"Arrived check: appointment {apt_num} isn't linked to a card (or is cancelled); nothing to move.")
            return
        pstatus = contact_status(ghl, e.get("contact_id"))
        if pstatus == "new" and not e.get("count_value", True):
            # it was linked while the server had forgotten this was a new patient: its visits count after all
            mm = load_map()
            for _k, x in _entries(mm, e["opp_id"]):
                if x.get("contact_id") == e.get("contact_id"):
                    x["count_value"] = True
                    x["patient_status"] = "new"
            save_map(mm)
            e = mm.get(str(apt_num)) or e
        if pstatus != "new":
            log(f"Arrived check: appointment {apt_num} belongs to a '{pstatus}' patient; only NEW patients move to Treatment Started.")
            return
        if not force:  # force: staff set "Showed" in the GHL calendar, no need to wait for Open Dental
            appt = od.get_appointment(apt_num)
            if isinstance(appt, list):
                appt = appt[0] if appt else {}
            conf = _confirmed_values(appt)
            if (appt or {}).get("AptStatus") in CANCELLED_APT_STATUSES or not _trigger_reached(appt):
                log(f"Arrived check: appointment {apt_num} Confirmed={conf}, status {(appt or {}).get('AptStatus')} "
                    f"-> not '{getattr(config, 'TREATMENT_CONFIRMED_VALUE', 'Arrived')}' yet.")
                return
        stage = config.GHL_STAGE_ID_TREATMENT_STARTED
        if not stage:
            log("WARNING: GHL_STAGE_ID_TREATMENT_STARTED isn't set in config.py, so the card "
                "can't move to Treatment Started.")
            return
        m = load_map()
        e = m.get(str(apt_num)) or e
        e["arrived"] = True
        e.pop("noshow", None)
        opp = ghl.get_opportunity(e["opp_id"])
        value = None
        if fees_mode() and e.get("count_value", True):
            # this visit's fee is ADDED to what the card already holds ($100 + $50 = $150)
            value = _value_after_arrivals(m, e["opp_id"], opp.get("monetaryValue"), od=od, opp=opp)
        moved = move_forward(ghl, opp, stage, monetary_value=value)
        save_map(m)  # only after GHL accepted it, so a failed update is retried, not lost
        if moved or value is not None:
            shown = value if value is not None else float(opp.get("monetaryValue") or 0)
            log(f"Appointment {apt_num}: patient arrived -> opportunity {e['opp_id']}"
                + (" moved to Treatment Started" if moved else " updated")
                + f" (value ${shown:.2f}).")


def showed_marked_in_ghl(apt_num, od, ghl):
    """Staff set the booking to "Showed" in the GHL calendar: Open Dental gets Confirmed = Arrived (best
    effort) and a new patient's card moves to Treatment Started, with this visit's fee added."""
    try:
        od.set_confirmed(apt_num, str(getattr(config, "TREATMENT_CONFIRMED_VALUE", "Arrived")))
        log(f"Appointment {apt_num}: marked Showed in GHL -> Open Dental status set to Arrived.")
    except Exception as ex:
        log(f"WARNING: couldn't set Arrived on appointment {apt_num} in Open Dental ({ex}); "
            f"the card is still moved.")
    _treatment_if_arrived(apt_num, od, ghl, force=True)


def _move_to_no_show(ghl, opp):
    """Move a card to the No Show / Missed Appt stage (only from Appointment Booked
    or a lead stage: never pull a card back out of Treatment Started)."""
    stage = _no_show_stage()
    if not stage:
        log("WARNING: GHL_STAGE_ID_NO_SHOW isn't set in config.py, so the card can't move to No Show.")
        return False
    cur = (opp or {}).get("pipelineStageId")
    if cur == stage:
        return False
    if cur != config.GHL_STAGE_ID_NEW_APPOINTMENT and not _in_lead_stage(ghl, opp):
        return False
    ghl.update_opportunity(opp["id"], stage_id=stage)
    opp["pipelineStageId"] = stage
    return True


def _mark_no_show(apt_num, ghl, reason):
    """A NEW patient's first visit was missed: the card goes to No Show / Missed Appt.
    Never for existing patients, never once the patient has arrived at any visit."""
    with LOCK:
        m = load_map()
        e = m.get(str(apt_num))
        if not e or e.get("arrived") or e.get("noshow"):
            return False
        if contact_status(ghl, e.get("contact_id")) != "new":
            return False
        if any(x.get("arrived") for _, x in _entries(m, e["opp_id"])):
            return False  # they have been before: not a first-visit no-show
        opp = ghl.get_opportunity(e["opp_id"])
        if (opp.get("status") or "").lower() in CLOSED_OPP_STATUSES:
            return False
        if not _move_to_no_show(ghl, opp):
            return False
        e["noshow"] = True
        save_map(m)
        log(f"Appointment {apt_num}: {reason} -> opportunity {e['opp_id']} moved to No Show / Missed Appt.")
        return True


def no_show_marked_in_ghl(apt_num, ghl):
    """Staff set the booking to "No Show" in the GHL calendar."""
    return _mark_no_show(apt_num, ghl, "marked No Show in GHL")


ON_MISSED = []            # callbacks(apt_num, ghl): calendar_sync shows "No Show" on the GHL booking
ON_CANCELLED = []         # callbacks(apt_num, ghl): calendar_sync cancels the GHL booking
MISSED_CODE = "D9986"     # Open Dental's "Missed" break: missed without notice
CANCELLED_CODE = "D9987"  # Open Dental's "Cancelled" break: less than 24 hours' notice


def _fire_missed(apt_num, ghl):
    """The appointment was marked Missed in Open Dental (for ANY patient): tell the calendar side."""
    for fn in ON_MISSED:
        try:
            fn(apt_num, ghl)
        except Exception as ex:
            log(f"WARNING: couldn't show appointment {apt_num} as No Show in the GHL calendar: {ex}")


def _fire_cancelled(apt_num, ghl):
    """The appointment was broken as Cancelled in Open Dental: tell the calendar side."""
    for fn in ON_CANCELLED:
        try:
            fn(apt_num, ghl)
        except Exception as ex:
            log(f"WARNING: couldn't cancel the GHL calendar booking for appointment {apt_num}: {ex}")


def _started(entry):
    """True once the appointment's start time has passed (server clock = Open Dental's clock)."""
    dt = _norm_dt(entry.get("datetime"))
    return bool(dt) and dt <= datetime.now().strftime(APT_FMT)


def no_show_from_break(apt_num, od, ghl, final=False):
    """The appointment was broken in Open Dental (Break Appointment > Missed / Cancelled).
    Open Dental records which one as a procedure on the patient: D9986 = Missed,
    D9987 = Cancelled. Missed -> the new patient's card moves to No Show / Missed Appt.
    Returns "moved", "cancelled" (they cancelled), or "unknown" (neither procedure found
    yet: Open Dental may still be writing it, or the office doesn't record broken-appointment
    procedures)."""
    with LOCK:
        m = load_map()
        e = m.get(str(apt_num))
        if not e or e.get("arrived") or e.get("noshow"):
            return "unknown"
        if e.get("overlap_broken") or e.get("sync_break"):
            return "cancelled"  # the sync itself broke it (double booking / No Show set in GHL): nothing to add
        if e.get("break_proc"):
            return "cancelled"  # already looked at: it was a "Cancelled" break
        pat_num = e.get("pat_num")
        if not pat_num:
            return "unknown"
        used = {x.get("break_proc") for x in m.values() if x.get("break_proc")}
        today = datetime.now().date()
        found = None
        for p in od.get_patient_procedures(pat_num):
            code = _proc_code(p)
            if code not in (MISSED_CODE, CANCELLED_CODE) or p.get("ProcNum") in used:
                continue
            try:
                d = datetime.strptime(str(p.get("ProcDate") or p.get("procDate") or "")[:10], "%Y-%m-%d").date()
            except ValueError:
                continue
            if abs((d - today).days) > 1:  # written when it was broken: today (or yesterday near midnight)
                continue
            if found is None or int(p.get("ProcNum") or 0) > int(found.get("ProcNum") or 0):
                found = p  # the newest one
        if not found:
            if final and getattr(config, "NOSHOW_IF_BROKEN_AFTER_START", True) and _started(e):
                # Open Dental wrote no Missed/Cancelled label (the "Broken appointment procedure type"
                # preference is None), but the appointment was broken AFTER its start time: the patient
                # did not come. (Not a timer: it is decided once, at the moment of the break.)
                _fire_missed(apt_num, ghl)
                if _mark_no_show(apt_num, ghl, "broken after its start time (Open Dental recorded no Missed/Cancelled label)"):
                    return "moved"
                return "unknown"
            if final and getattr(config, "NOSHOW_IF_BROKEN_AFTER_START", True):
                # no label and broken BEFORE its start time: a cancellation; the GHL booking frees the slot
                _fire_cancelled(apt_num, ghl)
                if _mark_no_show(apt_num, ghl, "cancelled (broken before its start time, no label) in Open Dental"):
                    return "moved"
                return "unknown"
            log(f"Appointment {apt_num} was broken, but Open Dental hasn't recorded Missed ({MISSED_CODE}) or "
                f"Cancelled ({CANCELLED_CODE}) on the patient's chart (so no way to tell which; card unchanged).")
            return "unknown"
        e["break_proc"] = found.get("ProcNum")
        save_map(m)
        if _proc_code(found) == CANCELLED_CODE:
            log(f"Appointment {apt_num} was broken as Cancelled ({CANCELLED_CODE}).")
            _fire_cancelled(apt_num, ghl)
            _mark_no_show(apt_num, ghl, "broken as Cancelled in Open Dental")
            return "cancelled"
        _fire_missed(apt_num, ghl)
        if _mark_no_show(apt_num, ghl, "broken as Missed in Open Dental"):
            return "moved"
        log(f"Appointment {apt_num} was broken as Missed, but the card isn't moved: it belongs to an existing "
            f"patient, the patient has already arrived, or the card isn't in Appointment Booked / a lead stage.")
        return "unknown"


def od_appointment_event(apt_num, od, ghl, contact_id=None):
    """An appointment was added or changed in Open Dental. Afterwards the
    patient's payments are re-checked (payments don't fire events).
    Returns "unknown" when the appointment was just broken but Open Dental hasn't
    said Missed or Cancelled yet (the caller checks again shortly)."""
    _od_appointment_core(apt_num, od, ghl, contact_id=contact_id)
    with LOCK:
        e = load_map().get(str(apt_num))
        cid = (e or {}).get("contact_id") or contact_id
    result = None
    try:
        _treatment_if_arrived(apt_num, od, ghl)
    except Exception as ex:
        log(f"WARNING: couldn't check whether appointment {apt_num} is complete: {ex}")
    if e and e.get("cancelled") and not e.get("noshow") and not _no_show_stage():
        log("Appointment %s was broken, but GHL_STAGE_ID_NO_SHOW isn't set in config.py, so a "
            "Missed appointment can't move the card to No Show." % apt_num)
    if e and e.get("cancelled") and not e.get("noshow"):
        try:  # broken in Open Dental: was it "Missed" or "Cancelled"?
            result = no_show_from_break(apt_num, od, ghl)
        except Exception as ex:
            log(f"WARNING: couldn't check whether appointment {apt_num} was missed: {ex}")
    if cid:
        try:
            check_payments_for_contact(cid, od, ghl)
        except Exception as ex:
            log(f"WARNING: payment check for contact {cid} failed: {ex}")
    return result


def od_appointment_deleted(apt_num, ghl, reason="deleted in Open Dental"):
    """An appointment was deleted in Open Dental (or removed from another practice system: see `reason`)."""
    with LOCK:
        m = load_map()
        _cancel_in_ghl(str(apt_num), m, ghl, reason, delete=True)
        try:
            rs.unmark_apt_as_synced(apt_num)
        except Exception as ex:
            log(f"WARNING: couldn't forget deleted appointment {apt_num}: {ex}")


def _refresh_after_removal(ghl, m, opp_id, reason_key, removed_counted=0.0):
    """An appointment left the card but others remain: re-total the Value and
    show the (new) current appointment's date and procedures."""
    try:
        cur = _current_key(m, opp_id)
        e = m[cur]
        ids = get_field_ids(ghl).get("opportunity", {})
        appt_id = ids.get(_field_key("GHL_CUSTOM_FIELD_APPT_DATETIME", "appointment_date_time"))
        proc_id = ids.get(_field_key("GHL_CUSTOM_FIELD_PROCEDURES", "procedures"))
        fields = []
        dt = _norm_dt(e.get("datetime"))
        if appt_id and dt:
            fields.append({"id": appt_id, "field_value": dt[:16]})
            e["ghl_dt"] = dt
        labels = e.get("labels")
        if proc_id and labels:
            fields.append({"id": proc_id, "field_value": labels})
            e["ghl_codes"] = sorted({l.split()[0] for l in labels})
        value = None
        if fees_mode():
            cur = float(ghl.get_opportunity(opp_id).get("monetaryValue") or 0)
            if removed_counted:  # an arrived appointment was cancelled: its fee comes off
                cur = max(0.0, round(cur - removed_counted, 2))
            adj = _value_after_arrivals(m, opp_id, cur)
            value = adj if adj is not None else (cur if removed_counted else None)
        ghl.update_opportunity(opp_id, monetary_value=value, custom_fields=fields or None)
        save_map(m)
        log(f"Appointment {reason_key} removed; opportunity {opp_id} now shows appointment {cur}.")
    except Exception as ex:
        log(f"WARNING: couldn't refresh opportunity {opp_id} after removing appointment {reason_key}: {ex}")


def _cancel_in_ghl(key, m, ghl, reason, delete=False):
    """One appointment was cancelled (or deleted). Its fees leave the card's
    Value. The opportunity itself is only closed (or, for a delete, removed)
    when NO active appointment is left on it."""
    entry = m.get(key)
    if not entry:
        log(f"Appointment {key} ({reason}) isn't linked to an opportunity; nothing to do.")
        return
    opp_id = entry["opp_id"]
    if entry.get("cancelled") and not delete:
        return  # already handled (also stops echoes from our own cancels)

    others = [(k, e) for k, e in _active(m, opp_id) if k != key]
    removed_counted = float(entry.get("counted_fee") or 0) if entry.get("arrived") else 0.0
    if delete:
        m.pop(key, None)
    else:
        entry["cancelled"] = True
    save_map(m)  # saved first so any echo event sees it as handled

    if others:
        log(f"Appointment {key} {reason}; the contact has other appointments, so the opportunity stays open.")
        _refresh_after_removal(ghl, m, opp_id, key, removed_counted)
        return

    # That was the last active appointment on the card. A card that belongs
    # to a lead / new patient (it carries their payment history) stays open.
    if contact_status(ghl, entry.get("contact_id")) == "new":
        log(f"Appointment {key} {reason}; the card {opp_id} belongs to a new patient, so it stays open.")
        return
    if delete and getattr(config, "DELETE_OPPORTUNITY_WHEN_APPOINTMENT_DELETED", True):
        try:
            ghl.delete_opportunity(opp_id)
        except requests.HTTPError as e:
            if not _is_404(e):
                raise  # already gone in GHL is fine; anything else is retried
        for k, _ in _entries(m, opp_id):
            m.pop(k, None)
        save_map(m)
        log(f"Appointment {key} {reason} -> opportunity {opp_id} deleted.")
        return
    try:
        ghl.update_opportunity_status(opp_id, "abandoned")
    except requests.HTTPError as e:
        if not _is_404(e):
            raise
        # Opportunity was deleted in GHL already -- nothing left to cancel.
        for k, _ in _entries(m, opp_id):
            m.pop(k, None)
        save_map(m)
        log(f"Appointment {key} {reason}; its opportunity was already deleted in GHL.")
        return
    log(f"Appointment {key} {reason} -> opportunity {opp_id} marked abandoned.")


# ── GHL -> Open Dental ──────────────────────────────────────────────

_FIELD_IDS = None


def get_field_ids(ghl):
    global _FIELD_IDS
    if _FIELD_IDS is None:
        ids = {"opportunity": {}, "contact": {}}
        for model in ids:
            try:
                ids[model] = ghl.get_custom_field_ids(model)
            except Exception as e:
                log(f"WARNING: couldn't look up {model} custom fields: {e}")
        if any(ids.values()):
            _FIELD_IDS = ids
        return ids
    return _FIELD_IDS


def _apply_ghl_changes(apt_key, entry, opp, contact, od, ghl, m):
    """Compare a linked opportunity with what we last processed and push any
    difference to Open Dental: a new date moves the appointment, a changed
    Procedures dropdown attaches/removes procedures. Unchanged -> no calls."""
    apt_num = int(apt_key)
    opp_id = opp.get("id") or entry["opp_id"]
    g_dt, g_codes = _ghl_values(opp, contact, get_field_ids(ghl))
    changed_dt = None
    changed_procs = False

    # ---- date / time ------------------------------------------
    last_dt = entry.get("ghl_dt") or _norm_dt(entry.get("datetime"))
    if g_dt and g_dt != last_dt:
        od.update_appointment(apt_num, g_dt)
        entry["ghl_dt"] = g_dt
        entry["datetime"] = g_dt
        changed_dt = g_dt
        save_map(m)
        log(f"Opportunity {opp_id} date changed -> appointment {apt_num} moved to {g_dt}.")

    # ---- procedures -------------------------------------------
    # An empty dropdown is ignored: Open Dental needs at least one procedure.
    last_codes = entry.get("ghl_codes")
    if g_codes and (last_codes is None or g_codes != last_codes):
        od_procs = od.get_procedures_for_appointment(apt_num)
        od_codes = _od_codes(od_procs)
        if last_codes is None:
            last_codes = od_codes  # older link: treat Open Dental's list as the baseline
        if g_codes != last_codes:
            appt = od.get_appointment(apt_num)
            if isinstance(appt, list):
                appt = appt[0] if appt else {}
            pat_num = appt.get("PatNum")
            proc_date = (changed_dt or _norm_dt(entry.get("datetime")) or "")[:10] or \
                datetime.now().strftime("%Y-%m-%d")

            to_add = [c for c in g_codes if c not in od_codes]
            to_remove = [c for c in od_codes if c not in g_codes]
            for code in to_add:  # add first, so the appointment never has zero procedures
                try:
                    od.attach_procedure(pat_num, apt_num, code, proc_date=proc_date)
                    log(f"Appointment {apt_num}: attached {code}.")
                except Exception as e:
                    log(f"WARNING: couldn't attach {code} to appointment {apt_num}: {e}")
            for p in od_procs:
                code = _proc_code(p)
                if code not in to_remove:
                    continue
                if str(p.get("ProcStatus", "")).upper() != "TP":
                    log(f"Appointment {apt_num}: {code} isn't treatment-planned; not removing it.")
                    continue
                try:
                    od.delete_procedure(p.get("ProcNum"))
                    log(f"Appointment {apt_num}: removed {code}.")
                except Exception as e:
                    log(f"WARNING: couldn't remove {code} from appointment {apt_num}: {e}")
            entry["ghl_codes"] = g_codes
            changed_procs = True
            save_map(m)

    # ---- bring the opportunity in line with what Open Dental now has ----
    name = None
    if entry.get("origin") == "od" and changed_dt:
        name = _opp_name(contact.get("firstName", ""), contact.get("lastName", ""), changed_dt)
    if changed_procs:
        info = _opportunity_fields(
            od, ghl, apt_num, entry.get("datetime", ""), include_date=False, include_procs=True
        )
        entry["fee"] = info["fee"]
        value = (_value_after_arrivals(m, opp_id, opp.get("monetaryValue"), od=od, opp=opp)
                 if fees_mode() else None)
        ghl.update_opportunity(
            opp_id,
            name=name,
            monetary_value=value,
            custom_fields=info["custom_fields"] or None,
        )
        # What GHL holds now is Open Dental's real list, so remember THAT.
        if info["codes"] is not None:
            entry["ghl_codes"] = info["codes"]
            entry["labels"] = info["labels"]
        save_map(m)
    elif name:
        ghl.update_opportunity(opp_id, name=name)


def ghl_opportunity_deleted(opp_id, od):
    """The opportunity was deleted in GHL: cancel (break) all its appointments
    in Open Dental and forget the links. Opportunities we deleted ourselves
    (because the last appointment was deleted in Open Dental) are no longer in
    the map, so their delete event does nothing."""
    with LOCK:
        m = load_map()
        entries = _entries(m, opp_id)
        if not entries:
            log(f"Opportunity {opp_id} was deleted in GHL; it wasn't linked to an appointment.")
            return
        for k, e in entries:
            if not e.get("cancelled"):
                od.break_appointment(int(k))  # raises on failure -> retried, links kept
                log(f"Opportunity {opp_id} deleted in GHL -> appointment {k} cancelled in Open Dental.")
            m.pop(k, None)
            save_map(m)


def ghl_contact_event(contact_id, ghl, od):
    """A tag was added to a contact: check each of their opportunities."""
    opps = ghl.search_opportunities_by_contact(contact_id, config.GHL_PIPELINE_ID)
    if not opps:
        log(f"Contact {contact_id} has no opportunities in the pipeline; nothing to do.")
    for opp in opps:
        ghl_opportunity_event(opp.get("id"), ghl, od)


def _birthdate(value):
    """GHL's date of birth ("2000-08-24T00:00:00.000Z", "2000-08-24", "08/24/2000") -> "2000-08-24", or None."""
    t = str(value or "").strip()
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", t)
    if m:
        return "-".join(m.groups())
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})$", t)
    return f"{m.group(3)}-{int(m.group(1)):02d}-{int(m.group(2)):02d}" if m else None


def _linked_contact(ghl, pat_num, first, last):
    """The GHL contact already linked to this Open Dental patient (in the saved links), if it still exists in GHL
    and still has this patient's name (or none). None otherwise: then the contact is looked up by phone / email."""
    if pat_num in (None, ""):
        return None
    want = _norm_name(first, last)
    for cid, known in load_contacts().items():
        if str(known.get("pat_num")) != str(pat_num):
            continue
        link = known.get("name")
        try:
            cur = ghl.get_contact(cid) or {}
        except requests.HTTPError as e:
            if _is_404(e):
                continue   # deleted in GHL since
            raise
        if link and want and _norm_name(*link) != want:
            # The practice system shows another name than when the link was made. If the GHL contact still has the
            # linked name (or already the new one), the CLINIC changed the name (a spelling fix while registering, a
            # new last name): same contact - otherwise every edit made a new contact for a patient with no phone /
            # email of their own. If the contact carries a third name, a family member took it over: not reused.
            now = _norm_name(cur.get("firstName", ""), cur.get("lastName", "")) if isinstance(cur, dict) else ""
            if now not in (_norm_name(*link), want):
                continue
        log(f"Open Dental patient {pat_num} ({first} {last}) is already linked to GHL contact {cid}; using it.")
        return cid
    return None


IMPORTED_CONTACTS_FILE = "oryx_contacts_done.json"   # the contacts import's list: patient -> the contact it made


def _imported_contact(ghl, pat_num, first, last):
    """The contact the one-time contacts import (tools/import_oryx_contacts.py) made or named for this patient, if it still
    exists in GHL with this patient's name. A family member whose phone / email belongs to another contact was made
    WITHOUT them, so a search by phone / email can't find it: without this, their first appointment after the import
    made a second contact (Prinson Dsouza, Nov 12). None when there is no such list (Open Dental clinics), the patient
    isn't on it, the contact is gone, or it now carries another person's name."""
    if pat_num in (None, ""):
        return None
    cid = (_load(IMPORTED_CONTACTS_FILE) or {}).get(str(pat_num))
    if not cid:
        return None
    try:
        cur = ghl.get_contact(cid) or {}
    except requests.HTTPError as e:
        r = getattr(e, "response", None)
        if r is not None and (r.status_code == 404 or (r.status_code == 400 and "not found" in (r.text or "").lower())):
            return None     # deleted / merged away in GHL since
        raise
    if not isinstance(cur, dict) or not cur:
        return None
    now = _norm_name(cur.get("firstName", ""), cur.get("lastName", ""))
    if now and now != _norm_name(first, last):
        return None         # carries another name now: not taken
    owner = (load_contacts().get(cid) or {}).get("pat_num")
    if owner not in (None, "") and str(owner) != str(pat_num):
        return None         # the sync links it to another patient
    log(f"{_pms_sync_label()[:-5]} patient {pat_num} ({first} {last}): using contact {cid} from the contacts import.")
    return cid


def _belongs_to_other(contact_id, pat_num):
    """True if this GHL contact is ANOTHER patient's: the sync linked it to another patient, or the contacts import
    made / named it for another patient (a family member sharing the phone / email)."""
    owner = (load_contacts().get(contact_id) or {}).get("pat_num")
    if owner not in (None, "") and str(owner) != str(pat_num):
        return True
    for p, cid in (_load(IMPORTED_CONTACTS_FILE) or {}).items():
        if cid == contact_id and str(p) != str(pat_num):
            return True
    return False


def _fill_contact_details(ghl, contact_id, pat_num, phone, email, first, last):
    """A linked contact without the phone / email the practice system now has (the clinic added it later): put it on.
    Done once per new set of details (remembered in the contact's link), never raises."""
    if not (phone or email):
        return
    contacts = load_contacts()
    known = contacts.get(contact_id) or {}
    mark = f"{phone}|{email}"
    if known.get("details") == mark:
        return
    try:
        added = ghl.fill_contact_details(contact_id, phone, email, first, last) if hasattr(ghl, "fill_contact_details") else []
        if added:
            log(f"Contact {contact_id} ({first} {last}): added the {' and '.join(added)} the clinic now has.")
    except Exception as e:
        log(f"WARNING: couldn't add the phone/email to contact {contact_id}: {str(e)[:120]}")
        return
    contacts = load_contacts()
    if contact_id in contacts:
        contacts[contact_id]["details"] = mark
        save_contacts(contacts)


def _norm_name(first, last):
    return " ".join(f"{first or ''} {last or ''}".lower().split())


def _store_link_name(contact_id, first, last, pat_num=None):
    """Remember the name a contact had when it was (last) confirmed as this patient. If the GHL contact still has
    that name later while Open Dental shows another one, it is the clinic that changed it (a spelling fix, a new
    last name), not a family member who took over the contact."""
    if not contact_id or not (str(first or "").strip() or str(last or "").strip()):
        return
    contacts = load_contacts()
    known = contacts.setdefault(contact_id, {})
    want = [str(first or "").strip(), str(last or "").strip()]
    if known.get("name") != want or (pat_num and not known.get("pat_num")):
        known["name"] = want
        if pat_num and not known.get("pat_num"):
            known["pat_num"] = pat_num
        save_contacts(contacts)


def _od_patient_name(od, pat_num):
    try:
        p = od.get_patient(pat_num) or {}
    except Exception:
        return None
    if isinstance(p, list):
        p = p[0] if p else {}
    first, last = str(p.get("FName") or "").strip(), str(p.get("LName") or "").strip()
    return (first, last) if (first or last) else None


def follow_od_name(od, ghl, contact_id, pat_num):
    """A LINKED contact takes Open Dental's spelling of the patient's name (the front desk keeps Open Dental right).
    Only when the GHL contact still has the name it had when it was linked to this patient: a contact that now carries
    a different person's name (a family member took it over) is never renamed. Returns True if it renamed."""
    if ghl is None or not contact_id or not pat_num or not hasattr(ghl, "update_contact_name"):
        return False
    known = load_contacts().get(contact_id) or {}
    if known.get("pat_num") and str(known["pat_num"]) != str(pat_num):
        return False   # this contact belongs to another patient
    od_name = _od_patient_name(od, pat_num)
    if not od_name:
        return False
    if known.get("name") == list(od_name):
        return False   # nothing changed since we last looked
    try:
        c = ghl.get_contact(contact_id) or {}
    except Exception:
        return False
    g_first, g_last = str(c.get("firstName") or "").strip(), str(c.get("lastName") or "").strip()
    if (g_first, g_last) == od_name:
        _store_link_name(contact_id, *od_name, pat_num=pat_num)
        return False
    link = known.get("name")
    unchanged_in_ghl = bool(link) and _norm_name(*link) == _norm_name(g_first, g_last)
    only_case = _norm_name(g_first, g_last) == _norm_name(*od_name)   # "justin pawlo" -> "Justin Pawlo"
    if not (unchanged_in_ghl or only_case):
        return False   # the GHL contact now has someone else's name: leave it (and its owner) alone
    try:
        ghl.update_contact_name(contact_id, *od_name)
    except Exception as e:
        log(f"WARNING: couldn't rename contact {contact_id} to Open Dental's '{' '.join(od_name)}': {e}")
        return False
    _store_link_name(contact_id, *od_name, pat_num=pat_num)
    log(f"Contact {contact_id}: renamed '{g_first} {g_last}' -> '{' '.join(od_name)}' to match Open Dental.")
    return True


def _same_person(od, pat_num, first, last):
    """True if Open Dental patient `pat_num` has this first AND last name (case and spaces ignored). If the
    patient can't be read, or the contact has no full name, the link is kept as it was."""
    if not (str(first or "").strip() and str(last or "").strip()):
        return True
    try:
        p = od.get_patient(pat_num)
    except Exception:
        return True
    norm = lambda v: " ".join(str(v or "").lower().split())
    return norm(p.get("FName")) == norm(first) and norm(p.get("LName")) == norm(last)


def _fill_birthdate(od, pat_num, birthdate):
    """Best effort: give a patient who has no birth date in Open Dental the one the contact has in GHL."""
    fn = getattr(od, "set_birthdate_if_missing", None)
    if not birthdate or not fn:
        return
    try:
        if fn(pat_num, birthdate):
            log(f"  Patient {pat_num}: birth date {birthdate} added in Open Dental.")
    except Exception as e:
        log(f"WARNING: couldn't set the birth date of patient {pat_num}: {e}")


def _resolve_patient(od, contact_id, first, last, phone, email, birthdate=None, ghl=None, tags=None, lead_first=False):
    """Find (or, for a GHL booking, create) the Open Dental patient for a
    contact. Returns (pat_num, status, created_now). Remembered per contact:
      "new"       a lead that became a patient through us (found because the
                  clinic added them, or created now): payments count
      "existing"  was already in Open Dental before the lead: no revenue
    This is the ONLY place a patient is ever created in Open Dental."""
    birthdate = _birthdate(birthdate)
    if ghl is not None and contact_id:
        contact_status(ghl, contact_id, tags)   # the contact's tags restore what a restart made us forget
    contacts = load_contacts()
    known = contacts.get(contact_id) or {}
    if known.get("pat_num") and known.get("status") in ("new", "existing"):
        if _same_person(od, known["pat_num"], first, last):
            _fill_birthdate(od, known["pat_num"], birthdate)
            _store_link_name(contact_id, first, last, pat_num=known["pat_num"])
            return known["pat_num"], known["status"], False
        link = known.get("name")
        if link and _norm_name(*link) == _norm_name(first, last):
            # The GHL contact still has the name it was linked with, so it is OPEN DENTAL that changed (the front
            # desk fixed the spelling or a last name): same patient. GHL takes Open Dental's name.
            follow_od_name(od, ghl, contact_id, known["pat_num"])
            _fill_birthdate(od, known["pat_num"], birthdate)
            return known["pat_num"], known["status"], False
        # The contact now carries a different name than the patient it was linked to (a family member took
        # over the contact, say): never put this person's appointments on someone else's chart.
        log(f"WARNING: contact {contact_id} ({first} {last}) was linked to Open Dental patient {known['pat_num']}, "
            f"who has a different name -> not using that patient; looking for the right one.")
        known = {k: v for k, v in known.items() if k not in ("pat_num", "status")}

    found = od.find_patient_by_phone_or_email(
        phone=phone, email=email, first_name=first, last_name=last
    )
    if found:
        pat_num, created = found.get("PatNum"), False
        # A known lead the clinic has since added is "new"; a contact we know
        # nothing about who is already a patient is "existing".
        status = "new" if known.get("status") in ("lead", "new") or (lead_first and lead_first_is_win()) \
            else "existing"
        if status == "new" and known.get("status") != "new":
            known.setdefault("since", datetime.now().strftime("%Y-%m-%d"))   # payments before this aren't the win's
    else:
        extra = {k: v for k, v in (("birthdate", birthdate), ("gender", known.get("gender"))) if v}
        patient = od.create_patient(first, last, phone, email, **extra)
        pat_num, status, created = patient.get("PatNum"), "new", True
        known.setdefault("since", datetime.now().strftime("%Y-%m-%d"))       # a lead booked: a new patient today
    if found:
        _fill_birthdate(od, pat_num, birthdate)
    known.update(status=status, pat_num=pat_num, name=[str(first or "").strip(), str(last or "").strip()])
    contacts[contact_id] = known
    save_contacts(contacts)
    remember_status(ghl, contact_id, status, tags)
    return pat_num, status, created


def _classify_contact(ghl, od, opp, contact, contact_id, field_ids):
    """First time we see a GHL contact: is it a patient already?
    found in Open Dental -> "existing" (box ticked, own column if configured)
    not found            -> "lead" (nothing is created in Open Dental)"""
    contacts = load_contacts()
    if contact_id in contacts:
        known = contact_status(ghl, contact_id, contact.get("tags"))
        if known == "existing":
            # a patient the clinic already had, who has now reached GHL (a form, a tracked call): the card GHL
            # just made for them belongs in the Existing Patient column, not among the leads
            _place_existing_card(ghl, opp, opp.get("id"), contact_id, field_ids)
        return known
    restored = contact_status(ghl, contact_id, contact.get("tags"))
    if restored:
        if restored == "existing":
            _place_existing_card(ghl, opp, opp.get("id"), contact_id, field_ids)
        return restored   # the server had forgotten this contact; GHL's tags remember it
    found = od.find_patient_by_phone_or_email(
        phone=contact.get("phone", ""), email=contact.get("email", ""),
        first_name=contact.get("firstName", ""), last_name=contact.get("lastName", ""),
    )
    opp_id = opp.get("id")
    if found and _lead_first_win(opp):
        # Already the clinic's patient, but they came to GHL as a LEAD first (a form, a call, an ad): a marketing
        # win, counted like a new patient. Not the Existing Patient column: Appointment Booked once they have an
        # appointment, Treatment Started with its value when it is complete.
        contacts[contact_id] = {"status": "new", "pat_num": found.get("PatNum"), "lead_first": True,
                                "since": datetime.now().strftime("%Y-%m-%d")}
        save_contacts(contacts)
        remember_status(ghl, contact_id, "new", contact.get("tags"))
        _sync_existing_checkbox(ghl, opp, opp_id, False, field_ids)
        log(f"Contact {contact_id} is already patient {found.get('PatNum')} but came to GHL as a lead first -> "
            f"marketing win (counted as a new patient, not Existing Patient).")
        if _has_upcoming_appointment(od, found.get("PatNum")):
            try:
                if move_forward(ghl, opp, config.GHL_STAGE_ID_NEW_APPOINTMENT):
                    log(f"  they already have an appointment -> card {opp_id} moved to Appointment Booked.")
            except Exception as e:
                log(f"WARNING: couldn't move card {opp_id} to Appointment Booked: {e}")
        return "new"
    if found:
        contacts[contact_id] = {"status": "existing", "pat_num": found.get("PatNum")}
        save_contacts(contacts)
        remember_status(ghl, contact_id, "existing", contact.get("tags"))
        _place_existing_card(ghl, opp, opp_id, contact_id, field_ids)
        return "existing"
    contacts[contact_id] = {"status": "lead", "pat_num": None}
    save_contacts(contacts)
    remember_status(ghl, contact_id, "lead", contact.get("tags"))
    log(f"Contact {contact_id} isn't in Open Dental -> lead (nothing created there).")
    return "lead"


def lead_first_is_win():
    """LEAD_FIRST_IS_WIN (default True): a GHL lead who turns out to be already the clinic's patient is a marketing
    win (counted like a new patient: Appointment Booked, then Treatment Started with the value), not an Existing
    Patient. False: the old way (Existing Patient column and box, no revenue)."""
    return bool(getattr(config, "LEAD_FIRST_IS_WIN", True))


def _lead_first_win(opp):
    """This card is a GHL lead's (anywhere but the Existing Patient column) and the rule is on."""
    ex = getattr(config, "GHL_STAGE_ID_EXISTING_PATIENT", "")
    return lead_first_is_win() and bool(opp) and not (ex and opp.get("pipelineStageId") == ex)


def _has_upcoming_appointment(od, pat_num):
    """The patient already has a real appointment from today on (best effort: False when it can't be read)."""
    try:
        today = datetime.now().strftime("%Y-%m-%d")
        later = (datetime.now() + timedelta(days=366)).strftime("%Y-%m-%d")
        rows = od.get_appointments(date_start=today, date_end=later, pat_num=pat_num) or []
    except Exception:
        return False
    return any(str(a.get("PatNum")) == str(pat_num) and a.get("AptStatus") not in CANCELLED_APT_STATUSES
               and a.get("AptStatus") not in ("UnschedList", "Planned") for a in rows if isinstance(a, dict))


def _place_existing_card(ghl, opp, opp_id, contact_id, field_ids):
    """This contact is already the clinic's patient: tick the card's "Existing Patient" box and, while the card is
    still sitting in a lead column, move it to the Existing Patient one. A card staff have moved on themselves
    (booked, treatment started, ...) is left where it is."""
    if not opp_id:
        return
    try:
        _sync_existing_checkbox(ghl, opp, opp_id, True, field_ids)
        sid = config.GHL_STAGE_ID_EXISTING_PATIENT
        if sid and _in_lead_stage(ghl, opp) and opp.get("pipelineStageId") != sid:
            ghl.update_opportunity(opp_id, stage_id=sid)
            log(f"Contact {contact_id} is already a patient -> card {opp_id} moved to the Existing Patient column.")
    except Exception as e:
        log(f"WARNING: couldn't mark card {opp_id} as an existing patient's: {e}")


def _sync_existing_checkbox(ghl, opp, opp_id, existing, field_ids):
    """Tick (or clear) the opportunity's "Existing Patient" box to match what we
    found in Open Dental. Only writes when it differs."""
    existing_id = field_ids.get("opportunity", {}).get(
        _field_key("GHL_CUSTOM_FIELD_EXISTING_PATIENT", "existing_patient")
    )
    if not existing_id:
        log("WARNING: no 'Existing Patient' custom field found on opportunities; can't tick it.")
        return
    want = [_existing_label()] if existing else []
    if _field_list(opp, existing_id) == want:
        return
    try:
        ghl.update_opportunity(opp_id, custom_fields=[{"id": existing_id, "field_value": want}])
    except Exception as e:
        log(f"WARNING: couldn't update 'Existing Patient' on opportunity {opp_id}: {e}")


def _book_from_ghl(opp, contact, opp_id, contact_id, apt_datetime, od, ghl, m, field_ids):
    """Book a new Open Dental appointment for this opportunity's contact."""
    first = contact.get("firstName", "")
    last = contact.get("lastName", "")
    pat_num, patient_status, created = _resolve_patient(
        od, contact_id, first, last, contact.get("phone", ""), contact.get("email", ""),
        birthdate=contact.get("dateOfBirth"), ghl=ghl, tags=contact.get("tags"), lead_first=_lead_first_win(opp),
    )
    log(
        f"  Patient {first} {last}: "
        + (
            "not in Open Dental -> added as a new patient."
            if created
            else "already in Open Dental before GHL -> existing patient."
            if patient_status == "existing"
            else "a lead the clinic has now added -> new patient."
        )
    )

    # One patient, one appointment per slot. A booking made on the GHL calendar writes the date onto
    # the card, and that change reaches this function too: the appointment already exists then.
    adopted = False
    clash = _patient_overlaps(od, pat_num, apt_datetime)
    if clash:
        same = [a for a, s in clash
                if s.strftime(APT_FMT) == apt_datetime and str(a.get("AptNum")) not in m]
        if not same:
            log(f"  {first} {last} already has appointment {clash[0][0].get('AptNum')} overlapping "
                f"{apt_datetime} in Open Dental; not booking a second one.")
            return
        apt_num = same[0].get("AptNum")
        adopted = True
        log(f"  {first} {last} already has appointment {apt_num} at {apt_datetime} in Open Dental "
            f"-> linking to it instead of booking a twin.")
    else:
        appointment = od.create_appointment(
            pat_num=pat_num,
            apt_datetime=apt_datetime,
            prov_num=config.OPENDENTAL_DEFAULT_PROV_NUM,
            op=config.OPENDENTAL_DEFAULT_OPERATORY,
            is_new_patient=(patient_status == "new"),
        )
        apt_num = appointment.get("AptNum")

    # Link everything BEFORE attaching procedures, so the Open Dental
    # event this appointment triggers is recognised as ours.
    selected = rs.get_selected_proc_codes(opp, contact, field_ids)
    proc_id = field_ids.get("opportunity", {}).get(
        _field_key("GHL_CUSTOM_FIELD_PROCEDURES", "procedures")
    )
    entry = {
        "opp_id": opp_id,
        "contact_id": contact_id,
        "origin": "ghl" if (not adopted or str(apt_num) in _ghl_booked_apts()) else "od",
        "datetime": apt_datetime,
        "ghl_dt": apt_datetime,
        "cancelled": False,
        "fee": 0.0,  # filled in from Open Dental's fees once the procedures are attached
        "count_value": patient_status == "new",
        "patient_status": patient_status,
        "pat_num": pat_num,
    }
    if selected and not adopted:
        entry["ghl_codes"] = sorted(set(selected))
        entry["labels"] = _field_list(opp, proc_id) if proc_id else None
    m[str(apt_num)] = entry
    save_map(m)
    done = rs.load_synced_opp_ids()
    done.add(opp_id)
    rs.save_synced_opp_ids(done)
    rs.mark_apt_as_synced(apt_num)

    for code in ([] if adopted else (selected or [config.OPENDENTAL_DEFAULT_PROC_CODE])):
        try:
            od.attach_procedure(pat_num, apt_num, code, proc_date=apt_datetime[:10])
        except Exception as e:
            log(f"WARNING: appointment {apt_num} booked but procedure {code} failed: {e}")

    _sync_existing_checkbox(ghl, opp, opp_id, existing=(patient_status == "existing"), field_ids=field_ids)
    if patient_status == "new":
        try:  # the lead has an appointment now: Appointment Booked (value stays $0 until they arrive)
            move_forward(ghl, opp, config.GHL_STAGE_ID_NEW_APPOINTMENT)
        except Exception as e:
            log(f"WARNING: couldn't move the card to Appointment Booked: {e}")
    log(f"{'Linked' if adopted else 'Booked'} {first} {last} on {apt_datetime} (opportunity {opp_id} -> appointment {apt_num}).")


def ghl_opportunity_event(opp_id, ghl, od):
    """An opportunity was created, changed, or closed in GHL."""
    if not opp_id:
        return
    with LOCK:
        opp = ghl.get_opportunity(opp_id)
        contact_id = opp.get("contactId") or (opp.get("contact") or {}).get("id")
        if not contact_id:
            log(f"Opportunity {opp_id} has no contact; skipping.")
            return
        contact = ghl.get_contact(contact_id)
        status = (opp.get("status") or "").lower()

        m = load_map()
        entries = _entries(m, opp_id)
        active = _active(m, opp_id)
        log(
            f"Opportunity {opp_id} '{opp.get('name', '')}': status {status or '?'}, "
            + (f"{len(active)} active appointment(s)" if entries else "not linked to an appointment")
        )
        field_ids = get_field_ids(ghl)
        tagged = rs.has_sync_tag(opp, contact)
        try:
            _classify_contact(ghl, od, opp, contact, contact_id, field_ids)
        except Exception as e:
            log(f"WARNING: couldn't check whether {contact_id} is already a patient: {e}")

        # CANCEL: staff closed the opportunity as lost/abandoned.
        if status in CLOSED_OPP_STATUSES:
            for k, e in active:
                od.break_appointment(int(k))
                e["cancelled"] = True
                save_map(m)
                log(f"Opportunity {opp_id} is {status} -> appointment {k} cancelled.")
            return

        # ---- Already linked to at least one active appointment ------
        if active:
            cur_key = _current_key(m, opp_id)
            entry = m[cur_key]

            # Appointments booked from GHL keep syncing only while tagged.
            if entry.get("origin") == "ghl" and not tagged:
                return

            if tagged:
                g_dt = _norm_dt(rs.get_appt_datetime_raw(opp, contact, field_ids))
                last_dt = entry.get("ghl_dt") or _norm_dt(entry.get("datetime"))
                now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                # The current appointment is over and staff set a new future date:
                # that's a NEW appointment for the same contact and the same card.
                if g_dt and g_dt != last_dt and g_dt > now and _is_past(entry):
                    log(f"Opportunity {opp_id}: new date {g_dt} after a past appointment -> booking a new one.")
                    _book_from_ghl(opp, contact, opp_id, contact_id, g_dt, od, ghl, m, field_ids)
                    return

            _apply_ghl_changes(cur_key, entry, opp, contact, od, ghl, m)
            return

        # ---- No active appointment ---------------------------------
        if not tagged:
            log(
                f"  Not booking it: neither the opportunity nor its contact has the "
                f"tag '{config.GHL_SYNC_TAG}'."
            )
            return
        if not entries and opp_id in rs.load_synced_opp_ids():
            log(f"Opportunity {opp_id} was booked before linking existed; not touching it.")
            return

        raw = rs.get_appt_datetime_raw(opp, contact, field_ids)
        if not raw:
            log(
                f"  Not booking it yet: the 'Appointment Date Time' field is empty. (GHL's own "
                f"'Book or update appointment' calendar tab is not read; type the date into "
                f"the field, e.g. 2026-10-15 14:30.)"
            )
            return
        try:
            apt_datetime = rs.parse_appt_datetime(raw)
        except ValueError:
            log(f"Opportunity {opp_id}: can't parse date '{raw}' (expected YYYY-MM-DD HH:MM).")
            return
        # A date that was already booked and then cancelled isn't booked again.
        if any(apt_datetime in (_entry_dt(e), e.get("ghl_dt")) for _, e in entries):
            log(f"Opportunity {opp_id}: {apt_datetime} was already booked and cancelled; set a new date to rebook.")
            return

        _book_from_ghl(opp, contact, opp_id, contact_id, apt_datetime, od, ghl, m, field_ids)


# ── Payments -> card Value and Treatment Started ───────────────────

def check_payments_for_contact(contact_id, od, ghl):
    """Payments of a NEW patient from Open Dental (cumulative; refunds subtract).
    The first positive payment moves the card forward to Treatment Started.
    In VALUE_MODE "payments" the card Value is set to the total collected; in the
    default "fees" mode the Value is left to the procedure fees. Existing
    patients and leads are skipped: no revenue is credited to them."""
    if fees_mode():
        return  # Value comes from fees and Treatment Started from "Complete": no payment lookup needed
    with LOCK:
        contacts = load_contacts()
        c = contacts.get(contact_id)
        if not c or c.get("status") != "new" or not c.get("pat_num"):
            return
        paid, paid_on = {}, {}
        since = c.get("since") or ""
        for p in od.get_payments(c["pat_num"]) or []:
            if since and str(p.get("PayDate") or "")[:10] and str(p.get("PayDate"))[:10] < since:
                continue   # a patient who was already the clinic's: what they paid before the lead isn't the win's
            paid[str(p.get("PayNum"))] = float(p.get("PayAmt") or 0)
            paid_on[str(p.get("PayNum"))] = str(p.get("PayDate") or "")[:10]   # the dashboard's month-by-month
        dates_new = paid_on != c.get("payment_dates")
        if dates_new:
            c["payment_dates"] = paid_on
        total = round(sum(paid.values()), 2)
        if paid == c.get("counted_payments", {}) and c.get("paid_total") is not None:
            if dates_new:
                save_contacts(contacts)   # first time the dates are kept (the dashboard's months)
            return  # nothing new
        m = load_map()
        opp = _opportunity_for_contact(ghl, m, contact_id)
        if not opp or not opp.get("id"):
            return  # no card yet: try again next time
        if (opp.get("status") or "").lower() in CLOSED_OPP_STATUSES:
            return
        stage = config.GHL_STAGE_ID_TREATMENT_STARTED
        if total > 0 and not stage:
            log("WARNING: GHL_STAGE_ID_TREATMENT_STARTED isn't set in config.py, so the card "
                "can't move to Treatment Started (the Value is still updated).")
        value = None
        if not fees_mode() and total != float(opp.get("monetaryValue") or 0):
            value = total
        moved = move_forward(ghl, opp, stage if total > 0 else None, monetary_value=value)
        c["counted_payments"] = paid
        c["paid_total"] = total
        save_contacts(contacts)
        log(
            f"Payments for contact {contact_id}: ${total:.2f} collected"
            + (" -> moved to Treatment Started." if moved else ".")
        )


def check_all_payments(od, ghl):
    """Timer: payments of every new patient that has a card (payments mode only)."""
    if fees_mode():
        return
    for cid, c in list(load_contacts().items()):
        if c.get("status") == "new" and c.get("pat_num"):
            try:
                check_payments_for_contact(cid, od, ghl)
            except Exception as e:
                log(f"Payment check for contact {cid} failed: {e}")


def check_leads(od, ghl):
    """Timer: has the clinic added any open lead to Open Dental since?
    If so (and they have an upcoming appointment) the lead becomes a new
    patient and the card moves to Appointment Booked. Leads can be weeks old."""
    leads = [cid for cid, c in load_contacts().items() if c.get("status") == "lead"]
    if not leads:
        return
    start = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
    end = (datetime.now() + timedelta(days=90)).strftime("%Y-%m-%d")
    appts = None
    for cid in leads:
        try:
            contact = ghl.get_contact(cid)
            found = od.find_patient_by_phone_or_email(
                phone=contact.get("phone", ""), email=contact.get("email", ""),
                first_name=contact.get("firstName", ""), last_name=contact.get("lastName", ""),
            )
            if not found:
                continue
            if appts is None:
                appts = od.get_appointments(date_start=start, date_end=end)
            mine = [a for a in appts if str(a.get("PatNum")) == str(found.get("PatNum"))
                    and a.get("AptStatus") not in CANCELLED_APT_STATUSES]
            if not mine:
                continue
            log(f"Lead {cid} now has an appointment in Open Dental -> linking it.")
            for a in mine:
                od_appointment_event(a.get("AptNum"), od, ghl, contact_id=cid)
        except Exception as e:
            log(f"Lead check for contact {cid} failed: {e}")


# ── Open Dental not answering (the office computer running the eConnector asleep / off) ──
_OD_DOWN = {"since": None}     # when the 15-minute check first found Open Dental not answering (None = answering)


def od_outage_check(od):
    """Start of the 15-minute check: one small read of today's appointments. Returns
      "up"    Open Dental answers (as usual): the check runs as usual;
      "down"  it doesn't: said ONCE per outage, and the check is skipped (not one error per lead every 15 minutes);
      "back"  it answers again after an outage: the caller runs the full catch-up first (what changed meanwhile)."""
    today = datetime.now().strftime("%Y-%m-%d")
    try:
        od.get_appointments(date_start=today, date_end=today)
    except Exception as e:
        if _OD_DOWN["since"] is None:
            _OD_DOWN["since"] = datetime.now()
            log(f"WARNING: Open Dental isn't answering ({str(e)[:120]}). The office computer that runs the eConnector "
                f"may be asleep or turned off. When it's back on, the sync checks what it missed and does it.")
        return "down"
    return "back" if _od_back("the 15-minute check") else "up"


def od_event_received():
    """An Open Dental change just arrived. During an outage that means it is back: True once (the caller starts the
    catch-up then, instead of waiting for the next 15-minute check). False otherwise."""
    return _od_back("an Open Dental change arrived")


def _od_back(how):
    since = _OD_DOWN["since"]
    if since is None:
        return False
    _OD_DOWN["since"] = None
    mins = max(1, int((datetime.now() - since).total_seconds() // 60))
    log(f"Open Dental answers again (it didn't for {mins} min; {how}) -> checking what was missed.")
    return True


# ── Startup catch-up ────────────────────────────────────────────────

def catch_up(od, ghl):
    """Run once when the server starts, to pick up anything that
    changed while it was off. This is not polling -- it never repeats."""
    log("Catch-up: checking for changes made while the server was offline...")
    m = load_map()
    done = synced_apt_nums()
    start = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
    end = (datetime.now() + timedelta(days=60)).strftime("%Y-%m-%d")
    # One bad record must not stop the rest, so each item has its own try.
    try:
        appts = od.get_appointments(date_start=start, date_end=end)
    except Exception as e:
        appts = []
        log(f"Catch-up (Open Dental side) failed: {e}")
    for appt in appts:
        apt_num = appt.get("AptNum")
        if str(apt_num) not in m and apt_num not in done:
            try:
                od_appointment_event(apt_num, od, ghl)
            except Exception as e:
                log(f"Catch-up: appointment {apt_num} failed: {e}")
    try:
        opps = ghl.get_opportunities(pipeline_id=config.GHL_PIPELINE_ID)
    except Exception as e:
        opps = []
        log(f"Catch-up (GHL side) failed: {e}")
    for opp in opps:
        try:
            ghl_opportunity_event(opp.get("id"), ghl, od)
        except Exception as e:
            log(f"Catch-up: opportunity {opp.get('id')} failed: {e}")
    check_leads(od, ghl)
    check_all_payments(od, ghl)
    log("Catch-up done.")
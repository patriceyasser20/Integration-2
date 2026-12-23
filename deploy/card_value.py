"""Card value worked out from Open Dental itself, stage moves (never backwards), and appointment-time helpers.

Moved out of handlers.py unchanged. handlers.move_forward, handlers._value_after_arrivals, handlers.check_stage_settings,
... still work for every caller (handlers.py itself, webhook_server.py, calendar_sync.py, payments.py, the Oryx sync,
first_run_preview.py, the tests). What comes from the rest of handlers (handlers.log, handlers._trigger_reached,
handlers.APT_FMT, ...) is looked up at the moment it is used, so a test or the server that replaces one of them is still
followed. The two constants APT_FMT and STAGE_SETTINGS stay in handlers.py: other code there uses them as it starts.
"""
import sys
from datetime import datetime, timedelta

import clinic_time
import config
import handlers


def _arrived_total_from_od(od, m, opp_id, opp):
    """Total fees of every arrived (or Complete) appointment, since the card was made, of the new patient(s) on
    this card, read from Open Dental. It doesn't depend on the server's notes, so a restart can neither count a visit
    twice nor forget one. None when it can't be worked out (the caller then uses the notes)."""
    if od is None or not opp:
        return None
    pats = {str(e.get("pat_num")) for _, e in handlers._entries(m, opp_id) if e.get("pat_num") and e.get("count_value", True)}
    if not pats:
        return None
    from datetime import date, timedelta
    since = str((opp or {}).get("createdAt") or (opp or {}).get("dateAdded") or "")[:10]
    try:
        date.fromisoformat(since)
    except ValueError:
        since = (clinic_time.today() - timedelta(days=365)).isoformat()
    linked = [str(handlers._entry_dt(e))[:10] for _, e in handlers._entries(m, opp_id) if handlers._entry_dt(e)]
    if linked and min(linked) < since:
        since = min(linked)   # a visit already linked to this card always counts, whatever the card's date
    until = (clinic_time.today() + timedelta(days=400)).isoformat()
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
                            or a.get("AptStatus") in handlers.CANCELLED_APT_STATUSES or not handlers._trigger_reached(a)):
                        continue
                    seen.add(num)
                    total += sum(float(p.get("ProcFee", 0) or 0) for p in od.get_procedures_for_appointment(num))
                if len(page) < 100:
                    break
                offset += 100
        return round(total, 2)
    except Exception as e:
        handlers.log(f"WARNING: couldn't add up the arrived visits from Open Dental ({e}); using the server's notes.")
        return None


def _value_after_arrivals(m, opp_id, current, od=None, opp=None):
    """The card's Value once patients have arrived: the TOTAL of the fees of the card's arrived
    appointments (a $100 visit, then a $50 visit arrives -> $150). It is a total worked out
    from the appointments, never "what the card holds + this fee": adding to the card's current
    Value counted the same visit again every time the server restarted and forgot it had counted it
    (one $192 visit showed $960 after five restarts). Returns None when nothing arrived yet or the Value
    is already right, so it is never reset to 0."""
    total, any_arrived = 0.0, False
    for _, e in handlers._active(m, opp_id):
        if e.get("arrived") and e.get("count_value", True):
            fee = float(e.get("fee") or 0)
            total += fee
            e["counted_fee"] = fee
            any_arrived = True
    if handlers.fees_mode():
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


def check_stage_settings(ghl):
    """At start-up: each stage setting must be a stage of GHL_PIPELINE_ID. A wrong one (e.g. another clinic's id
    left in config.py) is named in the log, instead of only failing later with GHL's "stageId must be one of"."""
    try:
        order = list(ghl.get_pipeline_stage_ids(config.GHL_PIPELINE_ID) or [])
    except Exception as e:
        handlers.log(f"Stage check: couldn't read pipeline {config.GHL_PIPELINE_ID} ({str(e)[:150]}).")
        return False
    if not order:
        handlers.log(f"WARNING: Stage check: pipeline GHL_PIPELINE_ID = {config.GHL_PIPELINE_ID} wasn't found in this GHL "
            f"location (or has no stages).")
        return False
    ok = True
    for name in handlers.STAGE_SETTINGS:
        val = str(getattr(config, name, "") or "")
        if not val:
            handlers.log(f"Stage check: {name} is not set.")
        elif val in order:
            handlers.log(f"Stage check: {name} = {val} OK.")
        else:
            ok = False
            handlers.log(f"WARNING: Stage check: {name} = {val} is NOT a stage of pipeline {config.GHL_PIPELINE_ID}. "
                f"Cards can't be moved there. Set CFG_{name} in this clinic's settings (CFG_ wins over config.py).")
    return ok


def _no_show_stage():
    return getattr(config, "GHL_STAGE_ID_NO_SHOW", "") or ""


def _stage_order(ghl):
    try:
        return list(ghl.get_pipeline_stage_ids(config.GHL_PIPELINE_ID))
    except Exception as e:
        handlers.log(f"WARNING: couldn't read the pipeline's stage order: {e}")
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
                handlers.log(f"Opportunity {opp['id']} moved back from a follow-up pipeline into the main pipeline.")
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
    dt = handlers._entry_dt(entry)
    return bool(dt) and dt < clinic_time.now().strftime("%Y-%m-%d %H:%M:%S")


def _apt_span(a):
    """(start, end) of an Open Dental appointment, or None. One Pattern character = 5 minutes."""
    try:
        start = datetime.strptime(str(a.get("AptDateTime") or "")[:19], handlers.APT_FMT)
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
        start = datetime.strptime(apt_datetime[:19], handlers.APT_FMT)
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
    return {str(v.get("apt_num")) for v in (handlers._load(path).get("ghl") or {}).values()}

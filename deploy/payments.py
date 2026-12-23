"""Payments -> card Value and Treatment Started, and the 15-minute check of open leads.

Moved out of handlers.py unchanged. handlers.check_payments_for_contact, handlers.check_all_payments and
handlers.check_leads still work for every caller (handlers.py itself, webhook_server.py, catchup.py, the tests). What
comes from the rest of handlers (handlers.log, handlers.LOCK, handlers.od_appointment_event, ...) is looked up at the
moment it is used, so a test or the server that replaces one of them is still followed.
"""
from datetime import timedelta

import clinic_time
import config
import handlers


def check_payments_for_contact(contact_id, od, ghl):
    """Payments of a NEW patient from Open Dental (cumulative; refunds subtract).
    The first positive payment moves the card forward to Treatment Started.
    In VALUE_MODE "payments" the card Value is set to the total collected; in the
    default "fees" mode the Value is left to the procedure fees. Existing
    patients and leads are skipped: no revenue is credited to them."""
    if handlers.fees_mode():
        return  # Value comes from fees and Treatment Started from "Complete": no payment lookup needed
    with handlers.LOCK:
        contacts = handlers.load_contacts()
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
                handlers.save_contacts(contacts)   # first time the dates are kept (the dashboard's months)
            return  # nothing new
        m = handlers.load_map()
        opp = handlers._opportunity_for_contact(ghl, m, contact_id)
        if not opp or not opp.get("id"):
            return  # no card yet: try again next time
        if (opp.get("status") or "").lower() in handlers.CLOSED_OPP_STATUSES:
            return
        stage = config.GHL_STAGE_ID_TREATMENT_STARTED
        if total > 0 and not stage:
            handlers.log("WARNING: GHL_STAGE_ID_TREATMENT_STARTED isn't set in config.py, so the card "
                "can't move to Treatment Started (the Value is still updated).")
        value = None
        if not handlers.fees_mode() and total != float(opp.get("monetaryValue") or 0):
            value = total
        moved = handlers.move_forward(ghl, opp, stage if total > 0 else None, monetary_value=value)
        c["counted_payments"] = paid
        c["paid_total"] = total
        handlers.save_contacts(contacts)
        handlers.log(
            f"Payments for contact {contact_id}: ${total:.2f} collected"
            + (" -> moved to Treatment Started." if moved else ".")
        )


def check_all_payments(od, ghl):
    """Timer: payments of every new patient that has a card (payments mode only)."""
    if handlers.fees_mode():
        return
    for cid, c in list(handlers.load_contacts().items()):
        if c.get("status") == "new" and c.get("pat_num"):
            try:
                check_payments_for_contact(cid, od, ghl)
            except Exception as e:
                handlers.log(f"Payment check for contact {cid} failed: {e}")


def check_leads(od, ghl):
    """Timer: has the clinic added any open lead to Open Dental since?
    If so (and they have an upcoming appointment) the lead becomes a new
    patient and the card moves to Appointment Booked. Leads can be weeks old."""
    leads = [cid for cid, c in handlers.load_contacts().items() if c.get("status") == "lead"]
    if not leads:
        return
    start = (clinic_time.today() - timedelta(days=1)).isoformat()
    end = (clinic_time.today() + timedelta(days=90)).isoformat()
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
                    and a.get("AptStatus") not in handlers.CANCELLED_APT_STATUSES]
            if not mine:
                continue
            handlers.log(f"Lead {cid} now has an appointment in Open Dental -> linking it.")
            for a in mine:
                handlers.od_appointment_event(a.get("AptNum"), od, ghl, contact_id=cid)
        except Exception as e:
            handlers.log(f"Lead check for contact {cid} failed: {e}")

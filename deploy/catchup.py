"""The start-up catch-up: what changed while the server was off (or Open Dental didn't answer).

Moved out of handlers.py unchanged. handlers.catch_up still works (webhook_server.py calls it). Everything else comes
from handlers at the moment it is used (handlers.load_map, handlers.od_appointment_event, ...), so a test or the server
that replaces one of them is still followed.
"""
from datetime import timedelta

import clinic_time
import config
import handlers


def catch_up(od, ghl):
    """Run once when the server starts, to pick up anything that
    changed while it was off. This is not polling -- it never repeats."""
    handlers.log("Catch-up: checking for changes made while the server was offline...")
    m = handlers.load_map()
    done = handlers.synced_apt_nums()
    start = (clinic_time.today() - timedelta(days=1)).isoformat()
    end = (clinic_time.today() + timedelta(days=60)).isoformat()
    # One bad record must not stop the rest, so each item has its own try.
    try:
        appts = od.get_appointments(date_start=start, date_end=end)
    except Exception as e:
        appts = []
        handlers.log(f"Catch-up (Open Dental side) failed: {e}")
    for appt in appts:
        apt_num = appt.get("AptNum")
        if str(apt_num) not in m and apt_num not in done:
            try:
                handlers.od_appointment_event(apt_num, od, ghl)
            except Exception as e:
                handlers.log(f"Catch-up: appointment {apt_num} failed: {e}")
    try:
        opps = ghl.get_opportunities(pipeline_id=config.GHL_PIPELINE_ID)
    except Exception as e:
        opps = []
        handlers.log(f"Catch-up (GHL side) failed: {e}")
    for opp in opps:
        try:
            handlers.ghl_opportunity_event(opp.get("id"), ghl, od)
        except Exception as e:
            handlers.log(f"Catch-up: opportunity {opp.get('id')} failed: {e}")
    handlers.check_leads(od, ghl)
    handlers.check_all_payments(od, ghl)
    handlers.log("Catch-up done.")

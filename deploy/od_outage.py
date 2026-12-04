"""Open Dental not answering (the office computer that runs the eConnector asleep or off).

Moved out of handlers.py unchanged. handlers.od_outage_check / handlers.od_event_received still work (webhook_server.py
calls them). Everything else comes from handlers at the moment it is used (handlers.log, ...), so a test or the
server that replaces one of them is still followed.
"""
from datetime import datetime

import handlers
import pms_health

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
        pms_health.failed()   # for the server's alert email (Dec 4)
        if _OD_DOWN["since"] is None:
            _OD_DOWN["since"] = datetime.now()
            handlers.log(f"WARNING: Open Dental isn't answering ({str(e)[:120]}). The office computer that runs the "
                         f"eConnector may be asleep or turned off. When it's back on, the sync checks what it missed "
                         f"and does it.")
        return "down"
    pms_health.ok()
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
    handlers.log(f"Open Dental answers again (it didn't for {mins} min; {how}) -> checking what was missed.")
    return True

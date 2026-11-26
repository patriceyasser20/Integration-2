"""Lists one patient's visits and their values, found by one of their appointment numbers, to check a card's value.
Run: python tools/oryx_visits.py 148216

Prints dates, statuses and amounts only (no names). The card's value = the total of the checked-out visits since the
card was created (visits older than ORYX_PROC_LOOKBACK_DAYS, default 14, show "-": their value was recorded at
their checkout). Nothing is written anywhere.
"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))   # the program's files: one folder up from tools/
import sys
from datetime import date, timedelta

import config
from pms.oryx import client as oryx_client

config.ORYX_PIPELINE = False


def main():
    if len(sys.argv) < 2:
        print("Usage: python tools/oryx_visits.py <appointment number>")
        return
    apt = sys.argv[1].strip()
    c = oryx_client.OryxClient()
    today = date.today()
    apts = c.get_appointments(str(today - timedelta(days=365)), str(today + timedelta(days=60)))
    me = next((a for a in apts if a["AptNum"] == apt), None)
    if not me:
        print(f"Appointment {apt} wasn't found in the last year / next 60 days.")
        return
    mine = sorted((a for a in apts if a.get("PatNum") == me.get("PatNum")), key=lambda a: a["AptDateTime"])
    print(f"Patient of appointment {apt}: {len(mine)} appointment(s) in the last year / next 60 days\n")
    total = 0.0
    for a in mine:
        out = oryx_client.checked_out(a.get("OryxStatus"))
        value = "-"
        if out:
            procs = c.get_procedures_for_appointment(a["AptNum"])
            if procs:
                v = sum(p["ProcFee"] for p in procs)
                total += v
                value = f"${v:,.2f}"
        mark = "  <- this one" if a["AptNum"] == apt else ""
        print(f"  appt {a['AptNum']:>8}  {a['AptDateTime'][:16]}  {a.get('OryxStatus', ''):<24} {value}{mark}")
    print(f"\nTotal of the checked-out visits whose value could be read: ${total:,.2f}")


if __name__ == "__main__":
    main()

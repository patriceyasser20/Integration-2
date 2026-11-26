"""Checks, against the real Oryx, that the program finds each appointment's procedures and fees (the pipeline card
value).  Run: python tools/oryx_check_fees.py

For checked-out appointments of the last few days and booked ones of the next few, it shows how many of the
appointment's procedures were found in the procedures report of its day, and the value the card would get.
Expected: all found for checked-out ones (Oryx lists procedures changed since a date; they change at checkout),
none for future ones yet (their value is filled in at checkout).
Prints only appointment numbers, statuses, counts and amounts: no patient details. Nothing is written anywhere.
"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))   # the program's files: one folder up from tools/
import time
from datetime import date, timedelta

import config
from pms.oryx import client as oryx_client

config.ORYX_PIPELINE = False   # names / phones aren't needed here


def main():
    c = oryx_client.OryxClient()
    today = date.today()
    print("=== Procedures report size per day (rows returned, seconds)")
    for d in (today - timedelta(days=3), today - timedelta(days=1), today, today + timedelta(days=2)):
        t0 = time.time()
        try:
            c._proc_index = None   # each date read on its own here, to see the report's size
            n = len(c._procedures_on(d.isoformat()))
            print(f"  {d}: {n:>6} rows  ({time.time() - t0:.1f} s)")
        except Exception as e:
            print(f"  {d}: couldn't read ({str(e)[:150]})")

    for title, first, last, want in (("CHECKED OUT, last 4 days", today - timedelta(days=4), today - timedelta(days=1), "checkedout"),
                                     ("BOOKED, next 4 days", today + timedelta(days=1), today + timedelta(days=4), "")):
        apts = c.get_appointments(first.isoformat(), last.isoformat())
        apts = [a for a in apts if a.get("ProcIds") and (oryx_client.checked_out(a.get("OryxStatus")) if want else True)]
        print(f"\n=== {title}: {len(apts)} appointment(s) with procedures; the first 15:")
        found_all = total_apts = 0
        for a in apts[:15]:
            procs = c.get_procedures_for_appointment(a["AptNum"])
            rows = c._procedures_on(a["AptDateTime"][:10])
            found = sum(1 for p in a["ProcIds"] if str(p) in rows)
            value = sum(p["ProcFee"] for p in procs)
            total_apts += 1
            found_all += found == len(a["ProcIds"])
            print(f"  appt {a['AptNum']:>8}  {a['AptDateTime'][:16]}  {a.get('OryxStatus', ''):<24} "
                  f"procedures found {found}/{len(a['ProcIds'])}  counted {len(procs)}  value ${value:,.2f}")
        if total_apts:
            print(f"  -> all procedures found for {found_all} of {total_apts} appointment(s)")


if __name__ == "__main__":
    main()

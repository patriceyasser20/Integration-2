"""Lists every appointment status Oryx uses, and how often, so we know which one means "arrived", "completed",
"no show", ...  Run: python tools/oryx_statuses.py

Reads the last 60 days (finished appointments carry their final status) and the next 14 days. Also lists the
procedure statuses and states (they hold the fees). Only status names and counts are printed: no patient details.
Nothing is written anywhere.
"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))   # the program's files: one folder up from tools/
from collections import Counter
from datetime import date, timedelta

from pms.oryx import client as oryx_client


def main():
    c = oryx_client.OryxClient()
    today = date.today()

    def statuses(first, last):
        rows = oryx_client._rows(c._get(f"/api/dso/v2/report/appointments/{first}/{last}", {"json": "true"}))
        return Counter(str(r.get("status")) for r in rows if isinstance(r, dict)), len(rows)

    for title, first, last in (("PAST 60 days (final statuses)", today - timedelta(days=60), today - timedelta(days=1)),
                               ("TODAY", today, today),
                               ("NEXT 14 days", today + timedelta(days=1), today + timedelta(days=14))):
        try:
            counts, n = statuses(first, last)
        except Exception as e:
            print(f"\n=== {title}: couldn't read ({str(e)[:150]})")
            continue
        print(f"\n=== Appointment statuses, {title} ({first} .. {last}): {n} appointment(s)")
        for status, k in counts.most_common():
            print(f"  {k:>6}  {status}")

    # tag1 / tag2: clinics often mark no-shows / broken appointments there. Counted per status, past 60 days.
    try:
        rows = oryx_client._rows(c._get(f"/api/dso/v2/report/appointments/{today - timedelta(days=60)}/"
                                        f"{today - timedelta(days=1)}", {"json": "true"}))
        tags = Counter()
        for r in rows:
            if isinstance(r, dict):
                for k in ("tag1", "tag2"):
                    v = str(r.get(k) or "").strip()
                    if v:
                        tags[(str(r.get("status")), k, v)] += 1
        print("\n=== Tags on past appointments (status / field / tag): " + ("none used" if not tags else ""))
        for (status, k, v), n in tags.most_common(40):
            print(f"  {n:>6}  {status:<24} {k}: {v}")
    except Exception as e:
        print(f"\n(tags not readable: {str(e)[:150]})")

    proc_status, proc_state, total = Counter(), Counter(), 0
    for d in range(1, 31, 2):
        try:
            for r in oryx_client._rows(c._get(f"/api/dso/v2/report/procedures/{today - timedelta(days=d)}", {"json": "true"})):
                if isinstance(r, dict):
                    proc_status[str(r.get("status"))] += 1
                    proc_state[str(r.get("state"))] += 1
                    total += 1
        except Exception as e:
            print(f"\n(procedures not readable: {str(e)[:150]})")
            break
    print(f"\n=== Procedure statuses (sample of 15 days in the last month): {total} procedure(s)")
    for status, k in proc_status.most_common():
        print(f"  {k:>6}  {status}")
    print("\n=== Procedure states")
    for state, k in proc_state.most_common():
        print(f"  {k:>6}  {state}")


if __name__ == "__main__":
    main()

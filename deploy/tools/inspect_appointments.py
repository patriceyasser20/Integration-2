"""
Lists Open Dental appointments for a date range and says where each one came
from, using the sync's own records (apt_map.json and block_map.json).

  python tools/inspect_appointments.py                      next 14 days
  python tools/inspect_appointments.py 2026-10-12 2026-10-14
"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))   # the program's files: one folder up from tools/
import json
import os
import sys
from datetime import datetime, timedelta

from opendental_client import OpenDentalClient


def load(path):
    if os.path.exists(path):
        with open(path) as f:
            return json.load(f)
    return {}


def origin(apt_num, apt_map, blocks):
    key = str(apt_num)
    for ev_id, v in blocks.get("ghl", {}).items():
        if str(v.get("apt_num")) == key:
            return f"GHL  - booked on the GHL calendar (event {ev_id})"
    e = apt_map.get(key)
    if e and e.get("origin") == "ghl":
        return "GHL  - booked from a GHL opportunity (Appointment Date Time field)"
    if key in blocks.get("od", {}):
        return "Open Dental - created in Open Dental (it is mirrored to GHL as a blocked slot)"
    if e:
        return "Open Dental - created in Open Dental (linked to a GHL opportunity)"
    return "UNKNOWN - the sync has no record of it (made before the sync, or the sync was off)"


def main():
    start = sys.argv[1] if len(sys.argv) > 1 else datetime.now().strftime("%Y-%m-%d")
    end = sys.argv[2] if len(sys.argv) > 2 else (datetime.now() + timedelta(days=14)).strftime("%Y-%m-%d")
    od = OpenDentalClient()
    apt_map, blocks = load("apt_map.json"), load("block_map.json")
    appts = od.get_appointments(date_start=start, date_end=end)
    print(f"{len(appts)} appointment(s) from {start} to {end}\n")
    for a in sorted(appts, key=lambda x: x.get("AptDateTime", "")):
        try:
            p = od.get_patient(a.get("PatNum"))
            name = f"{p.get('FName', '')} {p.get('LName', '')}".strip()
        except Exception:
            name = f"PatNum {a.get('PatNum')}"
        mins = 5 * len(a.get("Pattern") or "")
        print(f"AptNum {a.get('AptNum')}: {a.get('AptDateTime')}  ({mins} min)  {name}")
        print(f"    operatory={a.get('Op')}  provider={a.get('ProvNum')}  status={a.get('AptStatus')}")
        print(f"    source: {origin(a.get('AptNum'), apt_map, blocks)}\n")


if __name__ == "__main__":
    main()

"""Lists the operatory numbers and provider numbers of the clinic's Open Dental.
Use them in config.py: CALENDAR_MAP ("op" and "prov") and OPENDENTAL_DEFAULT_PROV_NUM.

Run from the clinic's folder:   python list_clinic_setup.py
"""
import requests

import config
from opendental_client import OpenDentalClient


def get(od, path):
    r = requests.get(f"{od.base_url}/{path}", headers=od.headers, params={"Offset": 0}, timeout=30)
    if r.status_code >= 400:
        print(f"  (couldn't read /{path}: HTTP {r.status_code} {r.text[:200]})")
        return []
    data = r.json()
    return data if isinstance(data, list) else []


def pick(row, *names):
    for n in names:
        if n in row and row[n] not in (None, ""):
            return row[n]
    return ""


od = OpenDentalClient()

print("OPERATORIES  (use OpNum as \"op\" in CALENDAR_MAP)")
for o in get(od, "operatories"):
    hidden = " [hidden]" if o.get("IsHidden") in (True, "true", "True", 1, "1") else ""
    print(f"  OpNum={pick(o, 'OpNum'):<4} name={pick(o, 'OpName', 'Abbrev')}{hidden}"
          f"   dentist ProvNum={pick(o, 'ProvDentist')}  hygienist ProvNum={pick(o, 'ProvHygienist')}")

print("\nPROVIDERS  (use ProvNum as \"prov\" and in OPENDENTAL_DEFAULT_PROV_NUM)")
for p in get(od, "providers"):
    hidden = " [hidden]" if p.get("IsHidden") in (True, "true", "True", 1, "1") else ""
    name = f"{pick(p, 'FName')} {pick(p, 'LName')}".strip() or pick(p, 'Abbr')
    print(f"  ProvNum={pick(p, 'ProvNum'):<4} {name}  ({pick(p, 'Abbr')}){hidden}")

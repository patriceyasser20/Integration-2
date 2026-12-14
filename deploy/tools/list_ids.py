"""Prints the ids you need for CALENDAR_MAP in config.py.  Run: python tools/list_ids.py"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))   # the program's files: one folder up from tools/
import requests
import config
import pms
from ghl_client import GHLClient

ghl = GHLClient()
r = requests.get(f"{config.GHL_BASE_URL}/users/", headers=ghl.headers,
                 params={"locationId": config.GHL_LOCATION_ID}, timeout=30)
print("GHL users  (status", r.status_code, ")")
if r.ok:
    for u in r.json().get("users", []):
        print(f"  ghl_user_id={u.get('id')}   name={u.get('name') or (str(u.get('firstName') or '') + ' ' + str(u.get('lastName') or '')).strip()}"
              f"   email={u.get('email')}")
else:
    print("  ", r.text[:200], "\n  -> the token needs the users.readonly scope (the calendar team members below still show the ids)")
print()
h = dict(ghl.headers); h["Version"] = "2021-04-15"
r = requests.get(f"{config.GHL_BASE_URL}/calendars/", headers=h,
                 params={"locationId": config.GHL_LOCATION_ID}, timeout=30)
print("GHL calendars  (status", r.status_code, ")")
if r.status_code >= 400:
    print("  ", r.text, "\n  -> the token probably needs the calendars.readonly scope")
for c in r.json().get("calendars", []) if r.ok else []:
    print(f"  id={c.get('id')}   name={c.get('name')}   active={c.get('isActive')}")
    try:
        full = ghl.get_calendar(c.get("id"))
        for t in full.get("teamMembers") or []:
            print(f"      team member: ghl_user_id={t.get('userId')}")
    except Exception as e:
        print("      (couldn't read team members:", e, ")")

r = requests.get(f"{config.GHL_BASE_URL}/opportunities/pipelines", headers=ghl.headers,
                 params={"locationId": config.GHL_LOCATION_ID}, timeout=30)
print("\nGHL pipelines and stages  (status", r.status_code, ")")
if r.ok:
    for p in r.json().get("pipelines", []):
        print(f"  pipeline: {p.get('name')}   id={p.get('id')}")
        for i, s in enumerate(p.get("stages", []), 1):
            print(f"      {i}. {s.get('name')}   stage_id={s.get('id')}")
else:
    print("  ", r.text[:200], "\n  -> the token probably needs the opportunities read scope")

if pms.name() != "opendental":
    print("\n(The practice system isn't Open Dental: for Oryx chairs and providers run  python oryx_probe.py)")
    raise SystemExit
from opendental_client import OpenDentalClient
od = OpenDentalClient()
for label, path in (("Open Dental operatories", "operatories"), ("Open Dental providers", "providers")):
    r = getattr(od, "_http", requests).get(f"{od.base_url}/{path}", headers=od.headers, timeout=30)
    print(f"\n{label}  (status {r.status_code})")
    if r.ok:
        for x in r.json():
            if path == "operatories":
                print(f"  op={x.get('OperatoryNum')}   name={x.get('OpName')}   abbr={x.get('Abbrev')}")
            else:
                print(f"  prov={x.get('ProvNum')}   name={x.get('FName')} {x.get('LName')}   abbr={x.get('Abbr')}")
    else:
        print("  ", r.text[:200])

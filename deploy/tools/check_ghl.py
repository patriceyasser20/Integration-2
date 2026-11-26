"""Checks the GHL token and location the program is using.  Run: python tools/check_ghl.py

Prints where each value comes from (a Windows/terminal environment variable wins over config.py), only the first and
last characters of the token, and whether GHL accepts the pair. Nothing is changed anywhere.
"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))   # the program's files: one folder up from tools/
import os

import requests

import config


def masked(v):
    v = str(v or "")
    return f"{v[:8]}...{v[-4:]}  ({len(v)} characters)" if len(v) > 14 else ("(empty)" if not v else "(too short)")


for name in ("GHL_PRIVATE_TOKEN", "GHL_LOCATION_ID"):
    val = getattr(config, name, "")
    src = "an ENVIRONMENT VARIABLE (it overrides config.py)" if os.environ.get(name) else "config.py"
    shown = masked(val) if name == "GHL_PRIVATE_TOKEN" else repr(val)
    print(f"{name}: {shown}\n    from {src}")
    if str(val) != str(val).strip():
        print("    !! has a space or line break at the start or end: remove it")

token, loc = str(config.GHL_PRIVATE_TOKEN).strip(), str(config.GHL_LOCATION_ID).strip()
h = {"Authorization": f"Bearer {token}", "Version": "2021-04-15", "Accept": "application/json"}
r = requests.get(f"{config.GHL_BASE_URL}/calendars/", headers=h, params={"locationId": loc}, timeout=30)
print(f"\nGHL says (status {r.status_code}):")
if r.ok:
    print(f"    OK: the token works for this location ({len(r.json().get('calendars', []))} calendar(s) found)")
else:
    print("    " + r.text[:300])
    if "not accessible" in r.text or "does not have access" in r.text:
        print("\n    -> The token and the location ID are from different GHL accounts. Check:\n"
              "       1. the location ID: open the Mississauga sub-account in the browser; it is the part after\n"
              "          /location/ in the address bar (app.gohighlevel.com/v2/location/<THIS>/...)\n"
              "       2. the token was created INSIDE that sub-account (its Settings -> Private Integrations),\n"
              "          not in the agency's settings: an agency token gives exactly this error\n"
              "       3. if 'from an ENVIRONMENT VARIABLE' is shown above, open a new terminal")
    elif "scope" in r.text.lower():
        print("\n    -> The token and location match, but the token is missing the 'View Calendars' scope.")

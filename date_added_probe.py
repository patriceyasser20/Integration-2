"""TEST on Demo: does GHL let us set a contact's "Date added" (dateAdded) to an older date? Run on the Render Shell.

    python date_added_probe.py demo

Makes ONE test contact "Zz DateTest" (no phone, no email, so no workflow can message anyone), tries to give it
2020-01-15 10:30 three ways, prints what GHL kept, then DELETES the test contact. Nothing else is touched.
  A. dateAdded sent when the contact is created
  B. dateAdded sent in an update afterwards
  C. dateAdded sent through the upsert endpoint
"""
import os
import subprocess
import sys
import time

CID = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else ""

if os.environ.get("DATETEST_CHILD") != "1":
    if not CID:
        print(__doc__); sys.exit(1)
    sys.path.insert(0, os.getcwd())
    import launcher
    ids = list(dict.fromkeys(launcher.clinic_ids(os.environ) + [CID]))
    env = launcher.child_environment(CID, ids, os.environ, 0, "/tmp/datetest_data")
    env["DATETEST_CHILD"] = "1"
    env["PYTHONPATH"] = os.getcwd()
    sys.exit(subprocess.run([sys.executable, __file__] + sys.argv[1:], env=env).returncode)

import requests

import config
import envconfig
envconfig.apply()
from ghl_client import GHLClient

g = GHLClient()
WANT = "2020-01-15T10:30:00.000Z"
DEMO = "HbEcv6yEQtfVJEqIf7rJ"


def get(cid):
    r = requests.get(f"{g.base_url}/contacts/{cid}", headers=g.headers, timeout=30)
    return (r.json().get("contact") or {}) if r.status_code < 400 else {}


def delete(cid):
    r = requests.delete(f"{g.base_url}/contacts/{cid}", headers=g.headers, timeout=30)
    print(f"    test contact deleted: HTTP {r.status_code}")


def main():
    print(f'Clinic "{CID}"   GHL location {config.GHL_LOCATION_ID}')
    if config.GHL_LOCATION_ID != DEMO:
        print("This test only runs on Demo. Stopped."); return 1
    base = {"locationId": config.GHL_LOCATION_ID, "firstName": "Zz", "lastName": "DateTest", "tags": ["date test"]}

    print("\nA. dateAdded sent when creating")
    r = requests.post(f"{g.base_url}/contacts/", headers=g.headers, json=dict(base, dateAdded=WANT), timeout=30)
    print(f"    create: HTTP {r.status_code} {'' if r.status_code < 400 else r.text[:200]}")
    if r.status_code >= 400:
        r = requests.post(f"{g.base_url}/contacts/", headers=g.headers, json=base, timeout=30)
        print(f"    created without it instead: HTTP {r.status_code}")
    cid = (r.json().get("contact") or {}).get("id") if r.status_code < 400 else None
    if not cid:
        print("    couldn't make the test contact. Stopped."); return 1
    time.sleep(2)
    print(f"    GHL now shows dateAdded = {get(cid).get('dateAdded')}")

    print("\nB. dateAdded sent in an update")
    r = requests.put(f"{g.base_url}/contacts/{cid}", headers=g.headers, json={"dateAdded": WANT}, timeout=30)
    print(f"    update: HTTP {r.status_code} {'' if r.status_code < 400 else r.text[:200]}")
    time.sleep(2)
    print(f"    GHL now shows dateAdded = {get(cid).get('dateAdded')}")

    print("\nC. dateAdded sent through upsert")
    r = requests.post(f"{g.base_url}/contacts/upsert", headers=g.headers,
                      json=dict(base, dateAdded=WANT, email="zz.datetest.noreply@example.com"), timeout=30)
    print(f"    upsert: HTTP {r.status_code} {'' if r.status_code < 400 else r.text[:200]}")
    up = (r.json().get("contact") or {}).get("id") if r.status_code < 400 else None
    time.sleep(2)
    if up:
        print(f"    GHL now shows dateAdded = {get(up).get('dateAdded')}")

    print("\nCleaning up")
    for x in dict.fromkeys([cid, up]):
        if x:
            delete(x)
    print(f"\nWanted {WANT}. If any line above shows 2020-01-15, GHL keeps the original date that way.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""READ-ONLY list for the front desk: names with 2+ GHL contacts that have NO phone and NO email (possible duplicates
a person must check). Render Shell. The output holds patient names: keep it inside the team.

    python tools/same_name_report.py mississauga

For each name: how many patients Oryx has with that name (1 = they are all the same person -> merge in GHL; 2+ =
maybe different people, e.g. parent and child), and per contact: id, created date, tags, cards, the Oryx patient the
sync linked it to. Also written to /var/data/<clinic>/same_name_report.csv. Nothing is changed.
"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))   # the program's files: one folder up from tools/
import csv
import json
import os
import subprocess
import sys
import time
from collections import defaultdict

CID = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else ""

if os.environ.get("SNR_CHILD") != "1":
    if not CID:
        print(__doc__); sys.exit(1)
    sys.path.insert(0, os.getcwd())
    import launcher
    launcher.load_encrypted_store(os.environ)   # the keys kept in the encrypted store, as the server loads them
    ids = list(dict.fromkeys(launcher.clinic_ids(os.environ) + [CID]))
    env = launcher.child_environment(CID, ids, os.environ, 0, "/tmp/snr_data")
    env["SNR_CHILD"] = "1"
    env["PYTHONPATH"] = os.getcwd()
    sys.exit(subprocess.run([sys.executable, __file__] + sys.argv[1:], env=env).returncode)

import requests

import config
import envconfig
envconfig.apply()
import pms
from ghl_client import GHLClient

g = GHLClient()


def call(method, url, **kw):
    r = None
    for attempt in range(6):
        try:
            r = requests.request(method, url, headers=g.headers, timeout=45, **kw)
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout):
            time.sleep(5 * (attempt + 1)); continue
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(8 * (attempt + 1)); continue
        time.sleep(0.12)
        return r
    return r


def all_contacts():
    out, after = [], None
    while True:
        body = {"locationId": config.GHL_LOCATION_ID, "pageLimit": 100}
        if after:
            body["searchAfter"] = after
        r = call("POST", f"{g.base_url}/contacts/search", json=body)
        if r is None or r.status_code >= 400:
            raise SystemExit(f"Couldn't read the GHL contacts (HTTP {getattr(r, 'status_code', '?')}). Stopped.")
        rows = r.json().get("contacts") or []
        out += rows
        if len(rows) < 100 or not rows[-1].get("searchAfter"):
            return out
        after = rows[-1]["searchAfter"]


def full(first, last):
    return " ".join(f"{first or ''} {last or ''}".lower().split())


def main():
    print(f'Clinic "{CID}"   GHL location {config.GHL_LOCATION_ID}   READ-ONLY (names: keep inside the team)')
    od = pms.make_client()
    oryx = defaultdict(list)
    if hasattr(od, "_refresh_directory"):
        od._refresh_directory(force=True)
        for pid, r in od._directory.items():
            oryx[full(r.get("FName"), r.get("LName"))].append(str(pid))
    cm = json.load(open(f"/var/data/{CID}/contact_map.json"))
    print("Reading every GHL contact ...")
    groups = defaultdict(list)
    for c in all_contacts():
        if not c.get("phone") and not c.get("email") and full(c.get("firstName"), c.get("lastName")):
            groups[full(c.get("firstName"), c.get("lastName"))].append(c)
    groups = {n: cs for n, cs in groups.items() if len(cs) > 1}
    print(f"{len(groups)} name(s) with 2+ contacts that have no phone and no email.\n")
    rows = []
    for n, cs in sorted(groups.items()):
        pats = oryx.get(n, [])
        verdict = ("SAME PERSON (Oryx has 1 patient with this name): merge in GHL" if len(pats) == 1 else
                   f"Oryx has {len(pats)} patients with this name: check birth dates in Oryx" if pats else
                   "not in Oryx under this exact name: check")
        name = f"{cs[0].get('firstName', '')} {cs[0].get('lastName', '')}"
        print(f"{name}  ->  {verdict}")
        for c in sorted(cs, key=lambda c: str(c.get("dateAdded") or "")):
            r = call("GET", f"{g.base_url}/opportunities/search",
                     params={"location_id": config.GHL_LOCATION_ID, "contact_id": c["id"]})
            n_cards = len((r.json().get("opportunities") or []) if r is not None and r.status_code < 400 else [])
            link = (cm.get(c["id"]) or {}).get("pat_num", "")
            tags = ", ".join(c.get("tags") or [])
            print(f"    {c['id']}  created {str(c.get('dateAdded') or '')[:10]}  cards {n_cards}  "
                  f"Oryx link {link or '-'}  tags: {tags}")
            rows.append([name, verdict, c["id"], str(c.get("dateAdded") or "")[:10], n_cards, link, tags])
        print()
    path = f"/var/data/{CID}/same_name_report.csv"
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["name", "verdict", "contact id", "created", "cards", "Oryx link", "tags"])
        w.writerows(rows)
    print(f"Also saved to {path}. Nothing was changed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""READ-ONLY: every card GHL has for the contacts given, asked three ways, to see which cards a search misses.
Render Shell. Prints the contact's name (keep the output inside the team), card ids, pipeline, column, status, value.

    python tools/cards_check.py mississauga CONTACT_ID [CONTACT_ID ...]
"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))   # the program's files: one folder up from tools/
import os
import subprocess
import sys
import time

ARGS = [a for a in sys.argv[1:] if not a.startswith("-")]
CID = ARGS[0] if ARGS else ""
CONTACTS = ARGS[1:]

if os.environ.get("CARDSCHK_CHILD") != "1":
    if not (CID and CONTACTS):
        print(__doc__); sys.exit(1)
    sys.path.insert(0, os.getcwd())
    import launcher
    launcher.load_encrypted_store(os.environ)   # the keys kept in the encrypted store, as the server loads them
    ids = list(dict.fromkeys(launcher.clinic_ids(os.environ) + [CID]))
    env = launcher.child_environment(CID, ids, os.environ, 0, "/tmp/cardschk_data")
    env["CARDSCHK_CHILD"] = "1"
    env["PYTHONPATH"] = os.getcwd()
    sys.exit(subprocess.run([sys.executable, __file__] + sys.argv[1:], env=env).returncode)

import requests

import config
import envconfig
envconfig.apply()
from ghl_client import GHLClient

g = GHLClient()


def get(url, params):
    for attempt in range(5):
        try:
            r = requests.get(url, headers=g.headers, params=params, timeout=45)
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout):
            time.sleep(5); continue
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(8); continue
        return r
    return None


def main():
    print(f'Clinic "{CID}"   GHL location {config.GHL_LOCATION_ID}   READ-ONLY')
    stages = {}
    r = get(f"{g.base_url}/opportunities/pipelines", {"locationId": config.GHL_LOCATION_ID})
    for p in (r.json().get("pipelines") or []) if r is not None and r.status_code < 400 else []:
        for s in p.get("stages") or []:
            stages[s.get("id")] = f"{p.get('name')} / {s.get('name')}"
    for c in CONTACTS:
        r = get(f"{g.base_url}/contacts/{c}", {})
        contact = (r.json().get("contact") or {}) if r is not None and r.status_code < 400 else {}
        print(f"\nContact {c}: " + (f"{contact.get('firstName') or ''} {contact.get('lastName') or ''}".strip()
                                    if contact else "NOT FOUND in GHL"))
        for label, extra in (("search, no status", {}), ("search, status=all", {"status": "all"}),
                             ("search, status=abandoned", {"status": "abandoned"})):
            r = get(f"{g.base_url}/opportunities/search",
                    dict({"location_id": config.GHL_LOCATION_ID, "contact_id": c, "limit": 100}, **extra))
            if r is None or r.status_code >= 400:
                print(f"  {label}: HTTP {getattr(r, 'status_code', '?')} {getattr(r, 'text', '')[:150]}")
                continue
            ops = r.json().get("opportunities") or []
            print(f"  {label}: {len(ops)} card(s)")
            for o in ops:
                print(f"     {o.get('id')}  {o.get('status')}  {stages.get(o.get('pipelineStageId'), o.get('pipelineStageId'))}"
                      f"  value {o.get('monetaryValue') or 0}  contact {o.get('contactId') or (o.get('contact') or {}).get('id')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

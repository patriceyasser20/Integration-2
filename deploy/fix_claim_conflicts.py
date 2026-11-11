"""Undo the call leads the contacts import NAMED after the wrong patient. Render Shell.

    python fix_claim_conflicts.py mississauga                      DRY RUN: counts + ids
    python fix_claim_conflicts.py mississauga --apply --limit 1    fixes ONE, to check
    python fix_claim_conflicts.py mississauga --apply              fixes them all

What went wrong: a contact named only by its phone number ("(416) 576-4991") that the SYNC had already linked to a
patient (e.g. Mary De Almeida) was renamed by the import after ANOTHER patient who has the same phone (e.g. Maria
Mendes, family). For each such contact this script:
  * gives it back the name of the patient the sync linked it to (from the practice system), and
  * takes the other patient out of oryx_contacts_done.json, so the next run of import_oryx_contacts.py creates
    their OWN contact (without the shared phone, with the family tag and note).
Nothing is deleted. Only ids are printed, no names.
"""
import json
import os
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime, timedelta, timezone

CID = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else ""
APPLY = "--apply" in sys.argv
LIMIT = int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else 0

if os.environ.get("FIXCLAIM_CHILD") != "1":
    if not CID:
        print(__doc__); sys.exit(1)
    sys.path.insert(0, os.getcwd())
    import launcher
    ids = list(dict.fromkeys(launcher.clinic_ids(os.environ) + [CID]))
    env = launcher.child_environment(CID, ids, os.environ, 0, "/tmp/fixclaim_data")
    env["FIXCLAIM_CHILD"] = "1"
    env["PYTHONPATH"] = os.getcwd()
    sys.exit(subprocess.run([sys.executable, __file__] + sys.argv[1:], env=env).returncode)

import requests

import config
import envconfig
envconfig.apply()
import pms
from ghl_client import GHLClient

g = GHLClient()
DONE_FILE = f"/var/data/{CID}/oryx_contacts_done.json"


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


def main():
    print(f'Clinic "{CID}"   GHL location {config.GHL_LOCATION_ID}   ' + ("WRITING" if APPLY else "DRY RUN"))
    od = pms.make_client()
    od._refresh_directory(force=True)
    d = od._directory
    done = json.load(open(DONE_FILE))
    cm = json.load(open(f"/var/data/{CID}/contact_map.json"))
    since = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()[:19]

    todo, t = [], Counter()
    for pat, cid in list(done.items()):
        link = cm.get(cid)
        if not isinstance(link, dict) or link.get("pat_num") is None or str(link["pat_num"]) == str(pat):
            continue
        r = call("GET", f"{g.base_url}/contacts/{cid}")
        c = (r.json().get("contact") or {}) if r is not None and r.status_code < 400 else {}
        if not c:
            t["contact gone"] += 1; continue
        if str(c.get("dateAdded") or "")[:19] >= since:
            continue                       # created by the import (not a named call lead): dedupe handles those
        owner = d.get(str(link["pat_num"])) or {}
        if not (owner.get("FName") or owner.get("LName")):
            t["the linked patient isn't in the practice system any more: left, check by hand"] += 1; continue
        t["call lead named after the WRONG patient: name given back, other patient re-imported"] += 1
        todo.append((pat, cid, str(link["pat_num"]), owner.get("FName", ""), owner.get("LName", "")))
    for k, n in t.most_common():
        print(f"  {n:5}  {k}")
    for pat, cid, owner, *_ in todo[:20]:
        print(f"    contact {cid}: back to Oryx patient {owner}'s name; Oryx patient {pat} gets their own contact")
    if LIMIT:
        todo = todo[:LIMIT]
    if not APPLY:
        print(f"\nWould fix {len(todo)} contact(s). Nothing was changed. Add --apply to do it.")
        return 0
    ok = 0
    for pat, cid, owner, first, last in todo:
        r = call("PUT", f"{g.base_url}/contacts/{cid}", json={"firstName": first, "lastName": last})
        if r is not None and r.status_code < 400:
            ok += 1
            done.pop(pat, None)            # the next import run creates this patient's own contact
        else:
            print(f"  {cid}: not renamed ({getattr(r, 'status_code', '?')})")
    tmp = DONE_FILE + ".tmp"
    json.dump(done, open(tmp, "w"))
    os.replace(tmp, DONE_FILE)
    print(f"\nFixed {ok} contact(s). Next: python import_oryx_contacts.py {CID} --apply  (creates the other "
          f"patients' own contacts), then dedupe_import_contacts.py.")
    if LIMIT and ok:
        print(f"Open contact {todo[0][1]} in GHL: it has its linked patient's name again.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

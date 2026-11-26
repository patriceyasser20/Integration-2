"""READ-ONLY: contacts the SYNC made since a day (default 2026-11-10) that have a same-name twin made by the contacts
import ("oryx import") - duplicates like Prinson Dsouza's, made before the sync used the import's list. Render Shell.

    python tools/sync_dupes_since.py mississauga                       ids only
    python tools/sync_dupes_since.py mississauga --show                names too (keep the output inside the team)
    python tools/sync_dupes_since.py mississauga --since 2026-11-01

For each pair: the sync's contact (merge MASTER: the sync is linked to it and its card is there) and the import's
contact, the Oryx patient each one belongs to, their cards, phone / email. Verdict:
  SAME PATIENT      both belong to the same Oryx patient -> merge (Master = the sync's contact, take the import's
                    Patient Created date)
  TWO RECORDS       different Oryx patient numbers -> look in Oryx: the same person entered twice (merge) or two
                    people with one name (leave)
  CHECK             one of them isn't linked to an Oryx patient -> look by hand
Nothing is changed.
"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))   # the program's files: one folder up from tools/
import json
import os
import subprocess
import sys
import time
from collections import defaultdict

ARGS = [a for a in sys.argv[1:] if not a.startswith("-")]
CID = ARGS[0] if ARGS else ""
SHOW = "--show" in sys.argv
SINCE = sys.argv[sys.argv.index("--since") + 1] if "--since" in sys.argv else "2026-11-10"

if os.environ.get("SYNCDUPS_CHILD") != "1":
    if not CID:
        print(__doc__); sys.exit(1)
    sys.path.insert(0, os.getcwd())
    import launcher
    launcher.load_encrypted_store(os.environ)   # the keys kept in the encrypted store, as the server loads them
    ids = list(dict.fromkeys(launcher.clinic_ids(os.environ) + [CID]))
    env = launcher.child_environment(CID, ids, os.environ, 0, "/tmp/syncdups_data")
    env["SYNCDUPS_CHILD"] = "1"
    env["PYTHONPATH"] = os.getcwd()
    sys.exit(subprocess.run([sys.executable, __file__] + sys.argv[1:], env=env).returncode)

import requests

import config
import envconfig
envconfig.apply()
from ghl_client import GHLClient

g = GHLClient()
DATA = f"/var/data/{CID}"
SYNC_TAGS = {"oryx patient", "open dental patient", "sync existing patient", "sync new patient"}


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


def all_cards():
    out, seen, page, extra = defaultdict(list), set(), 1, {}
    while True:
        params = {"location_id": config.GHL_LOCATION_ID, "pipeline_id": config.GHL_PIPELINE_ID, "limit": 100,
                  "status": "all"}
        params.update(extra or {"page": page})
        r = call("GET", f"{g.base_url}/opportunities/search", params=params)
        if r is None or r.status_code >= 400:
            raise SystemExit(f"Couldn't read the cards (HTTP {getattr(r, 'status_code', '?')}). Stopped.")
        data = r.json()
        rows = [o for o in data.get("opportunities") or [] if o.get("id") not in seen]
        seen.update(o.get("id") for o in rows)
        for o in rows:
            out[o.get("contactId") or (o.get("contact") or {}).get("id")].append(o)
        if len(data.get("opportunities") or []) < 100 or not rows:
            return out
        meta = data.get("meta") or {}
        if meta.get("startAfterId"):
            extra = {"startAfter": meta.get("startAfter"), "startAfterId": meta["startAfterId"]}
        else:
            page += 1


def main():
    print(f'Clinic "{CID}"   GHL location {config.GHL_LOCATION_ID}   READ-ONLY   sync contacts made since {SINCE}')
    cm = json.load(open(f"{DATA}/contact_map.json"))
    try:
        done = json.load(open(f"{DATA}/oryx_contacts_done.json"))
    except (OSError, ValueError):
        done = {}
    import_pat = {cid: pat for pat, cid in done.items() if cid}
    print("Reading every contact and card ...")
    contacts = all_contacts()
    cards = all_cards()
    by_name = defaultdict(list)
    for c in contacts:
        nm = " ".join(f"{c.get('firstName') or ''} {c.get('lastName') or ''}".lower().split())
        if nm:
            by_name[nm].append(c)

    def tags(c):
        return {str(t).strip().lower() for t in c.get("tags") or []}

    rows = []
    for nm, cs in by_name.items():
        syncs = [c for c in cs if tags(c) & SYNC_TAGS and "oryx import" not in tags(c)
                 and str(c.get("dateAdded") or "")[:10] >= SINCE]
        imps = [c for c in cs if "oryx import" in tags(c)]
        for s in syncs:
            for i in imps:
                if i["id"] == s["id"]:
                    continue
                ps = str((cm.get(s["id"]) or {}).get("pat_num") or "")
                pi = str(import_pat.get(i["id"]) or (cm.get(i["id"]) or {}).get("pat_num") or "")
                verdict = ("SAME PATIENT: merge" if ps and ps == pi else
                           "TWO RECORDS: look in Oryx" if ps and pi else "CHECK by hand")
                rows.append((verdict, s, i, ps, pi))
    order = {"SAME PATIENT: merge": 0, "TWO RECORDS: look in Oryx": 1, "CHECK by hand": 2}
    rows.sort(key=lambda r: (order[r[0]], str(r[1].get("dateAdded") or "")))
    counts = defaultdict(int)
    for r in rows:
        counts[r[0]] += 1
    print(f"\n{len(rows)} pair(s): " + ", ".join(f"{n} {k}" for k, n in counts.items()))
    print("  sync's contact (MASTER)   made         Oryx    cards  ph/em   |  import's contact          Oryx    "
          "cards  ph/em" + ("   name" if SHOW else ""))
    last = None
    for verdict, s, i, ps, pi in rows:
        if verdict != last:
            print(f"\n  {verdict}")
            last = verdict

        def det(c):
            return ("P" if c.get("phone") else "-") + ("E" if c.get("email") else "-")
        name = f"   {s.get('firstName') or ''} {s.get('lastName') or ''}" if SHOW else ""
        print(f"  {s['id']:<24}  {str(s.get('dateAdded') or '')[:10]}  {ps or '-':<7} {len(cards.get(s['id'], [])):>5}  "
              f"{det(s):<6}  |  {i['id']:<24}  {pi or '-':<7} {len(cards.get(i['id'], [])):>5}  {det(i)}{name}")
    print("\nNothing was changed. Merge in GHL: Master = the sync's contact (left), keep its card, take the import's "
          "Patient Created date.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Find (and delete) the contacts import_oryx_contacts.py created for patients who ALREADY had a GHL contact that has
no phone and no email (so the import couldn't see it). Render Shell.

    python dedupe_import_contacts.py mississauga                      DRY RUN: counts + ids, nothing is changed
    python dedupe_import_contacts.py mississauga --apply --limit 1    deletes ONE duplicate, to check
    python dedupe_import_contacts.py mississauga --apply              deletes them all

A contact the import created is a DUPLICATE (and is deleted) when its patient is already linked by the sync to
another contact (contact_map.json). Only contacts the import CREATED are ever deleted (the ids in
oryx_contacts_done.json, created in the last 3 days), never the ones it only named (call leads), and never one that
has a card. The kept contact is the sync's. The deleted ones are removed from oryx_contacts_done.json.

It also LISTS (never deletes) older pairs with exactly the same full name where both have no phone and no email
(e.g. two contacts the sync made in October): those are for a person to check. Only ids are printed, no names.
"""
import json
import os
import subprocess
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

CID = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else ""
APPLY = "--apply" in sys.argv
LIMIT = int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else 0

if os.environ.get("DEDUPE_CHILD") != "1":
    if not CID:
        print(__doc__); sys.exit(1)
    sys.path.insert(0, os.getcwd())
    import launcher
    ids = list(dict.fromkeys(launcher.clinic_ids(os.environ) + [CID]))
    env = launcher.child_environment(CID, ids, os.environ, 0, "/tmp/dedupe_data")
    env["DEDUPE_CHILD"] = "1"
    env["PYTHONPATH"] = os.getcwd()
    sys.exit(subprocess.run([sys.executable, __file__] + sys.argv[1:], env=env).returncode)

import requests

import config
import envconfig
envconfig.apply()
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
        if len(out) % 4000 < 100:
            print(f"  ... {len(out)} GHL contacts read")
        if len(rows) < 100 or not rows[-1].get("searchAfter"):
            return out
        after = rows[-1]["searchAfter"]


def full(c):
    return " ".join(f"{c.get('firstName') or ''} {c.get('lastName') or ''}".lower().split())


def bare(c):
    return not str(c.get("phone") or "").strip() and not str(c.get("email") or "").strip()


def has_card(cid):
    r = call("GET", f"{g.base_url}/opportunities/search",
             params={"location_id": config.GHL_LOCATION_ID, "contact_id": cid})
    if r is None or r.status_code >= 400:
        return None
    return bool(r.json().get("opportunities"))


def main():
    print(f'Clinic "{CID}"   GHL location {config.GHL_LOCATION_ID}   ' + ("WRITING" if APPLY else "DRY RUN"))
    done = json.load(open(DONE_FILE))
    cm = json.load(open(f"/var/data/{CID}/contact_map.json"))
    linked = defaultdict(set)                               # Oryx patient -> contacts the sync linked
    for cid, v in cm.items():
        if isinstance(v, dict) and v.get("pat_num") is not None:
            linked[str(v["pat_num"])].add(cid)
    print("Reading every GHL contact ...")
    contacts = {c["id"]: c for c in all_contacts()}
    since = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()[:19]

    todo, t = [], Counter()
    for pat, cid in done.items():
        c = contacts.get(cid)
        if not c:
            t["created contact no longer in GHL"] += 1; continue
        if str(c.get("dateAdded") or c.get("createdAt") or "")[:19] < since:
            t["a call lead the import only NAMED (kept)"] += 1; continue
        others = linked.get(str(pat), set()) - {cid}
        keep_c = contacts.get(sorted(others)[0]) if others else None
        if others and keep_c and not g.same_person(keep_c, c.get("firstName", ""), c.get("lastName", "")):
            t["CONFLICT: the sync's contact carries another name now (run fix_claim_conflicts.py first): kept"] += 1
            continue
        if others:
            t["DUPLICATE: the patient already has the sync's contact -> delete the import's one"] += 1
            todo.append((pat, cid, sorted(others)[0]))
        else:
            t["created, the patient's only contact (kept)"] += 1
    for k, n in t.most_common():
        print(f"  {n:6}  {k}")

    # older same-name pairs with no details at all: listed for a person, never deleted
    by_name = defaultdict(list)
    for c in contacts.values():
        if bare(c) and full(c):
            by_name[full(c)].append(c["id"])
    pairs = [ids for ids in by_name.values() if len(ids) > 1]
    if pairs:
        print(f"\n{len(pairs)} name(s) with 2+ contacts that have NO phone and NO email (check by hand; first 20):")
        for ids in pairs[:20]:
            print("    " + "  ".join(ids))

    if todo:
        print("\nDuplicates (import's contact -> the sync's contact that stays), first 20:")
        for pat, cid, keep in todo[:20]:
            print(f"    {cid}  ->  {keep}   (Oryx patient {pat})")
    if LIMIT:
        todo = todo[:LIMIT]
    if not APPLY:
        print(f"\nWould delete {len(todo)} duplicate contact(s). Nothing was changed. Add --apply to do it.")
        return 0
    ok = skipped = 0
    for pat, cid, keep in todo:
        card = has_card(cid)
        if card is not False:
            skipped += 1
            print(f"  {cid}: has a card (or couldn't check): kept, check it by hand"); continue
        dup, kept = contacts.get(cid) or {}, contacts.get(keep) or {}
        r = call("DELETE", f"{g.base_url}/contacts/{cid}")
        if r is not None and r.status_code < 400:
            ok += 1
            done[pat] = keep                       # the patient's contact is the sync's
            # the duplicate held a phone / email the sync's contact lacks: it moves over (free now)
            give = {k: dup[k] for k in ("phone", "email") if dup.get(k) and not kept.get(k)}
            if give:
                r2 = call("PUT", f"{g.base_url}/contacts/{keep}", json=give)
                moved = r2 is not None and r2.status_code < 400
                print(f"  {keep}: got the duplicate's {' and '.join(give)}" + ("" if moved else " - FAILED, add by hand"))
        else:
            print(f"  {cid}: not deleted ({getattr(r, 'status_code', '?')})")
    tmp = DONE_FILE + ".tmp"
    json.dump(done, open(tmp, "w"))
    os.replace(tmp, DONE_FILE)
    print(f"\nDeleted {ok} duplicate contact(s), {skipped} kept (they have a card).")
    if LIMIT and ok:
        print(f"Search the patient in GHL: the duplicate {todo[0][1]} is gone, {todo[0][2]} stays.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
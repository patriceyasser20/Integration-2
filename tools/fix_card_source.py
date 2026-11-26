"""Put the PATIENT SOURCE on the cards this program already made, and on their contacts. Run on the Render Shell.

    python tools/fix_card_source.py mississauga                      DRY RUN, nothing is changed
    python tools/fix_card_source.py mississauga --apply --limit 1    writes ONE card, to check GHL accepts it
    python tools/fix_card_source.py mississauga --apply              writes them all

Every card we made says "Open Dental Sync" in GHL's Source -- even at an Oryx clinic, and even when the clinic
knows perfectly well that the patient came from Google or Instagram. This reads each card's patient in the
practice management system and writes their PATIENT SOURCE (what they answered to "how did you hear about us";
never a dentist's referral) instead, so GHL's own source reporting lines up with the Phone Call and Website Form
cards GHL makes itself. The card's contact gets it in its Source too, when that is empty or one of ours.

A card is only touched when BOTH are true:
  * its Source is still one of ours ("Open Dental Sync" / "Oryx Sync"), so real attribution GHL recorded on a
    lead's card is never overwritten,
  * the clinic has a patient source recorded for that patient.
A card whose patient was never asked keeps a plain label, corrected to the system it really came from.

Run the matching code first: without the new handlers.py the sync will keep writing "Open Dental Sync" onto
new cards, and this would have to be run again.
"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))   # the program's files: one folder up from tools/
import json
import os
import subprocess
import sys
import time
from collections import Counter

CID = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else ""
APPLY = "--apply" in sys.argv
RELABEL = "--no-relabel" not in sys.argv
LIMIT = int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else 0

if os.environ.get("SOURCE_CHILD") != "1":
    if not CID:
        print(__doc__); sys.exit(1)
    sys.path.insert(0, os.getcwd())
    import launcher
    launcher.load_encrypted_store(os.environ)   # the keys kept in the encrypted store, as the server loads them
    ids = list(dict.fromkeys(launcher.clinic_ids(os.environ) + [CID]))
    env = launcher.child_environment(CID, ids, os.environ, 0, "/tmp/source_data")
    env["SOURCE_CHILD"] = "1"
    env["PYTHONPATH"] = os.getcwd()
    sys.exit(subprocess.run([sys.executable, __file__] + sys.argv[1:], env=env).returncode)

import requests

import config
import envconfig
envconfig.apply()
import pms
from ghl_client import GHLClient

g = GHLClient()
LABEL = f"{pms.capabilities().label} Sync"
# Only these are ours to overwrite. Anything else on a card is real attribution GHL recorded.
OURS = {"open dental sync", "oryx sync", "", "(none)"}


def call(method, url, **kw):
    for attempt in range(6):
        r = requests.request(method, url, headers=g.headers, timeout=45, **kw)
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(8 * (attempt + 1)); continue
        time.sleep(0.12)
        return r
    return r


def main():
    print(f'Clinic "{CID}"   GHL location {config.GHL_LOCATION_ID}   {pms.capabilities().label}')
    path = f"/var/data/{CID}/apt_map.json"
    if not os.path.exists(path):
        print(f"{path} isn't there: this clinic has linked nothing."); return 1
    m = json.load(open(path))

    # One card can hold several appointments; they are all the same patient.
    cards = {}
    for e in m.values():
        if e.get("opp_id") and e.get("pat_num"):
            cards.setdefault(e["opp_id"], e["pat_num"])
    print(f"{len(m)} appointment(s) linked, on {len(cards)} card(s) with a patient recorded.")

    od = pms.make_client()
    if not callable(getattr(od, "patient_source_of", None)):
        print(f"{pms.capabilities().label} has no patient source in this build: nothing to read."); return 1

    todo, skip, found, contacts = [], Counter(), Counter(), {}
    for i, (oid, pat_num) in enumerate(cards.items(), 1):
        r = call("GET", f"{config.GHL_BASE_URL}/opportunities/{oid}")
        if r.status_code == 404:
            skip["card no longer in GHL"] += 1; continue
        if r.status_code >= 400:
            skip[f"GHL answered {r.status_code}"] += 1; continue
        o = r.json().get("opportunity", r.json())
        now = str(o.get("source") or "").strip()
        src_p = str(od.patient_source_of(pat_num) or "").strip()[:255]
        if src_p and o.get("contactId"):
            contacts[o["contactId"]] = src_p
        if now.lower() not in OURS:
            skip[f"left alone: real source ({now})"] += 1; continue
        want = src_p
        if not want:
            if RELABEL and now != LABEL:
                todo.append((oid, LABEL)); found[f"(no patient source) -> {LABEL}"] += 1
            else:
                skip["the clinic recorded no patient source"] += 1
            continue
        if want == now:
            skip["already right"] += 1; continue
        todo.append((oid, want))
        found[want] += 1
        if i % 100 == 0:
            print(f"  ... {i}/{len(cards)} checked")

    print(f"\n{len(todo)} card(s) to update; {len(contacts)} contact(s) whose Source gets the patient source "
          f"if it is empty or one of ours.")
    for what, n in found.most_common(20):
        print(f"  {n:>5}  -> {what}")
    for why, n in skip.most_common():
        print(f"  kept: {n} ({why})")
    if not APPLY:
        print("\nNothing was changed. Run again with --apply to write them.")
        return 0

    if LIMIT:
        todo = todo[:LIMIT]
        print(f"--limit {LIMIT}: only the first {len(todo)} will be written.")
    ok = bad = 0
    for i, (oid, src) in enumerate(todo, 1):
        try:
            g.update_opportunity(oid, source=src)
            ok += 1
        except Exception as e:
            bad += 1
            if bad <= 5:
                print(f"  card {oid}: not updated ({str(e)[:110]})")
        time.sleep(0.12)
        if i % 100 == 0:
            print(f"  ... {i}/{len(todo)} written")
    print(f"\nCards: {ok} updated, {bad} failed. Only the Source changed; nothing else on the cards was touched.")
    WORKFLOW_SOURCES = {"instagram dm", "facebook dm"}
    c_ok = c_kept = c_bad = 0
    for i, (cid, src) in enumerate(list(contacts.items())[:LIMIT or None], 1):
        if src.lower() in WORKFLOW_SOURCES:
            c_kept += 1; continue
        try:
            if g.set_contact_source(cid, src):
                c_ok += 1
            else:
                c_kept += 1
        except Exception as e:
            c_bad += 1
            if c_bad <= 5:
                print(f"  contact {cid}: not updated ({str(e)[:110]})")
        time.sleep(0.12)
    print(f"Contacts: {c_ok} Source set, {c_kept} kept (already had a real source of their own), {c_bad} failed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

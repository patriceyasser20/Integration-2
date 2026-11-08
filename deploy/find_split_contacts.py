"""Find, and with --apply merge, patients the sync split into TWO GHL contacts. Run on the Render Shell.

    python find_split_contacts.py mississauga                      DRY RUN: lists them, nothing is changed
    python find_split_contacts.py mississauga --apply --limit 1     merges ONE pair, to check it in GHL
    python find_split_contacts.py mississauga --apply              merges every SAME PERSON pair

How it happened: a lead came in as "asmisharma710" (their email name). When they became a patient as "Asmi Sharma"
the names didn't match, so the sync took the lead for a family member sharing the phone/email and made the patient
a second contact WITHOUT phone and email (GHL allows each only once), with a second card.

For every contact the sync linked (contact_map.json) that has no phone and no email in GHL while the practice
system has them, the contact holding them is looked up and the pair sorted with the same rule ghl_client.py now uses:
  SAME PERSON   the other contact has the same name, or a placeholder name holding theirs ("asmisharma710")
  FAMILY        it shares the email and/or phone under another name: left alone
Merging a SAME PERSON pair (--apply):
  1. the duplicate's cards are DELETED (the original card, with the lead's source and value, stays),
  2. the sync's notes (contact_map.json, apt_map.json) point at the original contact from then on,
  3. the original contact gets the duplicate's sync status tag, and the duplicate contact is DELETED.
Deleting can't be undone: check one pair with --limit 1 first. Run it when the clinic is closed (the sync writes
the same notes). Only contact and card ids are printed, no names.
"""
import json
import os
import subprocess
import sys
import time
from collections import Counter

CID = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else ""
APPLY = "--apply" in sys.argv
LIMIT = int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else 0
STATUS_TAGS = ("sync lead", "sync new patient", "sync existing patient")

if os.environ.get("SPLIT_CHILD") != "1":
    if not CID:
        print(__doc__); sys.exit(1)
    sys.path.insert(0, os.getcwd())
    import launcher
    ids = list(dict.fromkeys(launcher.clinic_ids(os.environ) + [CID]))
    env = launcher.child_environment(CID, ids, os.environ, 0, "/tmp/split_data")
    env["SPLIT_CHILD"] = "1"
    env["PYTHONPATH"] = os.getcwd()
    sys.exit(subprocess.run([sys.executable, __file__] + sys.argv[1:], env=env).returncode)

import requests

import config
import envconfig
envconfig.apply()
config.ORYX_PIPELINE = True
import pms
from ghl_client import GHLClient

g = GHLClient()
DATA = f"/var/data/{CID}"


def call(fn, *a, **kw):
    for attempt in range(6):
        try:
            out = fn(*a, **kw)
            time.sleep(0.12)
            return out
        except requests.HTTPError as e:
            code = e.response.status_code if e.response is not None else 0
            if code == 429 or code >= 500:
                time.sleep(8 * (attempt + 1)); continue
            if code == 404:
                return None
            raise
    return None


def same_person(holder, first, last, phone, email):
    """Same name, or a placeholder name holding theirs ("asmisharma710"). Sharing the email and the phone under
    another name is a FAMILY (a parent's details on a child's file): never merged."""
    return g._names_match(holder, first, last) or g._placeholder_match(holder, first, last)


def merge(dup, keep, cm, am):
    """Point everything at `keep`, then delete `dup`'s cards and `dup`."""
    keep_cards = [o for o in (call(g.search_opportunities_by_contact, keep, config.GHL_PIPELINE_ID) or [])]
    keep_card = keep_cards[0]["id"] if keep_cards else None
    dup_cards = call(g.search_opportunities_by_contact, dup) or []
    # 1. the sync's notes
    entry = cm.pop(dup, None)
    if entry:
        have = cm.get(keep) or {}
        merged = dict(entry, **{k: v for k, v in have.items() if v not in (None, "", [], {})})
        if "new" in (entry.get("status"), have.get("status")):
            merged["status"] = "new"
        cm[keep] = merged
    for e in am.values():
        if isinstance(e, dict) and e.get("contact_id") == dup:
            e["contact_id"] = keep
            if keep_card and e.get("opp_id") in {o.get("id") for o in dup_cards}:
                e["opp_id"] = keep_card
    # 2. status tag
    try:
        d = call(g.get_contact, dup) or {}
        tags = [t for t in (d.get("tags") or []) if str(t).strip().lower() in STATUS_TAGS]
        if tags:
            g.add_contact_tags(keep, tags)
    except Exception as e:
        print(f"    note: couldn't copy the status tag ({str(e)[:100]})")
    # 3. the duplicate's cards, then the duplicate
    for o in dup_cards:
        call(g.delete_opportunity, o["id"])
    r = requests.delete(f"{g.base_url}/contacts/{dup}", headers=g.headers, timeout=30)
    return len(dup_cards), r.status_code


def main():
    print(f'Clinic "{CID}"   GHL location {config.GHL_LOCATION_ID}   {pms.capabilities().label}   '
          + ("MERGING" if APPLY else "DRY RUN"))
    od = pms.make_client()
    cm = json.load(open(f"{DATA}/contact_map.json"))
    linked = [(cid, v) for cid, v in cm.items() if isinstance(v, dict) and v.get("pat_num")]
    print(f"{len(linked)} contact(s) linked to a patient. Checking them (a few minutes)...\n")

    tally, pairs = Counter(), []
    for i, (cid, v) in enumerate(linked, 1):
        if i % 100 == 0:
            print(f"  ... {i}/{len(linked)}")
        c = call(g.get_contact, cid)
        if not c:
            tally["contact no longer in GHL"] += 1; continue
        if c.get("phone") or c.get("email"):
            tally["has phone or email (fine)"] += 1; continue
        p = od.get_patient(v["pat_num"]) or {}
        p = p[0] if isinstance(p, list) and p else p
        phone = p.get("WirelessPhone") or p.get("HmPhone") or ""
        email = p.get("Email") or ""
        if not phone and not email:
            tally["no phone/email in the practice system either (fine)"] += 1; continue
        holder = None
        for kw in ({"email": email} if email else None, {"phone": phone} if phone else None):
            if kw:
                h = (call(g.find_contact_by_phone_or_email, **kw) or {}).get("contact")
                if h and h.get("id") and h["id"] != cid:
                    holder = h; break
        if not holder:
            tally["nobody else holds them (sync just lacked them)"] += 1; continue
        if same_person(holder, p.get("FName", ""), p.get("LName", ""), phone, email):
            tally["SAME PERSON: to merge"] += 1
            pairs.append((cid, holder["id"]))
        else:
            tally["FAMILY (shares email/phone, other name): left alone"] += 1

    for k, n in tally.most_common():
        print(f"  {n:5}  {k}")
    if pairs:
        print("\nSAME PERSON pairs (duplicate made by the sync -> original contact), first 30:")
        for a, b in pairs[:30]:
            print(f"    {a}  ->  {b}")
    if LIMIT:
        pairs = pairs[:LIMIT]
    if not APPLY:
        print(f"\nWould merge {len(pairs)} pair(s). Nothing was changed. Add --apply to merge.")
        return 0

    am_path = f"{DATA}/apt_map.json"
    am = json.load(open(am_path)) if os.path.exists(am_path) else {}
    done = 0
    for dup, keep in pairs:
        try:
            n, code = merge(dup, keep, cm, am)
            print(f"  merged {dup} -> {keep}: {n} duplicate card(s) deleted, duplicate contact HTTP {code}")
            done += 1
        except Exception as e:
            print(f"  FAILED {dup} -> {keep}: {str(e)[:200]}")
    for path, data in ((f"{DATA}/contact_map.json", cm), (am_path, am)):
        tmp = path + ".tmp"
        json.dump(data, open(tmp, "w"), indent=2)
        os.replace(tmp, path)
    print(f"\nMerged {done} pair(s). The sync's notes were updated.")
    if LIMIT and done:
        print(f"Search the patient in GHL: ONE contact ({pairs[0][1]}) with phone and email, ONE card. "
              f"Then run again without --limit.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
"""Patients the sync split into TWO GHL contacts: find them, and with --apply merge or tag them. Render Shell.

    python tools/find_split_contacts.py mississauga                      DRY RUN: lists them, nothing is changed
    python tools/find_split_contacts.py mississauga --apply --limit 1     handles ONE of each kind, to check it in GHL
    python tools/find_split_contacts.py mississauga --apply              handles them all
    add --merge-only to merge the SAME PERSON pairs and leave the FAMILY pairs untagged (for now)

How it happened: a lead filled the website form as "Patrice" (or "asmisharma710"). When they became a patient as
"Patrice Yasser", the names didn't match, so the sync made the patient a second contact, without the phone / email
the first one already had (GHL allows each only once), often with a second card.

The PHONE is the identifier, then the email: for every contact the sync linked (contact_map.json), the contact
holding the patient's phone (else email) is looked up, and the pair sorted with the rule ghl_client.same_person uses:
  SAME PERSON   the names fit ("Patrice" / "Patrice Yasser", "asmisharma710" / "Asmi Sharma", same first name)
                -> MERGED onto the website contact (below)
  FAMILY        clearly different first names ("John Lee" / "Mary Lee"): they stay separate; the clinic's contact
                gets the tag "phone number or email belongs to another contact" and a note naming the first contact
Merging a SAME PERSON pair (--apply):
  1. the clinic's duplicate contact's cards are DELETED (the website card, with the lead's source, stays; the
     2026 import then moves it to Treatment Started with its value),
  2. the sync's notes (contact_map.json, apt_map.json) point at the website contact from then on,
  3. the website contact gets the patient's full name from the clinic, the phone / email it lacked, and the
     duplicate's sync status tag; the duplicate contact is DELETED.
Deleting can't be undone: check with --limit 1 first. Run it when the clinic is closed (the sync writes the same
notes). Only contact and card ids are printed, no names.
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
LIMIT = int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else 0
MERGE_ONLY = "--merge-only" in sys.argv
TAG_ONLY = "--tag-only" in sys.argv        # tag the family contacts, merge nothing (merges wait for a check)
SHOW = "--show" in sys.argv                # print the names of the SAME PERSON pairs (keep it inside the team)
STATUS_TAGS = ("sync lead", "sync new patient", "sync existing patient")

if os.environ.get("SPLIT_CHILD") != "1":
    if not CID:
        print(__doc__); sys.exit(1)
    sys.path.insert(0, os.getcwd())
    import launcher
    launcher.load_encrypted_store(os.environ)   # the keys kept in the encrypted store, as the server loads them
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
            if code == 404 or (code == 400 and "not found" in (getattr(e.response, "text", "") or "").lower()):
                return None          # GHL answers 400 "Contact not found" for a deleted contact
            raise
    return None


def same_person(holder, first, last, phone, email):
    """The rule the sync itself uses (ghl_client.same_person): names that fit = the same person."""
    return g.same_person(holder, first, last)


def flag(dup, holder, field):
    """Tag the second contact and leave a note naming the first one (as new contacts get it, see ghl_client)."""
    tag = g._family_tag()
    if not tag:
        return "off"
    d = call(g.get_contact, dup) or {}
    if tag.lower() in [str(t).strip().lower() for t in (d.get("tags") or [])]:
        return "already tagged"
    other = f"{holder.get('firstName') or ''} {holder.get('lastName') or ''}".strip() or holder.get("contactName") or "?"
    g.add_contact_note(dup, "Phone number or email belongs to another contact.\n"
                            f"First contact: {other} (contact {holder.get('id')}) already has this {field}.")
    g.add_contact_tags(dup, [tag])
    return "tagged"


def merge(dup, keep, cm, am, p):
    """Point everything at `keep` (the website contact), then delete `dup`'s cards and `dup`. When the website contact
    has NO card in the pipeline, the clinic's card is copied onto it first (column, value, name, source, fields),
    so the patient never loses their card."""
    keep_cards = [o for o in (call(g.search_opportunities_by_contact, keep, config.GHL_PIPELINE_ID) or [])]
    keep_card = keep_cards[0]["id"] if keep_cards else None
    dup_cards = call(g.search_opportunities_by_contact, dup) or []
    if not keep_card:
        src = next((o for o in dup_cards if o.get("pipelineId") == config.GHL_PIPELINE_ID), None)
        if src:
            full = call(g.get_opportunity, src["id"]) or src
            fields = [{"id": x["id"], "field_value": x.get("fieldValueArray") or x.get("fieldValueString")
                       or x.get("fieldValueDate") or x.get("fieldValue") or x.get("value")}
                      for x in (full.get("customFields") or []) if x.get("id")]
            fields = [x for x in fields if x["field_value"] not in (None, "", [])]
            res = g.create_opportunity(contact_id=keep, name=full.get("name") or "Patient",
                                       monetary_value=full.get("monetaryValue") or 0, source=full.get("source"),
                                       custom_fields=fields or None, stage_id=full.get("pipelineStageId"))
            keep_card = (res.get("opportunity") or {}).get("id") or res.get("id")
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
    # 4. the website contact gets the clinic's full name and the phone / email it lacked (free now)
    try:
        if p.get("FName") or p.get("LName"):
            g.update_contact_name(keep, p.get("FName", ""), p.get("LName", ""))
        g.fill_contact_details(keep, p.get("WirelessPhone") or p.get("HmPhone") or "", p.get("Email") or "",
                               p.get("FName", ""), p.get("LName", ""))
    except Exception as e:
        print(f"    note: couldn't update the name / details of {keep} ({str(e)[:100]})")
    return len(dup_cards), r.status_code


def main():
    print(f'Clinic "{CID}"   GHL location {config.GHL_LOCATION_ID}   {pms.capabilities().label}   '
          + ("MERGING" if APPLY else "DRY RUN"))
    od = pms.make_client()
    cm = json.load(open(f"{DATA}/contact_map.json"))
    linked = [(cid, v) for cid, v in cm.items() if isinstance(v, dict) and v.get("pat_num")]
    print(f"{len(linked)} contact(s) linked to a patient. Checking them (a few minutes)...\n")

    tally, pairs, others, review = Counter(), [], [], []
    for i, (cid, v) in enumerate(linked, 1):
        if i % 100 == 0:
            print(f"  ... {i}/{len(linked)}")
        c = call(g.get_contact, cid)
        if not c:
            tally["contact no longer in GHL"] += 1; continue
        p = od.get_patient(v["pat_num"]) or {}
        p = p[0] if isinstance(p, list) and p else p
        phone = p.get("WirelessPhone") or p.get("HmPhone") or ""
        email = str(p.get("Email") or "").strip().lower()
        holder, via = None, None
        # PHONE first (the identifier), then the email: only a detail this contact lacks can be on another contact
        if g._digits(phone) and g._digits(c.get("phone")) != g._digits(phone):
            h = (call(g.find_contact_by_phone_or_email, phone=phone) or {}).get("contact")
            if h and h.get("id") and h["id"] != cid:
                holder, via = h, "phone"
        if not holder and email and str(c.get("email") or "").strip().lower() != email:
            h = (call(g.find_contact_by_phone_or_email, email=email) or {}).get("contact")
            if h and h.get("id") and h["id"] != cid:
                holder, via = h, "email"
        if not holder:
            tally["one contact (fine)"] += 1; continue
        if same_person(holder, p.get("FName", ""), p.get("LName", ""), phone, email) and \
                "oryx import" in {str(t).strip().lower() for t in (holder.get("tags") or [])}:
            # the other contact was made by the contacts import for ANOTHER Oryx record of the same person (the
            # patient is in Oryx twice): never merged this way round - the sync's contact has the card and history
            tally["SAME PERSON, but the other contact is the import's (patient twice in Oryx): check by hand"] += 1
            review.append((cid, holder["id"]))
            continue
        if same_person(holder, p.get("FName", ""), p.get("LName", ""), phone, email):
            tally[f"SAME PERSON: to merge (matched by {via})"] += 1
            pairs.append((cid, holder["id"], dict(p, _pat=str(v["pat_num"]))))
        else:
            tally[f"FAMILY: stays separate, to tag (matched by {via})"] += 1
            others.append((cid, holder, via))

    # Two DIFFERENT patients of the clinic pointing at ONE website contact can't both be that person (a parent and a
    # child): none of them is merged automatically; they are listed to check by hand. The SAME patient linked to two
    # GHL contacts (entered twice) is fine: both duplicates are merged onto the website contact.
    pats_of = {}
    for a, b, p in pairs:
        pats_of.setdefault(b, set()).add(p.get("_pat"))
    shared = [(a, b, p) for a, b, p in pairs if len(pats_of[b]) > 1]
    if shared:
        pairs = [(a, b, p) for a, b, p in pairs if len(pats_of[b]) == 1]
        tally = Counter({k: v for k, v in tally.items() if not k.startswith("SAME PERSON: to merge")})
        tally["SAME PERSON: to merge"] = len(pairs)
        tally["SAME PERSON?: two different patients point at one website contact -> NOT merged, check by hand"] = len(shared)
        tally = Counter({k: v for k, v in tally.items() if v})

    for k, n in tally.most_common():
        print(f"  {n:5}  {k}")
    if shared:
        print("  checked by hand (clinic's contact -> shared website contact): "
              + ", ".join(f"{a}->{b}" for a, b, _ in shared))
    if pairs:
        print("\nSAME PERSON pairs (clinic's duplicate -> website contact that stays), first 30:")
        for a, b, _p in pairs[:30]:
            names = ""
            if SHOW:
                ca, cb = call(g.get_contact, a) or {}, call(g.get_contact, b) or {}
                names = (f"   {ca.get('firstName', '')} {ca.get('lastName', '')} ({ca.get('dateAdded', '')[:10]})  ->  "
                         f"{cb.get('firstName', '')} {cb.get('lastName', '')} ({cb.get('dateAdded', '')[:10]})")
            print(f"    {a}  ->  {b}{names}")
    if others:
        print("\nFAMILY pairs (contact to tag -> contact that has the phone/email), first 30:")
        for a, h, via in others[:30]:
            print(f"    {a}  ->  {h['id']}   ({via})")
    if review:
        print("\nCHECK BY HAND (the sync's contact -> the import's contact for a second Oryx record), first 30:")
        for a, b in review[:30]:
            names = ""
            if SHOW:
                ca = call(g.get_contact, a) or {}
                names = f"   {ca.get('firstName', '')} {ca.get('lastName', '')}"
            print(f"    {a}  ->  {b}{names}")
    if TAG_ONLY:
        print(f"\n--tag-only: the {len(pairs)} SAME PERSON pair(s) are NOT merged this time.")
        pairs = []
    if MERGE_ONLY:
        print(f"\n--merge-only: the {len(others)} FAMILY contact(s) are NOT tagged this time.")
        others = []
    if LIMIT:
        pairs, others = pairs[:LIMIT], others[:LIMIT]
    if not APPLY:
        print(f"\nWould merge {len(pairs)} pair(s) and tag {len(others)} contact(s). Nothing was changed. "
              f"Add --apply to do it.")
        return 0
    t = Counter()
    for dup, holder, via in others:
        try:
            t[flag(dup, holder, via)] += 1
        except Exception as e:
            t["failed"] += 1
            print(f"  FAILED tagging {dup}: {str(e)[:150]}")
    if others:
        print("Tagged: " + ", ".join(f"{k} {n}" for k, n in t.items()))

    am_path = f"{DATA}/apt_map.json"
    am = json.load(open(am_path)) if os.path.exists(am_path) else {}
    done = 0
    for dup, keep, p in pairs:
        try:
            n, code = merge(dup, keep, cm, am, p)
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
    if LIMIT and others:
        print(f"Open contact {others[0][0]} in GHL: it should have the tag and a note naming the first contact.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
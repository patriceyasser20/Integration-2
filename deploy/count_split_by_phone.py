"""READ-ONLY: how many patients got a SECOND GHL contact because the name in the clinic didn't match the name they
gave on the website, although their PHONE (or email) was already on a GHL contact. Run on the Render Shell.

    python count_split_by_phone.py mississauga

For every contact the sync linked to a patient (contact_map.json), the patient's phone and email in the practice
system are looked up in GHL. When another contact already holds the patient's PHONE (or, without a phone match,
the EMAIL), the patient was split into two contacts. Each pair is sorted by how the two names compare, which shows
how many are the same person (the website name was short or different) and how many look like family:

  first name only    the website contact has just a first name that matches ("Patrice" vs "Patrice Yasser")
  email-style name   the website contact's name is their email / user name ("asmisharma710")
  same last name     a different first name with the same last name (often a family member)
  other name         nothing in common

It also counts how many pairs have a CARD on both contacts (two cards for one person). Nothing is changed; only
counts and contact ids are printed, no names.
"""
import json
import os
import re
import subprocess
import sys
import time
from collections import Counter

CID = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else ""

if os.environ.get("CSPLIT_CHILD") != "1":
    if not CID:
        print(__doc__); sys.exit(1)
    sys.path.insert(0, os.getcwd())
    import launcher
    ids = list(dict.fromkeys(launcher.clinic_ids(os.environ) + [CID]))
    env = launcher.child_environment(CID, ids, os.environ, 0, "/tmp/csplit_data")
    env["CSPLIT_CHILD"] = "1"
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
            if code in (400, 404):
                return None
            raise
        except requests.RequestException:
            time.sleep(5 * (attempt + 1))
    return None


def digits(v):
    return "".join(ch for ch in str(v or "") if ch.isdigit())[-10:]


def low(v):
    return re.sub(r"[^a-z]", "", str(v or "").lower())


def kind(holder, first, last):
    hf, hl = low(holder.get("firstName")), low(holder.get("lastName"))
    if not hf and not hl:
        hf = low(holder.get("contactName") or holder.get("name"))
    pf, pl = low(first), low(last)
    if (hf, hl) == (pf, pl):
        return "same name"
    if not hl and hf and (hf == pf or hf == pf + pl):
        return "first name only"
    local = low(str(holder.get("email") or "").split("@")[0])
    if not hl and (hf == local or any(ch.isdigit() for ch in str(holder.get("firstName") or ""))) and pf + pl in hf + local:
        return "email-style name"
    if hl and hl == pl:
        return "same last name"
    if hf and hf == pf:
        return "same first name, other last name"
    return "other name"


def main():
    print(f'Clinic "{CID}"   GHL location {config.GHL_LOCATION_ID}   {pms.capabilities().label}   READ-ONLY')
    od = pms.make_client()
    cm = json.load(open(f"/var/data/{CID}/contact_map.json"))
    linked = [(cid, v) for cid, v in cm.items() if isinstance(v, dict) and v.get("pat_num")]
    print(f"{len(linked)} contact(s) linked to a patient. Checking them (a few minutes)...\n")

    tally, kinds, cards, by = Counter(), Counter(), Counter(), Counter()
    samples = {}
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
        if digits(phone) and digits(c.get("phone")) != digits(phone):
            h = (call(g.find_contact_by_phone_or_email, phone=phone) or {}).get("contact")
            if h and h.get("id") and h["id"] != cid:
                holder, via = h, "phone"
        if not holder and email and str(c.get("email") or "").strip().lower() != email:
            h = (call(g.find_contact_by_phone_or_email, email=email) or {}).get("contact")
            if h and h.get("id") and h["id"] != cid:
                holder, via = h, "email"
        if not holder:
            tally["one contact (fine)"] += 1; continue
        tally["SPLIT: another contact holds their " + via] += 1
        by[via] += 1
        k = kind(holder, p.get("FName", ""), p.get("LName", ""))
        kinds[k] += 1
        samples.setdefault(k, []).append((cid, holder["id"], via))
        mine = call(g.search_opportunities_by_contact, cid, config.GHL_PIPELINE_ID) or []
        theirs = call(g.search_opportunities_by_contact, holder["id"], config.GHL_PIPELINE_ID) or []
        cards["card on BOTH contacts (two cards, one person if same)" if mine and theirs else
              "card only on the website contact" if theirs else
              "card only on the clinic's contact" if mine else "no card on either"] += 1

    for k, n in tally.most_common():
        print(f"  {n:5}  {k}")
    split = sum(by.values())
    if split:
        print(f"\n{split} patient(s) split into two contacts. How the website contact's name compares:")
        for k, n in kinds.most_common():
            print(f"    {n:5}  {k}")
        print("  Cards:")
        for k, n in cards.most_common():
            print(f"    {n:5}  {k}")
        print("\n  A few pairs per kind (clinic's contact -> website contact, matched by):")
        for k, rows in samples.items():
            for a, b, via in rows[:3]:
                print(f"    {k:32} {a} -> {b}  ({via})")
    print("\nNothing was changed.")


if __name__ == "__main__":
    main()

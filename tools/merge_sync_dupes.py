"""Merge the duplicate contacts the SYNC made for one patient (same name, no phone, no email, e.g. "Olivia Simeon" x3
made within minutes on Nov 3). Render Shell, when the clinic is closed.

    python tools/merge_sync_dupes.py mississauga                      DRY RUN: counts + ids (add --show for the names)
    python tools/merge_sync_dupes.py mississauga --apply --limit 1    merges ONE patient, to check
    python tools/merge_sync_dupes.py mississauga --apply              merges them all

Only contacts the sync LINKED TO THE SAME ORYX PATIENT (contact_map.json) are merged - that is proof they are one
person (two people with the same name are two patients in Oryx). For each patient:
  * the contact that STAYS: the one with the card (or, if none has a card, the oldest),
  * the others (no card) are deleted; their tags, phone / email (if any) go to the one that stays,
  * the sync's notes (contact_map.json, apt_map.json) point at the one that stays.
When 2+ of them have a card it is listed to check by hand, nothing is changed. Only ids are printed (names with --show).
"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))   # the program's files: one folder up from tools/
import json
import os
import subprocess
import sys
import time
from collections import Counter, defaultdict

CID = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else ""
APPLY = "--apply" in sys.argv
LIMIT = int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else 0
SHOW = "--show" in sys.argv

if os.environ.get("SYNCDUP_CHILD") != "1":
    if not CID:
        print(__doc__); sys.exit(1)
    sys.path.insert(0, os.getcwd())
    import launcher
    try:
        # keys copied into the encrypted store (and removed from the Secret File) are only in the SERVER's settings:
        # a script run in the Shell reads them from the store itself, as the server does at start
        import clinic_registry
        clinic_registry.merge_into(os.environ)
    except Exception as e:
        print(f"Note: the encrypted store couldn't be read ({str(e)[:120]}); using Render's settings only.")
    ids = list(dict.fromkeys(launcher.clinic_ids(os.environ) + [CID]))
    env = launcher.child_environment(CID, ids, os.environ, 0, "/tmp/syncdup_data")
    env["SYNCDUP_CHILD"] = "1"
    env["PYTHONPATH"] = os.getcwd()
    sys.exit(subprocess.run([sys.executable, __file__] + sys.argv[1:], env=env).returncode)

import requests

import config
import envconfig
envconfig.apply()
import pms
from ghl_client import GHLClient

g = GHLClient()
DATA = f"/var/data/{CID}"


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


def cards_of(cid):
    r = call("GET", f"{g.base_url}/opportunities/search",
             params={"location_id": config.GHL_LOCATION_ID, "contact_id": cid})
    return None if r is None or r.status_code >= 400 else (r.json().get("opportunities") or [])


def save(path, data):
    tmp = path + ".tmp"
    json.dump(data, open(tmp, "w"), indent=2)
    os.replace(tmp, path)


def main():
    print(f'Clinic "{CID}"   GHL location {config.GHL_LOCATION_ID}   ' + ("WRITING" if APPLY else "DRY RUN"))
    cm = json.load(open(f"{DATA}/contact_map.json"))
    try:
        am = json.load(open(f"{DATA}/apt_map.json"))
    except (OSError, ValueError):
        am = {}
    print("Reading every GHL contact ...")
    contacts = {c["id"]: c for c in all_contacts()}
    per_pat = defaultdict(list)
    for cid, v in cm.items():
        if isinstance(v, dict) and v.get("pat_num") is not None and cid in contacts:
            per_pat[str(v["pat_num"])].append(contacts[cid])
    groups = {p: cs for p, cs in per_pat.items() if len(cs) > 1}
    print(f"{len(groups)} patient(s) linked to 2+ contacts.")

    # 2. same name, no phone / email, made by the sync ("oryx patient"), but only one (or none) still linked: they
    # belong together when Oryx has exactly ONE patient with that name (then it can only be that patient)
    od = pms.make_client()
    od._refresh_directory(force=True)
    oryx_by_name = defaultdict(list)
    for pid, r in od._directory.items():
        nm = " ".join(f"{r.get('FName') or ''} {r.get('LName') or ''}".lower().split())
        if nm:
            oryx_by_name[nm].append(str(pid))
    owner = {cid: str(v["pat_num"]) for cid, v in cm.items() if isinstance(v, dict) and v.get("pat_num") is not None}
    by_name = defaultdict(list)
    for c in contacts.values():
        nm = " ".join(f"{c.get('firstName') or ''} {c.get('lastName') or ''}".lower().split())
        tags = {str(x).lower() for x in c.get("tags") or []}
        if nm and not c.get("phone") and not c.get("email"):
            by_name[nm].append(c)
    extra = 0
    for nm, cs in by_name.items():
        pats = oryx_by_name.get(nm, [])
        if len(cs) < 2 or len(pats) != 1:
            continue
        tagsets = [{str(x).lower() for x in c.get("tags") or []} for c in cs]
        if not any(("oryx patient" in ts) or ("oryx import" in ts) for ts in tagsets):
            continue                   # none made by the sync or the import: not ours to merge
        pat = pats[0]
        if any(owner.get(c["id"], pat) != pat for c in cs) or pat in groups:
            continue                   # one is another patient's: not merged
        groups[pat] = cs
        extra += 1
    print(f"{extra} more: same name, no phone/email, made by the sync / the import, and Oryx has only ONE patient "
          f"with that name.")

    todo, review, t = [], [], Counter()
    for pat, cs in groups.items():
        with_card = []
        for c in cs:
            cards = cards_of(c["id"])
            if cards is None:
                with_card = None; break
            if cards:
                with_card.append(c)
        if with_card is None:
            t["couldn't read the cards: left"] += 1; continue
        if len(with_card) > 1:
            t["2+ of them have a card: check by hand"] += 1; review.append((pat, cs)); continue
        linked = [c for c in cs if c["id"] in cm]
        keep = with_card[0] if with_card else (min(linked, key=lambda c: str(c.get("dateAdded") or "")) if linked
                                               else min(cs, key=lambda c: str(c.get("dateAdded") or "")))
        drop = [c for c in cs if c["id"] != keep["id"]]
        t[f"merge: keep 1, delete {len(drop)}"] += 1
        todo.append((pat, keep, drop))
    for k, n in t.most_common():
        print(f"  {n:5}  {k}")
    for pat, keep, drop in todo[:30]:
        name = f"   {keep.get('firstName', '')} {keep.get('lastName', '')}" if SHOW else ""
        print(f"    Oryx {pat}: keep {keep['id']}, delete {', '.join(c['id'] for c in drop)}{name}")
    for pat, cs in review[:20]:
        name = f"   {cs[0].get('firstName', '')} {cs[0].get('lastName', '')}" if SHOW else ""
        print(f"    CHECK Oryx {pat}: {', '.join(c['id'] for c in cs)}{name}")
    if LIMIT:
        todo = todo[:LIMIT]
    if not APPLY:
        print(f"\nWould merge {len(todo)} patient(s). Nothing was changed. Add --apply to do it.")
        return 0

    ok = 0
    for pat, keep, drop in todo:
        tags = set(keep.get("tags") or [])
        give = {}
        for c in drop:
            if cards_of(c["id"]):
                print(f"  {c['id']}: has a card now: kept"); continue
            r = call("DELETE", f"{g.base_url}/contacts/{c['id']}")
            if r is None or r.status_code >= 400:
                print(f"  {c['id']}: not deleted ({getattr(r, 'status_code', '?')})"); continue
            ok += 1
            tags |= set(c.get("tags") or [])
            for k in ("phone", "email"):
                if c.get(k) and not keep.get(k) and k not in give:
                    give[k] = c[k]
            entry = cm.pop(c["id"], None) or {"pat_num": pat}
            have = cm.get(keep["id"]) or {}
            merged = dict(entry, **{k: v for k, v in have.items() if v not in (None, "", [], {})})
            if "new" in (entry.get("status"), have.get("status")):
                merged["status"] = "new"
            cm[keep["id"]] = merged
            for e in am.values():
                if isinstance(e, dict) and e.get("contact_id") == c["id"]:
                    e["contact_id"] = keep["id"]
        body = dict(give)
        if tags - set(keep.get("tags") or []):
            body["tags"] = sorted(tags)
        if body:
            call("PUT", f"{g.base_url}/contacts/{keep['id']}", json=body)
        save(f"{DATA}/contact_map.json", cm)
        save(f"{DATA}/apt_map.json", am)
        print(f"  Oryx {pat}: kept {keep['id']}")
    print(f"\nDeleted {ok} duplicate contact(s). The sync's notes were updated.")
    if LIMIT and todo:
        print(f"Search the patient in GHL: ONE contact ({todo[0][1]['id']}) is left.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

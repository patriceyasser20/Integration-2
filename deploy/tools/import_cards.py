"""Give the imported patients (contacts tagged "oryx import") a card in the pipeline. Run on the Render Shell.

    python tools/import_cards.py mississauga                       DRY RUN: counts only, nothing is changed
    python tools/import_cards.py mississauga --apply --limit 1     makes ONE card, to check it in GHL
    python tools/import_cards.py mississauga --apply               makes them all

Who gets a card: a contact with the tag (TAG below) that
  * has NO opportunity yet, in any pipeline (never a second card for anyone),
  * is a patient in the practice system: the sync's own link, else the same email or phone AND the same name
    (a family shares phones and emails, so a phone alone is never enough),
  * had an appointment from FROM to TO (not cancelled / no show). From TO on, the live sync makes the cards.
The card:
  * pipeline GHL_PIPELINE_ID, column Existing Patient (GHL_STAGE_ID_EXISTING_PATIENT), value 0, open,
  * name: the patient's name,
  * source: the patient source the clinic recorded ("how did you hear about us"), else "<system> Sync",
  * "custom creation date" (the opportunity field named "... creation date ..."): the patient's FIRST appointment.
The contact gets the tag "sync existing patient" (how the sync knows them after a restart), and its own source
when it has none. A source of exactly "Instagram DM" / "Facebook DM" is never put on a contact: the clinic's
Instagram DM workflow would make a lead card for it.
"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))   # the program's files: one folder up from tools/
import json
import os
import re
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime, timezone

CID = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else ""
APPLY = "--apply" in sys.argv
LIMIT = int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else 0
TAG = (sys.argv[sys.argv.index("--tag") + 1] if "--tag" in sys.argv else "oryx import").strip().lower()
FROM = sys.argv[sys.argv.index("--from") + 1] if "--from" in sys.argv else "2026-01-01"
TO = sys.argv[sys.argv.index("--to") + 1] if "--to" in sys.argv else "2026-10-31"
WORKFLOW_SOURCES = {"instagram dm", "facebook dm"}

if os.environ.get("IMPCARDS_CHILD") != "1":
    if not CID:
        print(__doc__); sys.exit(1)
    sys.path.insert(0, os.getcwd())
    import launcher
    launcher.load_encrypted_store(os.environ)   # the keys kept in the encrypted store, as the server loads them
    ids = list(dict.fromkeys(launcher.clinic_ids(os.environ) + [CID]))
    env = launcher.child_environment(CID, ids, os.environ, 0, "/tmp/impcards_data")
    env["IMPCARDS_CHILD"] = "1"
    env["PYTHONPATH"] = os.getcwd()
    sys.exit(subprocess.run([sys.executable, __file__] + sys.argv[1:], env=env).returncode)

import requests

import config
import envconfig
envconfig.apply()
import pms
from ghl_client import GHLClient
from pms.oryx import client as oc

g = GHLClient()
LABEL = pms.capabilities().label


def call(method, url, **kw):
    r = None
    for attempt in range(6):
        r = requests.request(method, url, headers=g.headers, timeout=45, **kw)
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(8 * (attempt + 1)); continue
        time.sleep(0.12)
        return r
    return r


def digits(v):
    return "".join(ch for ch in str(v or "") if ch.isdigit())[-10:]


def squash(v):
    return "".join(ch for ch in str(v or "").lower() if ch.isalpha())


def tagged_contacts():
    """Every contact with TAG. GHL's contact search first; if this account doesn't offer it, every contact is
    listed and the tag checked here."""
    out, after = [], None
    while True:
        body = {"locationId": config.GHL_LOCATION_ID, "pageLimit": 100,
                "filters": [{"field": "tags", "operator": "contains", "value": [TAG]}]}
        if after:
            body["searchAfter"] = after
        r = call("POST", f"{g.base_url}/contacts/search", json=body)
        if r is None or r.status_code >= 400:
            if not out:
                print(f"  (contact search not available: HTTP {getattr(r, 'status_code', '?')}; listing every contact)")
                return list_all_contacts()
            break
        rows = r.json().get("contacts") or []
        # GHL already filtered by the tag; checked again only when it sends the tags back
        out += [c for c in rows if "tags" not in c or TAG in [str(t).strip().lower() for t in (c.get("tags") or [])]]
        if len(rows) < 100 or not rows[-1].get("searchAfter"):
            break
        after = rows[-1]["searchAfter"]
    return out


def list_all_contacts():
    out, after, after_id = [], None, None
    while True:
        params = {"locationId": config.GHL_LOCATION_ID, "limit": 100}
        if after_id:
            params.update(startAfter=after, startAfterId=after_id)
        r = call("GET", f"{g.base_url}/contacts/", params=params)
        if r is None or r.status_code >= 400:
            print(f"  couldn't list contacts: HTTP {getattr(r, 'status_code', '?')}"); break
        data = r.json()
        rows = data.get("contacts") or []
        out += [c for c in rows if TAG in [str(t).strip().lower() for t in (c.get("tags") or [])]]
        meta = data.get("meta") or {}
        if len(rows) < 100 or not meta.get("startAfterId"):
            break
        after, after_id = meta.get("startAfter"), meta.get("startAfterId")
        if len(out) and len(out) % 1000 == 0:
            print(f"    ... {len(out)} tagged so far")
    return out


def has_any_card(contact_id):
    r = call("GET", f"{g.base_url}/opportunities/search",
             params={"location_id": config.GHL_LOCATION_ID, "contact_id": contact_id})
    if r is None or r.status_code >= 400:
        return None   # unknown: treated as "has one", never risk a duplicate
    return bool(r.json().get("opportunities"))


def appointments_between(od, start, end):
    """{patient id: [days]} of real appointments (not cancelled / no show) between two dates."""
    rows, page = [], 1
    while True:
        got = oc._rows(od._get(f"/api/dso/v2/report/appointments/{start}/{end}", {"json": "true", "page": page}))
        rows += got
        if len(got) < 100000:
            break
        page += 1
    out = {}
    for r in rows:
        if not isinstance(r, dict):
            continue
        r = oc._flatten(r)
        pid = oc._pick(r, "patient")
        if pid is None or oc._status(oc._pick(r, "status")) in ("Broken", "UnschedList"):
            continue
        d = oc._part(r.get("date"), "year", "month", "day")
        if d:
            out.setdefault(str(pid), []).append(f"{d[0]:04d}-{d[1]:02d}-{d[2]:02d}")
    return out, len(rows)


def first_appointments(od, pats):
    out, this_year = {}, datetime.now().year
    for year in range(int(str(getattr(config, "ORYX_PATIENTS_SINCE", "2000-01-01"))[:4]), this_year + 1):
        try:
            got, n = appointments_between(od, f"{year}-01-01", f"{year}-12-31")
        except Exception as e:
            print(f"    {year}: couldn't read ({str(e)[:120]})"); continue
        for pid, days in got.items():
            if pid in pats:
                d = min(days)
                if pid not in out or d < out[pid]:
                    out[pid] = d
    return out


def field_id():
    defs = g.get_custom_field_defs("opportunity")
    for f in defs.values():
        if "creation date" in str(f.get("name", "")).lower():
            return f.get("id")
    return None


def main():
    print(f'Clinic "{CID}"   GHL location {config.GHL_LOCATION_ID}   {LABEL}   '
          + ("WRITING" if APPLY else "DRY RUN"))
    stage = getattr(config, "GHL_STAGE_ID_EXISTING_PATIENT", "") or ""
    if not stage:
        print("GHL_STAGE_ID_EXISTING_PATIENT isn't set for this clinic. Stopped."); return 1
    od = pms.make_client()
    if not hasattr(od, "_refresh_directory"):
        print("This script is for an Oryx clinic."); return 1
    fid = field_id()
    print(f"Pipeline {config.GHL_PIPELINE_ID}   column Existing Patient {stage}   creation-date field {fid or 'NONE'}")
    print(f'Patients with an appointment from {FROM} to {TO}; contacts tagged "{TAG}".\n')

    contacts = tagged_contacts()
    print(f"{len(contacts)} contact(s) tagged \"{TAG}\".")

    try:
        cm = json.load(open(f"/var/data/{CID}/contact_map.json"))
    except (OSError, ValueError):
        cm = {}
    pat_of = {cid: str(v["pat_num"]) for cid, v in cm.items() if isinstance(v, dict) and v.get("pat_num")}
    od._refresh_directory(force=True)
    d = od._directory
    by_email, by_phone = {}, {}
    for pid, p in d.items():
        if p.get("Email"):
            by_email.setdefault(p["Email"].strip().lower(), set()).add(pid)
        for ph in (p.get("WirelessPhone"), p.get("HmPhone")):
            if digits(ph):
                by_phone.setdefault(digits(ph), set()).add(pid)
    names = {pid: squash(p.get("FName")) + squash(p.get("LName")) for pid, p in d.items()}

    tally, matched = Counter(), []
    for c in contacts:
        cid = c.get("id")
        if cid in pat_of:
            matched.append((c, pat_of[cid])); tally["patient: linked by the sync"] += 1; continue
        cands = by_email.get(str(c.get("email") or "").strip().lower(), set()) | by_phone.get(digits(c.get("phone")), set())
        full = squash(c.get("firstName")) + squash(c.get("lastName")) or squash(c.get("contactName") or c.get("name"))
        same = [p for p in cands if names.get(p) and names[p] == full]
        if len(same) == 1:
            matched.append((c, same[0])); tally["patient: found by email/phone + name"] += 1
        elif not cands:
            tally["NOT found in Oryx (no patient with that email/phone)"] += 1
        elif not same:
            tally["NOT found (email/phone belong to someone with another name)"] += 1
        else:
            tally["NOT sure (several patients match)"] += 1
    for k, n in tally.most_common():
        print(f"  {n:5}  {k}")

    print(f"\nReading Oryx appointments {FROM} to {TO} ...")
    seen, nrows = appointments_between(od, FROM, TO)
    print(f"  {nrows} appointment(s), {len(seen)} patient(s) with a real appointment.")
    inwin = [(c, p) for c, p in matched if p in seen]
    print(f"  {len(inwin)} of the {len(matched)} matched contact(s) had an appointment then; "
          f"{len(matched) - len(inwin)} didn't (no card).")

    print("\nChecking which of them already have a card (any pipeline) ...")
    todo, t2 = [], Counter()
    for i, (c, p) in enumerate(inwin, 1):
        if i % 200 == 0:
            print(f"    ... {i}/{len(inwin)}")
        has = has_any_card(c["id"])
        if has is None:
            t2["couldn't check (skipped, to be safe)"] += 1
        elif has:
            t2["already has a card (skipped)"] += 1
        else:
            t2["no card -> will get one"] += 1
            todo.append((c, p))
    for k, n in t2.most_common():
        print(f"  {n:5}  {k}")

    print(f"\nFinding the first appointment of {len(todo)} patient(s) ...")
    first = first_appointments(od, {p for _, p in todo})
    years = Counter((first.get(p) or "none")[:4] for _, p in todo)
    print("  first appointment, by year: " + ", ".join(f"{y}: {n}" for y, n in sorted(years.items())))
    srcs = Counter((od.patient_source_of(p) or f"(none -> {LABEL} Sync)") for _, p in todo)
    print("  patient source, most common: " + ", ".join(f"{s} ({n})" for s, n in srcs.most_common(10)))

    if LIMIT:
        todo = todo[:LIMIT]
    if not APPLY:
        print(f"\nWould make {len(todo)} card(s) in Existing Patient. Nothing was changed. Add --apply to make them.")
        return 0

    ok = failed = 0
    made = []
    for i, (c, p) in enumerate(todo, 1):
        pat = d.get(p) or {}
        name = f"{pat.get('FName', '')} {pat.get('LName', '')}".strip() or \
            f"{c.get('firstName', '')} {c.get('lastName', '')}".strip() or c.get("contactName") or "Patient"
        src = od.patient_source_of(p) or f"{LABEL} Sync"
        fields = [{"id": fid, "field_value": first[p]}] if fid and first.get(p) else None
        if has_any_card(c["id"]) is not False:    # checked again right before: never a second card
            print(f"  skipped {c['id']}: has a card now (or couldn't check)"); continue
        try:
            res = g.create_opportunity(contact_id=c["id"], name=name, monetary_value=0, source=src,
                                       custom_fields=fields, stage_id=stage)
            oid = (res.get("opportunity") or {}).get("id") or res.get("id")
            ok += 1
            made.append(oid)
        except Exception as e:
            failed += 1
            print(f"  FAILED contact {c['id']}: {str(e)[:200]}")
            continue
        tags = ["sync existing patient"]
        try:
            g.add_contact_tags(c["id"], tags)
        except Exception as e:
            print(f"  note: couldn't tag contact {c['id']}: {str(e)[:120]}")
        if not str(c.get("source") or "").strip() and src.strip().lower() not in WORKFLOW_SOURCES \
                and src != f"{LABEL} Sync":
            r = call("PUT", f"{g.base_url}/contacts/{c['id']}", json={"source": src})
            if r is None or r.status_code >= 400:
                print(f"  note: couldn't set the source on contact {c['id']}")
        if i % 50 == 0:
            print(f"  ... {i}/{len(todo)}")
    print(f"\nMade {ok} card(s), {failed} failed.")
    if LIMIT and made:
        print(f"Check card {made[0]} in GHL (Existing Patient): name, source, and the creation date field. "
              f"Then run again without --limit.")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())

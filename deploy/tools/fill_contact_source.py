"""Put the PATIENT SOURCE ("Referring sources" in Oryx: "Google search", "Friend or family", ...) in the GHL contact's
own Source field ({{contact.source}}) on contacts already in GHL. Run on the Render Shell.

    python tools/fill_contact_source.py mississauga                      DRY RUN, nothing is changed
    python tools/fill_contact_source.py mississauga --apply --limit 1    writes ONE contact, to check it in GHL
    python tools/fill_contact_source.py mississauga --apply              writes them all
    add --overwrite to ALSO replace a source GHL recorded itself for a lead ("Paid Search", "Website Form", ...)

Which contacts: those tagged TAG (the import, default "oryx import") and those the sync linked to a patient
(contact_map.json). An imported contact is matched to its patient by the same phone (else email) and a name that
fits (ghl_client.same_person). By default a contact's Source is only written when it is empty or one this program
wrote ("Oryx import", "Oryx Sync", ...): a lead's own attribution is kept. "Instagram DM" / "Facebook DM" are never
written (the clinic's DM workflow starts on them). Only counts and ids are printed, no names.
"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))   # the program's files: one folder up from tools/
import json
import os
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime, timezone

CID = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else ""
APPLY = "--apply" in sys.argv
LIMIT = int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else 0
TAG = (sys.argv[sys.argv.index("--tag") + 1] if "--tag" in sys.argv else "oryx import").strip().lower()
OVERWRITE = "--overwrite" in sys.argv
WORKFLOW_SOURCES = {"instagram dm", "facebook dm"}

if os.environ.get("CSOURCE_CHILD") != "1":
    if not CID:
        print(__doc__); sys.exit(1)
    sys.path.insert(0, os.getcwd())
    import launcher
    launcher.load_encrypted_store(os.environ)   # the keys kept in the encrypted store, as the server loads them
    ids = list(dict.fromkeys(launcher.clinic_ids(os.environ) + [CID]))
    env = launcher.child_environment(CID, ids, os.environ, 0, "/tmp/csource_data")
    env["CSOURCE_CHILD"] = "1"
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


def tz():
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(getattr(config, "GHL_TIMEZONE", "") or "America/Toronto")
    except Exception:
        return timezone.utc


TZ = tz()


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


def digits(v):
    return "".join(ch for ch in str(v or "") if ch.isdigit())[-10:]


def squash(v):
    return "".join(ch for ch in str(v or "").lower() if ch.isalpha())


def tagged_contacts():
    out, after = [], None
    while True:
        body = {"locationId": config.GHL_LOCATION_ID, "pageLimit": 100,
                "filters": [{"field": "tags", "operator": "contains", "value": [TAG]}]}
        if after:
            body["searchAfter"] = after
        r = call("POST", f"{g.base_url}/contacts/search", json=body)
        if r is None or r.status_code >= 400:
            print(f"  couldn't search contacts by tag (HTTP {getattr(r, 'status_code', '?')})"); break
        rows = r.json().get("contacts") or []
        out += rows
        if len(rows) < 100 or not rows[-1].get("searchAfter"):
            break
        after = rows[-1]["searchAfter"]
    return out


def main():
    print(f'Clinic "{CID}"   GHL location {config.GHL_LOCATION_ID}   {pms.capabilities().label}   '
          + ("WRITING" if APPLY else "DRY RUN") + ("   OVERWRITE lead sources" if OVERWRITE else ""))
    od = pms.make_client()
    if not hasattr(od, "patient_source_of"):
        print("This practice system's client has no patient_source_of (deploy the new pms client). Stopped."); return 1
    try:
        cm = json.load(open(f"/var/data/{CID}/contact_map.json"))
    except (OSError, ValueError):
        cm = {}
    targets = {cid: str(v["pat_num"]) for cid, v in cm.items() if isinstance(v, dict) and v.get("pat_num")}
    tally = Counter({"linked by the sync": len(targets)})
    if hasattr(od, "_refresh_directory"):
        od._refresh_directory(force=True)
        d = od._directory
        by_email, by_phone = {}, {}
        for pid, p in d.items():
            if p.get("Email"):
                by_email.setdefault(p["Email"].strip().lower(), set()).add(pid)
            for ph in (p.get("WirelessPhone"), p.get("HmPhone")):
                if digits(ph):
                    by_phone.setdefault(digits(ph), set()).add(pid)
        tagged = tagged_contacts()
        print(f'{len(tagged)} contact(s) tagged "{TAG}".')
        for c in tagged:
            if c.get("id") in targets:
                continue
            cands = by_phone.get(digits(c.get("phone")), set()) or by_email.get(str(c.get("email") or "").strip().lower(), set())
            same = [p for p in cands if g.same_person(c, d[p].get("FName", ""), d[p].get("LName", ""))]
            if len(same) == 1:
                targets[c["id"]] = same[0]; tally["imported, matched (phone/email + name)"] += 1
            else:
                tally["imported, not matched (left alone)"] += 1
    for k, n in tally.most_common():
        print(f"  {n:5}  {k}")

    todo, t2, srcs = [], Counter(), Counter()
    for i, (cid, pat) in enumerate(targets.items(), 1):
        if i % 500 == 0:
            print(f"  ... {i}/{len(targets)} looked at")
        src = str(od.patient_source_of(pat) or "").strip()[:255]
        if not src:
            t2["the clinic recorded no patient source"] += 1; continue
        if src.lower() in WORKFLOW_SOURCES:
            t2["patient source is Instagram/Facebook DM (never written: the DM workflow)"] += 1; continue
        try:
            c = g.get_contact(cid) or {}
        except Exception:
            t2["contact gone from GHL"] += 1; continue
        now = str(c.get("source") or "").strip()
        time.sleep(0.05)
        if now == src:
            t2["already right"] += 1; continue
        if now.lower() not in g.OUR_SOURCES and not OVERWRITE:
            t2["has a source of its own (a lead's attribution): kept"] += 1; continue
        t2["to write" + (" (replacing a lead's source)" if now.lower() not in g.OUR_SOURCES else "")] += 1
        todo.append((cid, src))
        srcs[src] += 1
    for k, n in t2.most_common():
        print(f"  {n:5}  {k}")
    if srcs:
        print("  patient sources to write, most common: " + ", ".join(f"{s} ({n})" for s, n in srcs.most_common(10)))
    if LIMIT:
        todo = todo[:LIMIT]
    if not APPLY:
        print(f"\nWould write {len(todo)} contact(s). Nothing was changed. Add --apply to write.")
        return 0
    ok = bad = 0
    for i, (cid, src) in enumerate(todo, 1):
        r = call("PUT", f"{g.base_url}/contacts/{cid}", json={"source": src})
        if r is not None and r.status_code < 400:
            ok += 1
        else:
            bad += 1
            if bad <= 5:
                print(f"  contact {cid}: not written ({getattr(r, 'status_code', '?')} {(getattr(r, 'text', '') or '')[:120]})")
        if i % 250 == 0:
            print(f"  ... {i}/{len(todo)}")
    print(f"\nWrote {ok} contact(s), {bad} failed.")
    if LIMIT and ok:
        print(f"Open contact {todo[0][0]} in GHL: its Source should say \"{todo[0][1]}\". Then run again without --limit.")
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())

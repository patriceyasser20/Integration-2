"""Fill "Patient Created Date" / "Patient Created Time" on contacts already in GHL: the exact date and time the patient
was created in the practice system. Run on the Render Shell.

    python tools/fill_patient_created.py mississauga                      DRY RUN, nothing is changed
    python tools/fill_patient_created.py mississauga --apply --limit 1    writes ONE contact, to check it in GHL
    python tools/fill_patient_created.py mississauga --apply              writes them all

GHL can't change a contact's own "Date added" (its API refuses it), so the original date lives in contact fields:
every contact field whose name contains "patient created" is filled. A Date field gets the day ("2026-10-24"),
any other kind (Single Line) the day AND time at the clinic ("2026-10-24 09:07").

When the patient's FIRST APPOINTMENT is earlier than the practice system's date (Oryx's date is then the day the
records were moved into Oryx, 2023), the first appointment is written instead (Oryx clinics).

Which contacts: those tagged TAG (the import, default "oryx import") and those the sync linked to a patient
(contact_map.json). An imported contact is matched to its patient by the same phone (else email) and a name that
fits (ghl_client.same_person).
Only fields that are empty or hold something else are written. Only counts and ids are printed, no names.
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

if os.environ.get("PCREATED_CHILD") != "1":
    if not CID:
        print(__doc__); sys.exit(1)
    sys.path.insert(0, os.getcwd())
    import launcher
    launcher.load_encrypted_store(os.environ)   # the keys kept in the encrypted store, as the server loads them
    ids = list(dict.fromkeys(launcher.clinic_ids(os.environ) + [CID]))
    env = launcher.child_environment(CID, ids, os.environ, 0, "/tmp/pcreated_data")
    env["PCREATED_CHILD"] = "1"
    env["PYTHONPATH"] = os.getcwd()
    sys.exit(subprocess.run([sys.executable, __file__] + sys.argv[1:], env=env).returncode)

import requests

import config
import envconfig
envconfig.apply()
config.ORYX_PIPELINE = True
import pms
from ghl_client import GHLClient
try:
    from pms.oryx import client as oc
except Exception:
    oc = None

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


def clinic_time(raw):
    t = str(raw or "").strip()
    if not t:
        return ""
    try:
        dt = datetime.fromisoformat(t.replace("Z", "+00:00"))
    except ValueError:
        return t[:10] if len(t) >= 10 and t[4] == "-" else ""
    if dt.tzinfo is not None:
        dt = dt.astimezone(TZ)
    return dt.strftime("%Y-%m-%d %H:%M")


def created_fields():
    r = call("GET", f"{g.base_url}/locations/{config.GHL_LOCATION_ID}/customFields", params={"model": "contact"})
    out = []
    for f in (r.json().get("customFields") or []) if r is not None and r.status_code < 400 else []:
        if "patient created" in str(f.get("name", "")).lower():
            out.append((f["id"], str(f.get("dataType") or "").upper(), f.get("name")))
    return out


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


def value_of(contact, fid):
    for f in contact.get("customFields") or contact.get("customField") or []:
        if f.get("id") == fid:
            return str(f.get("value") if f.get("value") is not None else f.get("fieldValue") or "")
    return ""


def first_visits(od, pats):
    """Oryx patient id -> day of their first real appointment (read one year at a time, only these patients kept)."""
    out = {}
    for year in range(int(str(getattr(config, "ORYX_PATIENTS_SINCE", "2015-01-01"))[:4]), datetime.now().year + 1):
        rows = None
        for attempt in range(3):
            try:
                rows = oc._rows(od._get(f"/api/dso/v2/report/appointments/{year}-01-01/{year}-12-31", {"json": "true"}))
                break
            except Exception as e:
                print(f"    {year}: Oryx didn't answer ({str(e)[:80]}), trying again")
                time.sleep(20 * (attempt + 1))
        for r in rows or []:
            if not isinstance(r, dict):
                continue
            r = oc._flatten(r)
            pid = str(oc._pick(r, "patient") or "")
            if pid not in pats or oc._status(oc._pick(r, "status")) in ("Broken", "UnschedList", "Planned"):
                continue
            d = oc._part(r.get("date"), "year", "month", "day")
            if d:
                day = f"{d[0]:04d}-{d[1]:02d}-{d[2]:02d}"
                if pid not in out or day < out[pid]:
                    out[pid] = day
        print(f"    {year}: read" + ("" if rows is not None else " FAILED (those patients keep Oryx's date)"))
        del rows
    return out


def main():
    print(f'Clinic "{CID}"   GHL location {config.GHL_LOCATION_ID}   {pms.capabilities().label}   '
          + ("WRITING" if APPLY else "DRY RUN"))
    fields = created_fields()
    if not fields:
        print('No contact field with "patient created" in its name. Create "Patient Created Date" (Date Picker) and '
              '"Patient Created Time" (Single Line) first. Stopped.')
        return 1
    print("Fields: " + ", ".join(f"{n} ({t.lower()})" for _, t, n in fields))
    od = pms.make_client()
    if not hasattr(od, "patient_created_at"):
        print("This practice system's client has no patient_created_at (deploy the new pms client). Stopped."); return 1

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

    firsts = {}
    if hasattr(od, "_refresh_directory"):
        print("Finding their first appointments (one year at a time) ...")
        od._send = lambda method, path, **kw: oc.requests.request(method, od.base + path, timeout=300, **kw)
        firsts = first_visits(od, {str(v) for v in targets.values()})
    todo, t2 = [], Counter()
    for i, (cid, pat) in enumerate(targets.items(), 1):
        if i % 500 == 0:
            print(f"  ... {i}/{len(targets)} looked at")
        when = clinic_time(od.patient_created_at(pat))
        fv = firsts.get(str(pat))
        if fv and (not when or fv < when[:10]):
            when = fv
            t2["(first appointment used: earlier than the practice system's date)"] += 1
        if not when:
            t2["no creation time in the practice system"] += 1; continue
        try:
            c = g.get_contact(cid) or {}
        except Exception:
            t2["contact gone from GHL"] += 1; continue
        want = [(fid, when[:10] if "DATE" in typ else when) for fid, typ, _ in fields]
        change = [(fid, v) for fid, v in want if value_of(c, fid)[:len(v)] != v]
        if not change:
            t2["already right"] += 1; continue
        t2["to write"] += 1
        todo.append((cid, change))
        time.sleep(0.05)
    for k, n in t2.most_common():
        print(f"  {n:5}  {k}")
    if todo:
        print(f"  e.g. contact {todo[0][0]}: {todo[0][1]}")
    if LIMIT:
        todo = todo[:LIMIT]
    if not APPLY:
        print(f"\nWould write {len(todo)} contact(s). Nothing was changed. Add --apply to write.")
        return 0
    ok = bad = 0
    for i, (cid, change) in enumerate(todo, 1):
        r = call("PUT", f"{g.base_url}/contacts/{cid}",
                 json={"customFields": [{"id": fid, "field_value": v} for fid, v in change]})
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
        print(f"Open contact {todo[0][0]} in GHL and check the two fields, then run again without --limit.")
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
"""ONE-TIME: every Oryx patient who has a phone or an email becomes a GHL contact (appointments or not). Render Shell.

    python tools/import_oryx_contacts.py mississauga                      DRY RUN: counts only, nothing is changed
    python tools/import_oryx_contacts.py mississauga --apply --limit 5    creates 5 contacts, to check them in GHL
    python tools/import_oryx_contacts.py mississauga --apply              creates all of them
    options: --shared-limit 10 a phone / email that 10+ patients share is the clinic's, not a family's: left off
             --skip-inactive   leave out patients marked inactive in Oryx (default: they are imported too)
             --no-family-tag   don't tag family contacts (default: a family member's contact gets the tag
                               "phone number or email belongs to another contact" + a note naming the first contact)

Who is already in GHL is decided like the sync does it: the contact holding the patient's PHONE (else EMAIL) whose
name fits (ghl_client.same_person: "Patrice" = "Patrice Yasser"). Those contacts are LEFT AS THEY ARE.
Everyone else gets a new contact with:
  * first and last name, phone and email from Oryx,
  * tag "oryx import" (like the first import, so the other scripts find them),
  * the patient source ("Referring sources") as the contact Source (never "Instagram DM" / "Facebook DM"),
  * "Patient Created Date" (the day) and "Patient Created Time" ("YYYY-MM-DD HH:MM", clinic time): the real date,
    since GHL's own "Created" date can't be set. When the patient's FIRST APPOINTMENT is earlier than Oryx's date
    (Oryx's date is then the day the records were moved into Oryx, 2023), the first appointment is used instead.
A family member whose phone / email is already on someone else's contact still gets their own contact, without the
detail GHL already has (GHL allows each phone and email once).
No cards are made here: import_appointments.py does the cards. Nothing is deleted or renamed.
Progress is saved in /var/data/<clinic>/oryx_contacts_done.json: a run that stops can be started again.

BEFORE --apply: in GHL -> Automation -> Workflows, set to Draft every PUBLISHED workflow triggered by
"Contact Created" or "Contact Tag" (oryx import): otherwise it fires for thousands of patients (texts, emails).
Only counts and ids are printed, no names.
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
SKIP_INACTIVE = "--skip-inactive" in sys.argv
FAMILY_TAG = "--no-family-tag" not in sys.argv
SHARED_LIMIT = int(sys.argv[sys.argv.index("--shared-limit") + 1]) if "--shared-limit" in sys.argv else 10
TAG = "oryx import"
WORKFLOW_SOURCES = {"instagram dm", "facebook dm"}

if os.environ.get("ORYXC_CHILD") != "1":
    if not CID:
        print(__doc__); sys.exit(1)
    sys.path.insert(0, os.getcwd())
    import launcher
    launcher.load_encrypted_store(os.environ)   # the keys kept in the encrypted store, as the server loads them
    ids = list(dict.fromkeys(launcher.clinic_ids(os.environ) + [CID]))
    env = launcher.child_environment(CID, ids, os.environ, 0, "/tmp/oryxc_data")
    env["ORYXC_CHILD"] = "1"
    env["PYTHONPATH"] = os.getcwd()
    sys.exit(subprocess.run([sys.executable, __file__] + sys.argv[1:], env=env).returncode)

import requests

import config
import envconfig
envconfig.apply()
config.ORYX_PIPELINE = True
if not FAMILY_TAG:
    config.FAMILY_CHECK_TAG = "off"          # the family tag + note are on hold
import pms
from pms.oryx import client as oc
from ghl_client import GHLClient

g = GHLClient()
DONE_FILE = f"/var/data/{CID}/oryx_contacts_done.json"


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


def phone_of(raw):
    d = re.sub(r"\D", "", str(raw or ""))
    if len(d) == 10:
        d = "1" + d
    return "+" + d if len(d) == 11 else None


def email_of(raw):
    e = str(raw or "").strip().lower()
    return e if re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", e) else None


def clinic_time(raw):
    t = str(raw or "").strip()
    if not t:
        return ""
    try:
        dt = datetime.fromisoformat(t.replace("Z", "+00:00"))
    except ValueError:
        return t[:10] if re.match(r"\d{4}-\d{2}-\d{2}", t) else ""
    if dt.tzinfo is not None:
        dt = dt.astimezone(TZ)
    return dt.strftime("%Y-%m-%d %H:%M")


def created_fields():
    r = call("GET", f"{g.base_url}/locations/{config.GHL_LOCATION_ID}/customFields", params={"model": "contact"})
    return [(f["id"], str(f.get("dataType") or "").upper(), f.get("name"))
            for f in ((r.json().get("customFields") or []) if r is not None and r.status_code < 400 else [])
            if "patient created" in str(f.get("name", "")).lower()]


def all_contacts():
    """Every contact in the location (phone, email, names), read once instead of searching per patient."""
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
        if len(out) % 2000 < 100:
            print(f"  ... {len(out)} GHL contacts read")
        if len(rows) < 100 or not rows[-1].get("searchAfter"):
            return out
        after = rows[-1]["searchAfter"]


def not_a_patient(f):
    """Why an Oryx record is NOT a patient to import, or "": a record the clinic deactivated as a "Duplicate", or a
    "(non-patient)": an insurance subscriber / payer entered only for billing (isSubscriber, and no birth date)."""
    if str(f.get("reason") or "").strip().lower() == "duplicate":
        return "deactivated in Oryx as a duplicate"
    if GHLClient.is_dup_record(oc._pick(f, "first"), oc._pick(f, "last")):
        return "marked as a duplicate in its name (\"_dup\")"
    # insurance subscribers / payers ("(non-patient)") ARE imported: the clinic keeps them as contacts
    return ""


def oryx_patients(od):
    od._send = lambda method, path, **kw: oc.requests.request(method, od.base + path, timeout=300, **kw)
    rows = oc._rows(od._get(f"/api/dso/v1/report/patients/{getattr(config, 'ORYX_PATIENTS_SINCE', '2000-01-01')}",
                            {"json": "true"}))
    out, t = [], Counter()
    for r in rows:
        if not isinstance(r, dict):
            continue
        f = oc._flatten(r)
        pid = oc._pick(f, "patient") or oc._pick(f, "id")
        if pid is None:
            continue
        t["Oryx patients"] += 1
        why = not_a_patient(f)
        if why:
            t[f"skipped: {why}"] += 1; continue
        first, last = str(oc._pick(f, "first") or "").strip(), str(oc._pick(f, "last") or "").strip()
        phone = phone_of(f.get("mobilePhone") or f.get("cellPhone") or f.get("homePhone") or f.get("workPhone"))
        email = email_of(oc._pick(f, "email"))
        inactive = f.get("inactive") is True or str(f.get("status") or "").lower() in ("inactive", "archived", "deceased")
        if not (phone or email):
            t["skipped: no phone and no email"] += 1; continue
        if not (first or last):
            t["skipped: no name"] += 1; continue
        if inactive:
            t["inactive in Oryx" + (" (skipped: --skip-inactive)" if SKIP_INACTIVE else " (imported)")] += 1
            if SKIP_INACTIVE:
                continue
        out.append({"id": str(pid), "first": first, "last": last, "phone": phone, "email": email,
                    "source": oc.patient_source_text(f), "created": clinic_time(f.get("created"))})
    return out, t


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


def mask(v):
    v = str(v)
    if "@" in v:
        a, b = v.split("@", 1)
        return f"{a[:1]}***@{b}"
    return "***" + v[-4:]


def drop_shared(patients, t):
    """A phone / email that SHARED_LIMIT+ patients have isn't a family's: it's the clinic's or a staff member's,
    typed in for patients who gave none. It is left off their contacts (no family tag naming a stranger); a patient
    left with no phone and no email is skipped."""
    n = Counter()
    for p in patients:
        for k in ("phone", "email"):
            if p[k]:
                n[p[k]] += 1
    shared = {v for v, c in n.items() if c >= SHARED_LIMIT}
    if shared:
        print(f"  {len(shared)} phone(s)/email(s) used by {SHARED_LIMIT}+ patients, left off their contacts: "
              + ", ".join(f"{mask(v)} ({n[v]})" for v in sorted(shared, key=lambda v: -n[v])[:8]))
    keep = []
    for p in patients:
        hit = [k for k in ("phone", "email") if p[k] in shared]
        for k in hit:
            p[k] = None
        if hit:
            t[f"shared clinic phone/email ({SHARED_LIMIT}+ patients) left off"] += 1
        if p["phone"] or p["email"]:
            keep.append(p)
        else:
            t["skipped: their only phone/email is a shared one"] += 1
    patients[:] = keep


def main():
    print(f'Clinic "{CID}"   GHL location {config.GHL_LOCATION_ID}   {pms.capabilities().label}   '
          + ("WRITING" if APPLY else "DRY RUN") + ("   family tag ON" if FAMILY_TAG else "   family tag OFF"))
    if pms.capabilities().label.lower() != "oryx":
        print("This script is for an Oryx clinic. Stopped."); return 1
    fields = created_fields()
    print("Patient Created fields: " + (", ".join(f"{n} ({t.lower()})" for _, t, n in fields) or "none found"))
    od = pms.make_client()
    patients, t = oryx_patients(od)
    drop_shared(patients, t)
    try:
        done = json.load(open(DONE_FILE))
    except (OSError, ValueError):
        done = {}

    print("Reading every GHL contact (a few minutes)...")
    by_phone, by_email = {}, {}
    contacts = all_contacts()
    for c in contacts:
        if digits(c.get("phone")):
            by_phone.setdefault(digits(c.get("phone")), c)
        if c.get("email"):
            by_email.setdefault(str(c["email"]).strip().lower(), c)
    print(f"{len(contacts)} GHL contact(s).")

    todo, claim, fam, holder_names = [], [], Counter(), Counter()
    try:
        cm = json.load(open(f"/var/data/{CID}/contact_map.json"))
    except (OSError, ValueError):
        cm = {}
    linked = {str(v.get("pat_num")) for v in cm.values() if isinstance(v, dict) and v.get("pat_num") is not None}
    owner = {cid: str(v.get("pat_num")) for cid, v in cm.items() if isinstance(v, dict) and v.get("pat_num") is not None}
    for p in patients:
        if p["id"] in done:
            t["created by an earlier run of this script"] += 1; continue
        if p["id"] in linked:
            t["already linked by the sync to a contact (left as it is)"] += 1; continue
        holder = by_phone.get(digits(p["phone"])) if p["phone"] else None
        holder_e = by_email.get(p["email"]) if p["email"] else None
        same = next((h for h in (holder, holder_e) if h and g.same_person(h, p["first"], p["last"])
                     and owner.get(h.get("id"), p["id"]) == p["id"]), None)   # not another patient's contact
        if same:
            if not same.get("id"):
                t["same person as another Oryx patient of this import (entered twice in Oryx): skipped"] += 1
            elif g._no_real_name(same):
                t["already in GHL as a call lead with no real name: gets the patient's name"] += 1
                claim.append((same, p))
                same["firstName"], same["lastName"] = p["first"], p["last"]   # a family member after them is family
            else:
                t["already in GHL (left as it is)"] += 1
            continue
        family = bool(holder or holder_e)
        if family:
            h = holder or holder_e
            fam["another Oryx patient of this import (a family sharing it)" if not h.get("id")
                else "a GHL contact with another first name"] += 1
            if h.get("id"):
                holder_names[" ".join(str(h.get(k) or "") for k in ("firstName", "lastName")).strip()] += 1
        t["to create" + (" (family: phone/email already on another contact)" if family else "")] += 1
        todo.append(p)
        # what this run creates counts too: a second family member after them is a family contact
        fake = {"firstName": p["first"], "lastName": p["last"], "phone": p["phone"], "email": p["email"]}
        if p["phone"] and not holder:
            by_phone[digits(p["phone"])] = fake
        if p["email"] and not holder_e:
            by_email[p["email"]] = fake
    for k, n in sorted(t.items(), key=lambda kv: -kv[1]):
        print(f"  {n:6}  {k}")
    if fam:
        print("  the family ones: their phone / email is on " + ", ".join(f"{k} ({n})" for k, n in fam.most_common()))
        rep_names = [(k, n) for k, n in holder_names.most_common(15) if n >= 3]
        if rep_names:
            print("  GHL contact names holding 3+ patients' phone/email (placeholders?): "
                  + ", ".join(f"{k or '(empty)'} ({n})" for k, n in rep_names))
    years = Counter((p["created"][:4] or "unknown") for p in todo)
    print("  to create, by the year they were created in Oryx: " + ", ".join(f"{y}: {n}" for y, n in sorted(years.items())))
    srcs = Counter(p["source"] for p in todo if p["source"])
    print(f"  {sum(srcs.values())} of them have a patient source; most common: "
          + ", ".join(f"{s} ({n})" for s, n in srcs.most_common(8)))
    if LIMIT:
        todo, claim = todo[:LIMIT], claim[:LIMIT]
    print("Finding their first appointments (one year at a time) ...")
    firsts = first_visits(od, {p["id"] for p in todo} | {p["id"] for _, p in claim})
    moved = 0
    for p in todo + [p for _, p in claim]:
        fv = firsts.get(p["id"])
        if fv and (not p["created"] or fv < p["created"][:10]):
            p["created"] = fv
            moved += 1
    yrs = Counter((p["created"][:4] or "none") for p in todo)
    print(f"  Patient Created = first appointment for {moved} of them (earlier than Oryx's date). "
          "Patient Created by year now: " + ", ".join(f"{y}: {n}" for y, n in sorted(yrs.items())))
    if not APPLY:
        print(f"\nWould create {len(todo)} contact(s) and name {len(claim)} call lead(s). Nothing was changed. "
              "Set the 'Contact Created' workflows to Draft, then add --apply --limit 5.")
        return 0

    ok = bad = 0
    first_ids = []
    for h, p in claim:
        body = {"firstName": p["first"], "lastName": p["last"],
                "tags": list(dict.fromkeys((h.get("tags") or []) + [TAG]))}
        if p["source"] and p["source"].lower() not in WORKFLOW_SOURCES and \
                str(h.get("source") or "").strip().lower() in g.OUR_SOURCES | {""}:
            body["source"] = p["source"][:255]
        if fields and p["created"]:
            body["customFields"] = [{"id": fid, "field_value": p["created"][:10] if "DATE" in typ else p["created"]}
                                    for fid, typ, _ in fields]
        r = call("PUT", f"{g.base_url}/contacts/{h['id']}", json=body)
        if r is not None and r.status_code < 400:
            done[p["id"]] = h["id"]
            if len(first_ids) < 5:
                first_ids.append(h["id"])
        else:
            print(f"  call lead {h['id']}: not named ({getattr(r, 'status_code', '?')})")
    if claim:
        print(f"Named {len(claim)} call lead(s) after their patient.")
    for i, p in enumerate(todo, 1):
        extra = {"source": p["source"][:255]} if p["source"] and p["source"].lower() not in WORKFLOW_SOURCES else {}
        if fields and p["created"]:
            extra["customFields"] = [{"id": fid, "field_value": p["created"][:10] if "DATE" in typ else p["created"]}
                                     for fid, typ, _ in fields]
        try:
            try:
                res = g.upsert_contact(p["first"], p["last"], p["phone"], p["email"], tags=[TAG], extra=extra or None)
            except Exception as e:
                # GHL refuses some emails Oryx holds ("email must be an email": a typo like "name@gmail..com"):
                # the contact is made with the phone only; the clinic fixes the email in Oryx
                if not (p["email"] and p["phone"] and "email" in str(getattr(getattr(e, "response", None), "text", "")
                                                                     or e).lower()):
                    raise
                print(f"  Oryx patient {p['id']}: GHL refused the email; created with the phone only")
                res = g.upsert_contact(p["first"], p["last"], p["phone"], None, tags=[TAG], extra=extra or None)
            cid = (res.get("contact") or {}).get("id") or res.get("id")
            done[p["id"]] = cid or "created"
            ok += 1
            if len(first_ids) < 5 and cid:
                first_ids.append(cid)
        except Exception as e:
            bad += 1
            if bad <= 10:
                print(f"  Oryx patient {p['id']}: not created ({str(e)[:150]})")
        time.sleep(0.12)
        if i % 100 == 0 or i == len(todo):
            tmp = DONE_FILE + ".tmp"
            json.dump(done, open(tmp, "w"))
            os.replace(tmp, DONE_FILE)
        if i % 250 == 0:
            print(f"  ... {i}/{len(todo)} ({ok} created, {bad} failed)")
    print(f"\nCreated {ok} contact(s), {bad} failed.")
    if LIMIT and first_ids:
        print("Open them in GHL to check (name, phone/email, Source, Patient Created Date/Time, tag):")
        for cid in first_ids:
            print(f"  https://app.gohighlevel.com/v2/location/{config.GHL_LOCATION_ID}/contacts/detail/{cid}")
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
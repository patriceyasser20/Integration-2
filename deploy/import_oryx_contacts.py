"""ONE-TIME: every Oryx patient who has a phone or an email becomes a GHL contact (appointments or not). Render Shell.

    python import_oryx_contacts.py mississauga                      DRY RUN: counts only, nothing is changed
    python import_oryx_contacts.py mississauga --apply --limit 5    creates 5 contacts, to check them in GHL
    python import_oryx_contacts.py mississauga --apply              creates all of them
    options: --skip-inactive   leave out patients marked inactive in Oryx (default: they are imported too)
             --family-tag      tag family contacts "phone number or email belongs to another contact" + a note
                               naming the first contact (default: ON HOLD, they are created without the tag)

Who is already in GHL is decided like the sync does it: the contact holding the patient's PHONE (else EMAIL) whose
name fits (ghl_client.same_person: "Patrice" = "Patrice Yasser"). Those contacts are LEFT AS THEY ARE.
Everyone else gets a new contact with:
  * first and last name, phone and email from Oryx,
  * tag "oryx import" (like the first import, so the other scripts find them),
  * the patient source ("Referring sources") as the contact Source (never "Instagram DM" / "Facebook DM"),
  * "Patient Created Date" (the day) and "Patient Created Time" ("YYYY-MM-DD HH:MM", clinic time): the real date,
    since GHL's own "Created" date can't be set.
A family member whose phone / email is already on someone else's contact still gets their own contact, without the
detail GHL already has (GHL allows each phone and email once).
No cards are made here: import_appointments.py does the cards. Nothing is deleted or renamed.
Progress is saved in /var/data/<clinic>/oryx_contacts_done.json: a run that stops can be started again.

BEFORE --apply: in GHL -> Automation -> Workflows, set to Draft every PUBLISHED workflow triggered by
"Contact Created" or "Contact Tag" (oryx import): otherwise it fires for thousands of patients (texts, emails).
Only counts and ids are printed, no names.
"""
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
FAMILY_TAG = "--family-tag" in sys.argv
TAG = "oryx import"
WORKFLOW_SOURCES = {"instagram dm", "facebook dm"}

if os.environ.get("ORYXC_CHILD") != "1":
    if not CID:
        print(__doc__); sys.exit(1)
    sys.path.insert(0, os.getcwd())
    import launcher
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


def main():
    print(f'Clinic "{CID}"   GHL location {config.GHL_LOCATION_ID}   {pms.capabilities().label}   '
          + ("WRITING" if APPLY else "DRY RUN") + ("" if FAMILY_TAG else "   family tag ON HOLD"))
    if pms.capabilities().label.lower() != "oryx":
        print("This script is for an Oryx clinic. Stopped."); return 1
    fields = created_fields()
    print("Patient Created fields: " + (", ".join(f"{n} ({t.lower()})" for _, t, n in fields) or "none found"))
    od = pms.make_client()
    patients, t = oryx_patients(od)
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

    todo = []
    for p in patients:
        if p["id"] in done:
            t["created by an earlier run of this script"] += 1; continue
        holder = by_phone.get(digits(p["phone"])) if p["phone"] else None
        holder_e = by_email.get(p["email"]) if p["email"] else None
        if (holder and g.same_person(holder, p["first"], p["last"])) or \
                (holder_e and g.same_person(holder_e, p["first"], p["last"])):
            t["already in GHL (left as it is)"] += 1; continue
        family = bool(holder or holder_e)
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
    years = Counter((p["created"][:4] or "unknown") for p in todo)
    print("  to create, by the year they were created in Oryx: " + ", ".join(f"{y}: {n}" for y, n in sorted(years.items())))
    srcs = Counter(p["source"] for p in todo if p["source"])
    print(f"  {sum(srcs.values())} of them have a patient source; most common: "
          + ", ".join(f"{s} ({n})" for s, n in srcs.most_common(8)))
    if LIMIT:
        todo = todo[:LIMIT]
    if not APPLY:
        print(f"\nWould create {len(todo)} contact(s). Nothing was changed. "
              "Set the 'Contact Created' workflows to Draft, then add --apply --limit 5.")
        return 0

    ok = bad = 0
    first_ids = []
    for i, p in enumerate(todo, 1):
        extra = {"source": p["source"][:255]} if p["source"] and p["source"].lower() not in WORKFLOW_SOURCES else {}
        if fields and p["created"]:
            extra["customFields"] = [{"id": fid, "field_value": p["created"][:10] if "DATE" in typ else p["created"]}
                                     for fid, typ, _ in fields]
        try:
            res = g.upsert_contact(p["first"], p["last"], p["phone"], p["email"], tags=[TAG], extra=extra or None)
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

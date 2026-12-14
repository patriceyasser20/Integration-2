"""Run INSIDE one clinic's environment: the clinic's ACTIVE patients (an appointment in the last 12 months or the
next 3 months) who have NO usable phone and NO usable email in the practice system. The sync can't put them in GHL
(no way to match or reach them), so the front desk should add a cell phone or an email. Read-only.

The same pass serves the Contacts screen: it reads the clinic's GHL contacts once (read-only) to tell which active
patients are already in GHL (matched like the sync / contacts import: phone, else email, with a fitting name) and lists
FAMILIES: active patients sharing one phone or email, with the GHL contact holding it. Only contact ids, patient numbers,
names and a masked phone / email ("phone ending 0123", "j•••@gmail.com") are written out.

    python -m dashboard.missing                          the default window (12 months back, 3 months ahead)
    python -m dashboard.missing 2024-01-01 2026-12-31    appointments in that window instead
  progress lines, then one JSON line {"patients": [...], "looked_at": N, "from": ..., "to": ...}
"""
import json
import re
import sys
from datetime import date, timedelta

BACK_DAYS, AHEAD_DAYS = 365, 90
SKIP = ("Planned", "UnschedList")          # treatment plans and the unscheduled list aren't visits


def phone_ok(rec):
    for k in ("WirelessPhone", "HmPhone", "WkPhone"):
        d = re.sub(r"\D", "", str(rec.get(k) or ""))
        if len(d) in (10, 11):
            return True
    return False


def email_ok(rec):
    return bool(re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", str(rec.get("Email") or "").strip()))


DUP = re.compile(r"(?i)(_dup\d*\b|\bdup(licate)?\d*\b)")


def is_dup(first, last):
    """A record the clinic marked as a duplicate ("Al-Rawi_dup2", "Dup", "duplicate"): not a real patient.
    "Dupont" / "Duprey" are real names and don't match."""
    return bool(DUP.search(f"{first or ''} {last or ''}"))


def sync_phone(rec):
    """The phone the sync gives GHL (handlers: cell, else home), as its last 10 digits; "" if none."""
    d = re.sub(r"\D", "", str(rec.get("WirelessPhone") or rec.get("HmPhone") or ""))
    return d[-10:] if len(d) in (10, 11) else ""


def sync_email(rec):
    e = str(rec.get("Email") or "").strip().lower()
    return e if email_ok({"Email": e}) else ""


def mask(kind, value):
    if kind == "phone":
        return "phone ending " + value[-4:]
    user, _, dom = value.partition("@")
    return f"{user[:1]}•••@{dom}"


def families(people, holders=None):
    """people: {pat: {"first", "last", "phone", "email"}} -> the shared phones / emails, biggest first. holders: a
    function (kind, value) -> the id of the GHL contact holding it ("" none, None unknown)."""
    groups = {}
    for pat, p in people.items():
        for kind in ("phone", "email"):
            if p.get(kind):
                groups.setdefault((kind, p[kind]), []).append(pat)
    out = []
    for (kind, value), pats in groups.items():
        if len(pats) < 2:
            continue
        out.append({"kind": kind, "mask": mask(kind, value),
                    "holder": holders(kind, value) if holders else None,
                    "members": [{"pat": q, "first": people[q]["first"], "last": people[q]["last"]}
                                for q in sorted(pats, key=lambda x: (len(x), x))]})
    out.sort(key=lambda f: (-len(f["members"]), f["mask"]))
    return out


def ghl_contacts():
    """Every contact of the clinic's GHL location (read once, read-only), or None when GHL can't be read."""
    try:
        import time
        import requests
        import config
        import ghl_client
        g = ghl_client.GHLClient()
    except Exception as e:
        print(f"GHL not read ({str(e)[:80]}): who is in GHL comes from the sync's own lists only", flush=True)
        return None
    out, after = [], None
    try:
        while True:
            body = {"locationId": config.GHL_LOCATION_ID, "pageLimit": 100}
            if after:
                body["searchAfter"] = after
            for attempt in range(5):
                r = requests.post(f"{g.base_url}/contacts/search", headers=g.headers, json=body, timeout=60)
                if r.status_code != 429:
                    break
                time.sleep(2 + attempt * 3)
            r.raise_for_status()
            rows = r.json().get("contacts") or []
            out += rows
            if len(out) % 2000 < 100:
                print(f"  ... {len(out)} GHL contacts read", flush=True)
            if len(rows) < 100 or not rows[-1].get("searchAfter"):
                return out
            after = rows[-1]["searchAfter"]
    except Exception as e:
        print(f"GHL contacts not read ({str(e)[:80]}): who is in GHL comes from the sync's own lists only", flush=True)
        return None


def _digits(v):
    return re.sub(r"\D", "", str(v or ""))[-10:]


def _norm(*parts):
    return re.sub(r"[^a-z]", "", "".join(str(p or "") for p in parts).lower())


def match_ghl(people, contacts):
    """Which active patients are already in GHL, decided like the sync and the contacts import do: the contact holding
    their phone (else email) whose name fits (ghl_client.same_person), else the ONE contact with exactly their name
    (a family member's contact, made without the shared phone / email). -> ({pat: contact id}, holders function)"""
    import ghl_client
    same = ghl_client.GHLClient.same_person
    by_phone, by_email, by_name = {}, {}, {}
    for c in contacts:
        if not c.get("id"):
            continue
        if _digits(c.get("phone")):
            by_phone.setdefault(_digits(c.get("phone")), c)
        if c.get("email"):
            by_email.setdefault(str(c["email"]).strip().lower(), c)
        n = _norm(c.get("firstName"), c.get("lastName"))
        if n:
            by_name.setdefault(n, []).append(c)
    found = {}
    for pat, p in people.items():
        for h in (by_phone.get(p["phone"]) if p["phone"] else None, by_email.get(p["email"]) if p["email"] else None):
            if h and same(h, p["first"], p["last"]):
                found[pat] = h["id"]
                break
        else:
            named = by_name.get(_norm(p["first"], p["last"])) or []
            if len(named) == 1 and p["first"] and p["last"]:
                found[pat] = named[0]["id"]

    def holders(kind, value):
        h = (by_phone if kind == "phone" else by_email).get(value)
        return (h or {}).get("id") or ""
    return found, holders


def bulk_patients(od, wanted):
    """Open Dental: the wanted patients' records read in pages (GET /patients/Simple, a hundred or so per call: far
    faster than one call per patient). {} for another practice system or when the call isn't available; patients it
    doesn't return are read one by one afterwards."""
    if "opendental" not in type(od).__module__.lower() or not hasattr(od, "base_url"):
        return {}
    import time
    import requests
    out, offset, left = {}, 0, set(wanted)
    try:
        for _ in range(2000):
            for attempt in range(5):
                r = getattr(od, "_http", requests).get(f"{od.base_url}/patients/Simple", headers=od.headers, params={"Offset": offset},
                                 timeout=120)
                if r.status_code != 429:
                    break
                time.sleep(3 + attempt * 5)
            r.raise_for_status()
            rows = r.json()
            if not isinstance(rows, list) or not rows:
                break
            for rec in rows:
                pat = str(rec.get("PatNum") or "")
                if pat in left:
                    out[pat] = rec
                    left.discard(pat)
            offset += len(rows)
            print(f"  ... {offset} patient records read, {len(out)}/{len(wanted)} active found", flush=True)
            if not left:
                break
    except Exception as e:
        print(f"Patients read in pages stopped ({str(e)[:80]}); the rest are read one by one", flush=True)
    return out


def main():
    import envconfig
    envconfig.apply()
    import config
    config.ORYX_PIPELINE = True            # Oryx: phones and emails come from its patients report
    import pms
    import calendar_sync as cs
    od = pms.make_client()
    today = date.today()
    start, end = (today - timedelta(days=BACK_DAYS)).isoformat(), (today + timedelta(days=AHEAD_DAYS)).isoformat()
    if len(sys.argv) >= 3:
        start, end = sys.argv[1], sys.argv[2]
    appts = [a for a in cs._all_appointments(od, start, end) if a.get("PatNum") and a.get("AptStatus") not in SKIP]
    by_pat = {}
    for a in appts:
        by_pat.setdefault(str(a["PatNum"]), []).append(str(a.get("AptDateTime") or "")[:10])
    print(f"{len(appts)} appointment(s), {len(by_pat)} patient(s) from {start} to {end}", flush=True)
    out, people, dup_records = [], {}, 0
    bulk = bulk_patients(od, set(by_pat))
    if bulk:
        print(f"{len(bulk)} of {len(by_pat)} active patients read in pages; the rest one by one", flush=True)
    for i, (pat, days) in enumerate(sorted(by_pat.items()), 1):
        if i % 100 == 0:
            print(f"  ... {i}/{len(by_pat)} patients looked at", flush=True)
        try:
            rec = bulk.get(pat) or od.get_patient(pat) or {}
            rec = rec[0] if isinstance(rec, list) and rec else rec
        except Exception as e:
            print(f"  patient #{pat}: couldn't be read ({str(e)[:80]})", flush=True)
            continue
        if is_dup(rec.get("FName"), rec.get("LName")):
            dup_records += 1                               # marked duplicate: not a patient, left out everywhere
            continue
        people[pat] = {"first": str(rec.get("FName") or "").strip(), "last": str(rec.get("LName") or "").strip(),
                       "phone": sync_phone(rec), "email": sync_email(rec)}
        if phone_ok(rec) or email_ok(rec):
            continue
        days = sorted(d for d in days if d)
        past = [d for d in days if d < today.isoformat()]
        future = [d for d in days if d >= today.isoformat()]
        out.append({"pat": pat, "first": str(rec.get("FName") or "").strip(), "last": str(rec.get("LName") or "").strip(),
                    "last_visit": past[-1] if past else "", "next_visit": future[0] if future else ""})
    print(f"{len(out)} patient(s) with no phone and no email", flush=True)
    print("Reading the clinic's GHL contacts (read-only)...", flush=True)
    contacts = ghl_contacts()
    found, holders = match_ghl(people, contacts) if contacts is not None else ({}, None)
    if contacts is not None:
        print(f"{len(contacts)} GHL contact(s); {len(found)} of the {len(people)} active patients found in GHL", flush=True)
    fams = families(people, holders)
    print(f"{len(fams)} phone(s) / email(s) shared by family members", flush=True)
    dups = [{"id": c["id"], "first": str(c.get("firstName") or ""), "last": str(c.get("lastName") or ""),
             "created": str(c.get("dateAdded") or "")[:10]}
            for c in contacts or [] if c.get("id") and is_dup(c.get("firstName"), c.get("lastName"))]
    if dup_records or dups:
        print(f"Marked duplicates: {dup_records} active record(s) left out, {len(dups)} GHL contact(s) found", flush=True)
    try:
        import config
        location = str(getattr(config, "GHL_LOCATION_ID", "") or "")
    except Exception:
        location = ""
    print(json.dumps({"patients": out, "looked_at": len(by_pat), "from": start, "to": end,
                      "active": sorted(people), "families": fams, "ghl": found,
                      "dups": dups if contacts is not None else None, "dup_records": dup_records,
                      "ghl_total": len(contacts) if contacts is not None else None,
                      "location": location}))
    return 0


if __name__ == "__main__":
    sys.exit(main())

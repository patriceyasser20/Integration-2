"""Run INSIDE one clinic's environment: the clinic's ACTIVE patients (an appointment in the last 12 months or the
next 3 months) who have NO usable phone and NO usable email in the practice system. The sync can't put them in GHL
(no way to match or reach them), so the front desk should add a cell phone or an email. Read-only.

The same pass also lists FAMILIES: active patients who share one phone or one email (the Contacts screen). GHL keeps one
contact per phone / email, so for each shared one it asks GHL which contact holds it (a read). The phone / email itself
is never written out: only a masked form ("ending 0123", "j•••@gmail.com").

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


MAX_LOOKUPS = 600


def families(people, ghl=None):
    """people: {pat: {"first", "last", "phone", "email"}} -> the shared phones / emails, biggest first. Each asks GHL
    (when a client is given) which contact holds it: "holder" = that contact's id, or "" / None (none / not asked)."""
    groups = {}
    for pat, p in people.items():
        for kind in ("phone", "email"):
            if p.get(kind):
                groups.setdefault((kind, p[kind]), []).append(pat)
    out = []
    for (kind, value), pats in groups.items():
        if len(pats) < 2:
            continue
        out.append({"kind": kind, "mask": mask(kind, value), "_value": value,
                    "members": [{"pat": q, "first": people[q]["first"], "last": people[q]["last"]} for q in sorted(pats, key=int if all(x.isdigit() for x in pats) else str)]})
    out.sort(key=lambda f: (-len(f["members"]), f["mask"]))
    for i, f in enumerate(out):
        value = f.pop("_value")
        f["holder"] = None
        if ghl is None or i >= MAX_LOOKUPS:
            continue
        try:
            kw = {"phone": "+1" + value} if f["kind"] == "phone" else {"email": value}
            found = ghl.find_contact_by_phone_or_email(**kw)
            f["holder"] = ((found or {}).get("contact") or {}).get("id") or ""
        except Exception:
            f["holder"] = None
    return out


def _ghl():
    try:
        import ghl_client
        return ghl_client.GHLClient()
    except Exception as e:
        print(f"GHL not asked which contact holds each shared phone / email ({str(e)[:80]})", flush=True)
        return None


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
    out, people = [], {}
    for i, (pat, days) in enumerate(sorted(by_pat.items()), 1):
        if i % 100 == 0:
            print(f"  ... {i}/{len(by_pat)} patients looked at", flush=True)
        try:
            rec = od.get_patient(pat) or {}
            rec = rec[0] if isinstance(rec, list) and rec else rec
        except Exception as e:
            print(f"  patient #{pat}: couldn't be read ({str(e)[:80]})", flush=True)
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
    fams = families(people)
    if fams:
        print(f"{len(fams)} phone(s) / email(s) shared by family members; asking GHL which contact holds each", flush=True)
        fams = families(people, _ghl())
    print(json.dumps({"patients": out, "looked_at": len(by_pat), "from": start, "to": end,
                      "active": sorted(people), "families": fams}))
    return 0


if __name__ == "__main__":
    sys.exit(main())

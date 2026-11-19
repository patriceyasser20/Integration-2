"""Run INSIDE one clinic's environment: the clinic's ACTIVE patients (an appointment in the last 12 months or the
next 3 months) who have NO usable phone and NO usable email in the practice system. The sync can't put them in GHL
(no way to match or reach them), so the front desk should add a cell phone or an email. Read-only.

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
    out = []
    for i, (pat, days) in enumerate(sorted(by_pat.items()), 1):
        if i % 100 == 0:
            print(f"  ... {i}/{len(by_pat)} patients looked at", flush=True)
        try:
            rec = od.get_patient(pat) or {}
            rec = rec[0] if isinstance(rec, list) and rec else rec
        except Exception as e:
            print(f"  patient #{pat}: couldn't be read ({str(e)[:80]})", flush=True)
            continue
        if phone_ok(rec) or email_ok(rec):
            continue
        days = sorted(d for d in days if d)
        past = [d for d in days if d < today.isoformat()]
        future = [d for d in days if d >= today.isoformat()]
        out.append({"pat": pat, "first": str(rec.get("FName") or "").strip(), "last": str(rec.get("LName") or "").strip(),
                    "last_visit": past[-1] if past else "", "next_visit": future[0] if future else ""})
    print(f"{len(out)} patient(s) with no phone and no email", flush=True)
    print(json.dumps({"patients": out, "looked_at": len(by_pat), "from": start, "to": end}))
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""READ-ONLY: the Oryx patients whose phone or email is SHARED by 10+ patients (the clinic's / a staff member's
number typed in for patients who gave none). Do they have appointments in 2026? Render Shell.

    python tools/shared_details_check.py mississauga
    python tools/shared_details_check.py mississauga --limit 5     a phone/email shared by 5+ patients counts

For every shared phone / email (masked: last 4 digits, first letter of the email): how many patients have it, how
many are inactive, how many have ANOTHER phone/email of their own, and how many had a real appointment in 2026
(Jan 1 - Oct 31, and from Nov 1 on). Only counts and Oryx patient ids are printed, no names. Nothing is changed.
"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))   # the program's files: one folder up from tools/
import os
import re
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import datetime

CID = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else ""
SHARED = int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else 10

if os.environ.get("SHARED_CHILD") != "1":
    if not CID:
        print(__doc__); sys.exit(1)
    sys.path.insert(0, os.getcwd())
    import launcher
    launcher.load_encrypted_store(os.environ)   # the keys kept in the encrypted store, as the server loads them
    ids = list(dict.fromkeys(launcher.clinic_ids(os.environ) + [CID]))
    env = launcher.child_environment(CID, ids, os.environ, 0, "/tmp/shared_data")
    env["SHARED_CHILD"] = "1"
    env["PYTHONPATH"] = os.getcwd()
    sys.exit(subprocess.run([sys.executable, __file__] + sys.argv[1:], env=env).returncode)

import config
import envconfig
envconfig.apply()
import pms
from pms.oryx import client as oc


def phone_of(raw):
    d = re.sub(r"\D", "", str(raw or ""))
    if len(d) == 10:
        d = "1" + d
    return "+" + d if len(d) == 11 else None


def email_of(raw):
    e = str(raw or "").strip().lower()
    return e if re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", e) else None


def mask(v):
    if "@" in v:
        a, b = v.split("@", 1)
        return f"{a[:1]}***@{b}"
    return "phone ***" + v[-4:]


def main():
    print(f'Clinic "{CID}"   GHL location {config.GHL_LOCATION_ID}   {pms.capabilities().label}   READ-ONLY')
    od = pms.make_client()
    if not hasattr(od, "_refresh_directory"):
        print("This script is for an Oryx clinic."); return 1
    od._send = lambda method, path, **kw: oc.requests.request(method, od.base + path, timeout=300, **kw)
    rows = oc._rows(od._get(f"/api/dso/v1/report/patients/{getattr(config, 'ORYX_PATIENTS_SINCE', '2000-01-01')}",
                            {"json": "true"}))
    pats = {}
    for r in rows:
        if not isinstance(r, dict):
            continue
        f = oc._flatten(r)
        pid = oc._pick(f, "patient") or oc._pick(f, "id")
        if pid is None:
            continue
        phones = {phone_of(f.get(k)) for k in ("mobilePhone", "cellPhone", "homePhone", "workPhone")} - {None}
        email = email_of(oc._pick(f, "email"))
        pats[str(pid)] = {"details": phones | ({email} if email else set()),
                          "inactive": f.get("inactive") is True}
    n = Counter(v for p in pats.values() for v in p["details"])
    shared = {v for v, c in n.items() if c >= SHARED}
    holders = defaultdict(set)
    for pid, p in pats.items():
        for v in p["details"] & shared:
            holders[v].add(pid)
    print(f"{len(pats)} Oryx patients; {len(shared)} phone(s)/email(s) shared by {SHARED}+ patients, "
          f"used by {len(set().union(*holders.values())) if holders else 0} patient(s).")
    if not shared:
        return 0

    print("Reading 2026 appointments ...")
    year = datetime.now().year
    before, after = set(), set()
    for start, end, bucket in ((f"{year}-01-01", f"{year}-10-31", before), (f"{year}-11-01", f"{year}-12-31", after)):
        for a in oc._rows(od._get(f"/api/dso/v2/report/appointments/{start}/{end}", {"json": "true"})):
            if not isinstance(a, dict):
                continue
            a = oc._flatten(a)
            if oc._status(oc._pick(a, "status")) not in ("Broken", "UnschedList", "Planned"):
                bucket.add(str(oc._pick(a, "patient") or ""))

    print(f"\n{'shared phone / email':28} {'patients':>8} {'inactive':>9} {'own other':>10} "
          f"{'appt Jan-Oct':>13} {'appt Nov+':>10}")
    total = Counter()
    for v in sorted(shared, key=lambda v: -len(holders[v])):
        ps = holders[v]
        own = {p for p in ps if pats[p]["details"] - shared}
        row = (len(ps), sum(1 for p in ps if pats[p]["inactive"]), len(own), len(ps & before), len(ps & after))
        print(f"{mask(v):28} {row[0]:>8} {row[1]:>9} {row[2]:>10} {row[3]:>13} {row[4]:>10}")
    allp = set().union(*holders.values())
    own = {p for p in allp if pats[p]["details"] - shared}
    print(f"\nAll of them: {len(allp)} patient(s); {sum(1 for p in allp if pats[p]['inactive'])} inactive; "
          f"{len(own)} have another phone/email of their own (still imported with it); "
          f"{len(allp - own)} have ONLY the shared one (left out by the imports).")
    print(f"  with a real appointment Jan 1 - Oct 31: {len(allp & before)} "
          f"(of them with only the shared detail: {len((allp - own) & before)})")
    print(f"  with a real appointment from Nov 1: {len(allp & after)} "
          f"(of them with only the shared detail: {len((allp - own) & after)})")
    ex = sorted((allp - own) & (before | after))[:15]
    if ex:
        print("  Oryx patient ids with only the shared detail AND a 2026 appointment (to look up in Oryx): "
              + ", ".join(ex))
    print("\nNothing was changed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

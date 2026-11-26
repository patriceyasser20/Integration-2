"""READ-ONLY: why did the sync make GHL contacts without phone or email at an Oryx clinic? Run on the Render Shell.

    python tools/oryx_dir_check.py mississauga
    python tools/oryx_dir_check.py mississauga "Asmi Sharma"      also looks up one patient (shown masked)

Checks, without changing anything:
  1. ORYX_PIPELINE: when it is off, the sync never reads phones and emails from Oryx at all;
  2. whether Oryx's patient list loads, and how many patients it holds;
  3. for every patient the sync has linked (contact_map.json): is the patient in that list, and with a phone/email?
  4. optionally one patient by name: in the list? which fields does Oryx return for them? (values masked)
"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))   # the program's files: one folder up from tools/
import json
import os
import subprocess
import sys
from collections import Counter

CID = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else ""
WHO = sys.argv[2] if len(sys.argv) > 2 else ""

if os.environ.get("DIRCHECK_CHILD") != "1":
    if not CID:
        print(__doc__); sys.exit(1)
    sys.path.insert(0, os.getcwd())
    import launcher
    launcher.load_encrypted_store(os.environ)   # the keys kept in the encrypted store, as the server loads them
    ids = list(dict.fromkeys(launcher.clinic_ids(os.environ) + [CID]))
    env = launcher.child_environment(CID, ids, os.environ, 0, "/tmp/dircheck_data")
    env["DIRCHECK_CHILD"] = "1"
    env["PYTHONPATH"] = os.getcwd()
    sys.exit(subprocess.run([sys.executable, __file__] + sys.argv[1:], env=env).returncode)

import config
import envconfig
envconfig.apply()
import pms


def mask(v):
    v = str(v or "")
    return "(empty)" if not v else (v[:2] + "*" * max(0, len(v) - 4) + v[-2:])


def main():
    print(f'Clinic "{CID}"   GHL location {config.GHL_LOCATION_ID}   {pms.capabilities().label}')
    print(f"ORYX_PIPELINE = {getattr(config, 'ORYX_PIPELINE', False)!r}"
          + ("   <- OFF: get_patient() never adds phone/email, so every new contact is made without them"
             if not getattr(config, "ORYX_PIPELINE", False) else ""))
    od = pms.make_client()
    if not hasattr(od, "_refresh_directory"):
        print("This practice system has no Oryx patient list. Nothing to check."); return 1

    od._refresh_directory(force=True)
    d = od._directory
    print(f"\nOryx patient list: {len(d)} patient(s) loaded"
          f"   (ORYX_PATIENTS_SINCE = {getattr(config, 'ORYX_PATIENTS_SINCE', '2000-01-01')})")
    if d:
        have = Counter(("phone" if (v.get("WirelessPhone") or v.get("HmPhone")) else "no phone") + " / "
                       + ("email" if v.get("Email") else "no email") for v in d.values())
        for k, n in have.most_common():
            print(f"    {n:6}  {k}")

    path = f"/var/data/{CID}/contact_map.json"
    try:
        cm = json.load(open(path))
    except (OSError, ValueError) as e:
        print(f"\n{path} couldn't be read ({e})."); cm = {}
    pats = {str(v.get("pat_num")) for v in cm.values() if isinstance(v, dict) and v.get("pat_num")}
    if pats:
        t = Counter()
        for p in pats:
            row = d.get(p)
            if not row:
                t["NOT in the patient list"] += 1
            elif row.get("WirelessPhone") or row.get("HmPhone") or row.get("Email"):
                t["in the list, with phone or email"] += 1
            else:
                t["in the list, but no phone and no email"] += 1
        print(f"\nPatients the sync has linked to a GHL contact: {len(pats)}")
        for k, n in t.most_common():
            print(f"    {n:6}  {k}")

    if WHO:
        want = WHO.strip().lower()
        print(f'\nLooking for "{WHO}":')
        hits = [(pid, v) for pid, v in d.items() if f"{v.get('FName', '')} {v.get('LName', '')}".strip().lower() == want]
        known = [pid for pid, v in getattr(od, "_patients", {}).items()
                 if f"{v.get('FName', '')} {v.get('LName', '')}".strip().lower() == want]
        print(f"    in the patient list: {len(hits)}   among appointment patients: {len(known)} {known[:5]}")
        for pid, v in hits[:5]:
            print(f"    patient {pid}: mobile {mask(v.get('WirelessPhone'))}  home {mask(v.get('HmPhone'))}  "
                  f"email {mask(v.get('Email'))}   linked by the sync: {'yes' if pid in pats else 'no'}")
        for pid in known[:5]:
            if pid not in d:
                print(f"    patient {pid} has appointments but is NOT in the patient list -> no phone/email for them")
                p = od.get_patient(pid)
                print(f"      get_patient() gives: mobile {mask(p.get('WirelessPhone'))}  email {mask(p.get('Email'))}")
    print("\nNothing was changed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

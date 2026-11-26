"""READ-ONLY: which date fields does Oryx give for a patient and an appointment? Run on the Render Shell.

    python tools/oryx_date_fields.py mississauga

We need each patient's FIRST visit (for "custom creation date" on imported cards). Oryx's docs show no sample
answers, so this lists every field name the patients report and the appointments report return, and for the
date-looking ones (first, visit, created, date, since, entry, booked) a few sample values. No names, phones or
emails are printed. Nothing is changed.
"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))   # the program's files: one folder up from tools/
import os
import subprocess
import sys
from collections import Counter
from datetime import datetime, timedelta

CID = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else ""

if os.environ.get("ODF_CHILD") != "1":
    if not CID:
        print(__doc__); sys.exit(1)
    sys.path.insert(0, os.getcwd())
    import launcher
    launcher.load_encrypted_store(os.environ)   # the keys kept in the encrypted store, as the server loads them
    ids = list(dict.fromkeys(launcher.clinic_ids(os.environ) + [CID]))
    env = launcher.child_environment(CID, ids, os.environ, 0, "/tmp/odf_data")
    env["ODF_CHILD"] = "1"
    env["PYTHONPATH"] = os.getcwd()
    sys.exit(subprocess.run([sys.executable, __file__] + sys.argv[1:], env=env).returncode)

import config
import envconfig
envconfig.apply()
import pms
from pms.oryx import client as oc   # noqa: E402

DATEISH = ("first", "visit", "creat", "date", "since", "entry", "book", "added", "regist", "last")


def walk(row, prefix=""):
    """(dotted key, value) for every leaf, objects like {"year","month","day"} kept whole."""
    for k, v in row.items():
        key = f"{prefix}{k}"
        if isinstance(v, dict) and not ({"year", "month", "day"} & set(v)):
            yield from walk(v, key + ".")
        else:
            yield key, v


def show(title, rows):
    print(f"\n{title}: {len(rows)} row(s)")
    if not rows:
        return
    keys, samples = Counter(), {}
    for r in rows[:2000]:
        if not isinstance(r, dict):
            continue
        for k, v in walk(r):
            keys[k] += 1
            if any(w in k.lower() for w in DATEISH) and v not in (None, "", [], {}):
                s = samples.setdefault(k, [])
                if len(s) < 3 and str(v) not in s:
                    s.append(str(v)[:60])
    print("  every field (how many rows have it):")
    print("   " + ", ".join(f"{k} ({n})" for k, n in sorted(keys.items())))
    print("  date-looking fields, sample values:")
    for k in sorted(samples):
        print(f"    {k:40} {' | '.join(samples[k])}")


def main():
    print(f'Clinic "{CID}"   GHL location {config.GHL_LOCATION_ID}   {pms.capabilities().label}')
    od = pms.make_client()
    since = (datetime.now() - timedelta(days=14)).strftime("%Y-%m-%d")
    show(f"Patients report since {since}", oc._rows(od._get(f"/api/dso/v1/report/patients/{since}", {"json": "true"})))
    day = (datetime.now() - timedelta(days=3)).strftime("%Y-%m-%d")
    show(f"Appointments report for {day}",
         oc._rows(od._get(f"/api/dso/v2/report/appointments/{day}/{day}", {"json": "true", "includePatient": "true"})))
    print("\nNothing was changed.")


if __name__ == "__main__":
    main()

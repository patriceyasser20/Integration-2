"""READ-ONLY: Oryx patients with NO phone and NO email (they can't be matched to GHL or imported). Render Shell.

    python oryx_no_details.py mississauga            counts + 15 examples
    python oryx_no_details.py mississauga --show 40  counts + 40 examples

Counts them (and how many are inactive, by the year they were created in Oryx, and how many had a real appointment in
2026, i.e. how many the 2026 import leaves out), then prints examples: Oryx patient id, name, created date, whether
they had a 2026 appointment. The examples hold patient names: keep them inside the team. Nothing is changed.
"""
import os
import random
import subprocess
import sys
from collections import Counter

CID = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else ""
SHOW = int(sys.argv[sys.argv.index("--show") + 1]) if "--show" in sys.argv else 15

if os.environ.get("NODET_CHILD") != "1":
    if not CID:
        print(__doc__); sys.exit(1)
    sys.path.insert(0, os.getcwd())
    import launcher
    ids = list(dict.fromkeys(launcher.clinic_ids(os.environ) + [CID]))
    env = launcher.child_environment(CID, ids, os.environ, 0, "/tmp/nodet_data")
    env["NODET_CHILD"] = "1"
    env["PYTHONPATH"] = os.getcwd()
    sys.exit(subprocess.run([sys.executable, __file__] + sys.argv[1:], env=env).returncode)

import config
import envconfig
envconfig.apply()
import pms
from pms.oryx import client as oc


def main():
    print(f'Clinic "{CID}"   GHL location {config.GHL_LOCATION_ID}   {pms.capabilities().label}   READ-ONLY')
    od = pms.make_client()
    if not hasattr(od, "_refresh_directory"):
        print("This script is for an Oryx clinic."); return 1
    od._send = lambda method, path, **kw: oc.requests.request(method, od.base + path, timeout=300, **kw)
    rows = oc._rows(od._get(f"/api/dso/v1/report/patients/{getattr(config, 'ORYX_PATIENTS_SINCE', '2000-01-01')}",
                            {"json": "true"}))
    pats = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        f = oc._flatten(r)
        pid = oc._pick(f, "patient") or oc._pick(f, "id")
        if pid is None:
            continue
        phone = f.get("mobilePhone") or f.get("cellPhone") or f.get("homePhone") or f.get("workPhone")
        email = oc._pick(f, "email")
        pats.append({"id": str(pid), "first": str(oc._pick(f, "first") or "").strip(),
                     "last": str(oc._pick(f, "last") or "").strip(), "created": str(f.get("created") or "")[:10],
                     "inactive": f.get("inactive") is True, "none": not (str(phone or "").strip() or str(email or "").strip())})
    none = [p for p in pats if p["none"]]
    print(f"\nOryx patients: {len(pats)}")
    print(f"  with NO phone and NO email: {len(none)}  ({len(none) * 100 / max(1, len(pats)):.1f}%)")
    print(f"    of them inactive in Oryx: {sum(1 for p in none if p['inactive'])}")

    seen = set()
    for a in oc._rows(od._get("/api/dso/v2/report/appointments/2026-01-01/2026-10-31", {"json": "true"})):
        if isinstance(a, dict) and oc._status(oc._pick(oc._flatten(a), "status")) not in ("Broken", "UnschedList"):
            seen.add(str(oc._pick(oc._flatten(a), "patient") or ""))
    with_2026 = [p for p in none if p["id"] in seen]
    print(f"    of them with a real appointment Jan 1 - Oct 31 2026: {len(with_2026)} "
          f"(these are the ones the 2026 import leaves out)")
    years = Counter(p["created"][:4] or "unknown" for p in none)
    print("  created in Oryx, by year: " + ", ".join(f"{y}: {n}" for y, n in sorted(years.items())))

    random.seed(7)
    ex = (random.sample(with_2026, min(len(with_2026), SHOW // 2 + SHOW % 2)) +
          random.sample([p for p in none if p["id"] not in seen], min(len(none) - len(with_2026), SHOW // 2)))
    print(f"\nExamples ({len(ex)}; keep inside the team): Oryx patient id | name | created | 2026 appointment | inactive")
    for p in ex:
        print(f"  {p['id']:>8} | {p['first']} {p['last']} | {p['created'] or '?'} | "
              f"{'yes' if p['id'] in seen else 'no'} | {'yes' if p['inactive'] else 'no'}")
    print("\nNothing was changed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Look at a patient in the clinic's practice system (Open Dental or Oryx) from the Render Shell, for when you
can't open it yourself. READ-ONLY: nothing is changed anywhere. No name is printed (only with --show).

    python tools/patient_check.py welland 12535 --since 2026-11-05
    python tools/patient_check.py welland 12535,12553,2448 --since 2026-11-03
    options: --since DAY   the lead day: visits from this day on are the ones the dashboard counts (default 2026-01-01)
             --show        also print the patient's name (keep that output inside the team)

It prints, per patient: when the patient was created in the practice system, their first visit ever, and every
appointment from --since on with its status, whether it was completed, and its fee (the total of its procedures).
Compare "completed, fee" with the dashboard's check (tools/results_check.py part 4).
"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))   # the program's files: one folder up from tools/
import os
import subprocess
import sys

CID = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else ""
PATS = [p for p in (sys.argv[2] if len(sys.argv) > 2 else "").split(",") if p.strip().isdigit()]


def arg(name, default):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv and sys.argv.index(name) + 1 < len(sys.argv) else default


SINCE = arg("--since", "2026-01-01")[:10]
SHOW = "--show" in sys.argv

if os.environ.get("PATCHECK_CHILD") != "1":
    if not CID or not PATS:
        print(__doc__); sys.exit(1)
    sys.path.insert(0, os.getcwd())
    import launcher
    launcher.load_encrypted_store(os.environ)   # the keys kept in the encrypted store, as the server loads them
    ids = list(dict.fromkeys(launcher.clinic_ids(os.environ) + [CID]))
    env = launcher.child_environment(CID, ids, os.environ, 0, "/tmp/patcheck_data")
    env["PATCHECK_CHILD"] = "1"
    env["PYTHONPATH"] = os.getcwd()
    sys.exit(subprocess.run([sys.executable, __file__] + sys.argv[1:], env=env).returncode)

from datetime import date, timedelta

import config
import envconfig
envconfig.apply()
import pms

DONE = {"Complete"}
GONE = {"Broken", "UnschedList"}


def completed(a):
    """Completed / checked out / arrived, the way the sync counts a visit."""
    if a.get("AptStatus") in DONE:
        return True
    vals = [str(v).strip().lower() for k, v in a.items() if str(k).lower() == "confirmed"]
    want = str(getattr(config, "TREATMENT_CONFIRMED_VALUE", "Arrived")).strip().lower()
    return want in vals


def appointments(c, pat, start, end):
    out, offset = [], 0
    while True:
        try:
            page = c.get_appointments(date_start=start, date_end=end, offset=offset, pat_num=int(pat))
        except TypeError:
            page = c.get_appointments(date_start=start, date_end=end, offset=offset)
        page = page if isinstance(page, list) else []
        out += [a for a in page if str(a.get("PatNum")) == str(pat)]
        if len(page) < 100:
            return out
        offset += 100


def main():
    c = pms.make_client()
    print(f"{CID} ({pms.capabilities().label}), visits from {SINCE}. Read-only.\n")
    end = (date.today() + timedelta(days=400)).isoformat()
    for pat in PATS:
        try:
            p = c.get_patient(int(pat)) or {}
            p = p[0] if isinstance(p, list) and p else p
        except Exception as e:
            print(f"patient {pat}: can't be read ({str(e)[:120]})\n")
            continue
        made = c.patient_created_at(int(pat)) if hasattr(c, "patient_created_at") else ""
        name = f"  {p.get('FName', '')} {p.get('LName', '')}" if SHOW else ""
        everything = sorted(appointments(c, pat, "2000-01-01", end), key=lambda a: str(a.get("AptDateTime")))
        first = next((str(a.get("AptDateTime"))[:10] for a in everything if completed(a)), "none")
        print(f"patient {pat}{name}")
        print(f"  created in the practice system: {str(made)[:10] or '?'}    first completed visit ever: {first}")
        total, n = 0.0, 0
        for a in everything:
            when = str(a.get("AptDateTime") or "")[:10]
            if when < SINCE:
                continue
            fee = sum(float(x.get("ProcFee") or 0) for x in c.get_procedures_for_appointment(a.get("AptNum")) or [])
            done = completed(a) and a.get("AptStatus") not in GONE
            if done:
                total, n = total + fee, n + 1
            print(f"  {when}  appointment {a.get('AptNum')}  {a.get('AptStatus')}"
                  f"{'  COMPLETED' if done else ''}  fee C${fee:,.2f}")
        print(f"  => completed from {SINCE}: {n} visit(s), C${total:,.2f}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())

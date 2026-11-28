"""READ-ONLY: which Oryx field tells the month a procedure was done? (for the clinic's total production). Render Shell:

    python tools/oryx_production_fields.py mississauga
    python tools/oryx_production_fields.py mississauga --since 2026-09-01

Reads Oryx's procedures report (every procedure CHANGED since a date; default: the 1st of last month) and prints:
  * every field name (and how many rows have it),
  * each status with its number of procedures and their total,
  * for EVERY field that holds dates: the completed procedures' count and total per month of that field.
The field whose months look like the clinic's real production per month is the one the production job will use.
Prints only field names, statuses, months, counts and amounts: no names, ids, codes or anything about a patient.
Nothing is changed.
"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))   # the program's files: one folder up from tools/
import os
import re
import subprocess
import sys
import time
from collections import Counter
from datetime import date, timedelta

CID = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else ""

if os.environ.get("OPF_CHILD") != "1":
    if not CID:
        print(__doc__); sys.exit(1)
    sys.path.insert(0, os.getcwd())
    import launcher
    launcher.load_encrypted_store(os.environ)   # the keys kept in the encrypted store, as the server loads them
    ids = list(dict.fromkeys(launcher.clinic_ids(os.environ) + [CID]))
    env = launcher.child_environment(CID, ids, os.environ, 0, "/tmp/opf_data")
    env["OPF_CHILD"] = "1"
    env["PYTHONPATH"] = os.getcwd()
    sys.exit(subprocess.run([sys.executable, __file__] + sys.argv[1:], env=env).returncode)

ISO = re.compile(r"^(\d{4})-(\d{2})-\d{2}")


def month_of(v):
    """"YYYY-MM" for a date Oryx sends ("2026-11-03", "2026-11-03T10:15:00" or {"year","month","day"}), else None."""
    if isinstance(v, dict) and {"year", "month"} <= set(v):
        try:
            y, m = int(v["year"]), int(v["month"])
            return f"{y:04d}-{m:02d}" if 1900 < y < 2200 and 1 <= m <= 12 else None
        except (TypeError, ValueError):
            return None
    if isinstance(v, str):
        hit = ISO.match(v.strip())
        if hit and 1 <= int(hit.group(2)) <= 12:
            return f"{hit.group(1)}-{hit.group(2)}"
    return None


def money(v):
    try:
        return float(str(v).replace(",", "").replace("$", "").strip() or 0)
    except ValueError:
        return 0.0


def done(status):
    """Completed or CompletedArchived: the procedure was done (the same rule as the card value, pms/oryx/client.py)."""
    return re.sub(r"[^a-z]", "", str(status or "").lower()) in ("completed", "completedarchived")


def walk(row, prefix=""):
    for k, v in row.items():
        key = f"{prefix}{k}"
        if isinstance(v, dict) and not ({"year", "month"} <= set(v)):
            yield from walk(v, key + ".")
        else:
            yield key, v


def summarize(rows):
    fields, statuses, months = Counter(), {}, {}
    completed = [0, 0.0]
    n = 0
    for r in rows:
        if not isinstance(r, dict):
            continue
        n += 1
        total = money(r.get("total"))
        st = str(r.get("status") or "(none)")
        c, t = statuses.get(st, (0, 0.0))
        statuses[st] = (c + 1, round(t + total, 2))
        ok = done(r.get("status"))
        if ok:
            completed[0] += 1
            completed[1] = round(completed[1] + total, 2)
        for k, v in walk(r):
            fields[k] += 1
            m = month_of(v)
            if m is None:
                continue
            per = months.setdefault(k, {})
            if ok:
                c, t = per.get(m, (0, 0.0))
                per[m] = (c + 1, round(t + total, 2))
    return {"rows": n, "fields": dict(fields), "statuses": statuses, "months": months,
            "completed": (completed[0], completed[1])}


def report(s):
    out = [f"Rows read: {s['rows']}",
           f"Completed procedures: {s['completed'][0]}, total ${s['completed'][1]:,.2f}",
           "", "Every field (how many rows have it):",
           "  " + ", ".join(f"{k} ({n})" for k, n in sorted(s["fields"].items())),
           "", "Statuses (procedures, total):"]
    for st, (c, t) in sorted(s["statuses"].items(), key=lambda x: -x[1][0]):
        out.append(f"  {st:28} {c:>7}   ${t:>14,.2f}")
    out.append("")
    out.append("Completed procedures per month, for each field that holds dates:")
    for k in sorted(s["months"]):
        out.append(f"  {k}")
        if not s["months"][k]:
            out.append("    (dates only on procedures that aren't completed)")
        for m, (c, t) in sorted(s["months"][k].items()):
            out.append(f"    {m}   {c:>7} procedures   ${t:>14,.2f}")
    return out


def main():
    import envconfig
    envconfig.apply()
    import pms
    from pms.oryx import client as oc
    since = sys.argv[sys.argv.index("--since") + 1] if "--since" in sys.argv else \
        (date.today().replace(day=1) - timedelta(days=1)).replace(day=1).isoformat()
    print(f'Clinic "{CID}"   {pms.capabilities().label}   procedures changed since {since}')
    od = pms.make_client()
    t0, rows, page = time.time(), [], 1
    while True:
        got = oc._rows(od._get(f"/api/dso/v2/report/procedures/{since}", {"json": "true", "page": page}))
        rows.extend(got)
        if len(got) < 100000 or page >= 20:
            break
        page += 1
    print(f"Read in {time.time() - t0:.1f} s ({page} page(s))\n")
    for line in report(summarize(rows)):
        print(line)
    print("\nNothing was changed.")


if __name__ == "__main__":
    main()

"""READ-ONLY: does Oryx's reporting API give PAYMENTS (money collected), or only production? Render Shell:

    python tools/oryx_payments_check.py mississauga
    python tools/oryx_payments_check.py mississauga --since 2026-10-01 --until 2026-10-31

1. The procedures report (the one the production job reads): every field name and how many rows have it, and for every
   field that looks like money (paid, payment, insurance, balance, adjustment, ...) how many completed procedures have
   a value in it and the total. A paid / insurance-paid field here would give payments per procedure.
2. Report addresses Oryx might have for payments / collections (payments, collections, transactions, ledger, ...),
   each asked once with GET for the date range: the answer code (200 = it exists), how many rows, their field names and
   the totals of the money-looking fields.
Prints only addresses, answer codes, field names, counts and totals: no names, ids, codes, notes or anything about a
patient (text values are never printed). Nothing is changed: every request is a GET.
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

if os.environ.get("OPC_CHILD") != "1":
    if not CID:
        print(__doc__); sys.exit(1)
    sys.path.insert(0, os.getcwd())
    import launcher
    launcher.load_encrypted_store(os.environ)   # the keys kept in the encrypted store, as the server loads them
    ids = list(dict.fromkeys(launcher.clinic_ids(os.environ) + [CID]))
    env = launcher.child_environment(CID, ids, os.environ, 0, "/tmp/opc_data")
    env["OPC_CHILD"] = "1"
    env["PYTHONPATH"] = os.getcwd()
    sys.exit(subprocess.run([sys.executable, __file__] + sys.argv[1:], env=env).returncode)

MONEY = re.compile(r"(pa(id|y)|payment|collect|insur|balance|adjust|write.?off|credit|refund|portion|amount|charge|fee|"
                   r"total|due|owed|receiv|deposit|copay|deduct|estimate)", re.I)
# {f} = from, {t} = until (YYYY-MM-DD). Guesses: Oryx doesn't publish its API, so each is simply asked.
CANDIDATES = [
    "/api/dso/v2/report/payments/{f}/{t}", "/api/dso/v1/report/payments/{f}/{t}", "/api/dso/v2/report/payments/{f}",
    "/api/dso/v2/report/patient-payments/{f}/{t}", "/api/dso/v2/report/insurance-payments/{f}/{t}",
    "/api/dso/v2/report/collections/{f}/{t}", "/api/dso/v1/report/collections/{f}/{t}",
    "/api/dso/v2/report/production-collection/{f}/{t}", "/api/dso/v2/report/transactions/{f}/{t}",
    "/api/dso/v2/report/ledger/{f}/{t}", "/api/dso/v2/report/deposits/{f}/{t}", "/api/dso/v2/report/receipts/{f}/{t}",
    "/api/dso/v2/report/adjustments/{f}/{t}", "/api/dso/v2/report/invoices/{f}/{t}", "/api/dso/v2/report/claims/{f}/{t}",
    "/api/dso/v2/report/day-sheet/{f}/{t}", "/api/dso/v2/report/daysheet/{f}/{t}",
]


def money(v):
    """A number Oryx sends as a number or as text ("1,234.50", "$80"); None when it isn't one."""
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).replace(",", "").replace("$", "").strip()
    return float(s) if re.fullmatch(r"-?\d+(\.\d+)?", s) else None


def done(status):
    return re.sub(r"[^a-z]", "", str(status or "").lower()) in ("completed", "completedarchived")


def walk(row, prefix=""):
    for k, v in row.items():
        key = f"{prefix}{k}"
        if isinstance(v, dict):
            yield from walk(v, key + ".")
        else:
            yield key, v


def summarize(rows, only_completed=False):
    """{rows, fields: {name: rows with it}, money: {name: (rows with a non-zero number, total)}} -- names and sums only."""
    fields, sums = Counter(), {}
    n = 0
    for r in rows:
        if not isinstance(r, dict):
            continue
        if only_completed and not done(r.get("status")):
            continue
        n += 1
        for k, v in walk(r):
            fields[k] += 1
            leaf = k.split(".")[-1]
            if MONEY.search(leaf) and not leaf.lower().endswith("id"):   # never sum ids (paymentId, ...)
                x = money(v)
                if x:
                    c, t = sums.get(k, (0, 0.0))
                    sums[k] = (c + 1, round(t + x, 2))
    return {"rows": n, "fields": dict(fields), "money": sums}


def lines(s, indent="  "):
    out = [f"{indent}Rows: {s['rows']}"]
    if s["fields"]:
        out.append(f"{indent}Fields (rows with it): " + ", ".join(f"{k} ({n})" for k, n in sorted(s["fields"].items())))
    if s["money"]:
        out.append(f"{indent}Money-looking fields (rows with a value, total):")
        for k, (c, t) in sorted(s["money"].items()):
            out.append(f"{indent}  {k:40} {c:>7}   ${t:>14,.2f}")
    elif s["rows"]:
        out.append(f"{indent}No money-looking field has a value.")
    return out


def main():
    import envconfig
    envconfig.apply()
    import requests
    import pms
    from pms.oryx import client as oc
    today = date.today()
    first_this = today.replace(day=1)
    since = sys.argv[sys.argv.index("--since") + 1] if "--since" in sys.argv else (first_this - timedelta(days=1)).replace(day=1).isoformat()
    until = sys.argv[sys.argv.index("--until") + 1] if "--until" in sys.argv else (first_this - timedelta(days=1)).isoformat()
    print(f'Clinic "{CID}"   {pms.capabilities().label}   from {since} to {until}\n')
    od = pms.make_client()

    print("1. The procedures report (procedures changed since " + since + ")")
    t0, rows, page = time.time(), [], 1
    while True:
        got = oc._rows(od._get(f"/api/dso/v2/report/procedures/{since}", {"json": "true", "page": page}))
        rows.extend(got)
        if len(got) < 100000 or page >= 20:
            break
        page += 1
    print(f"  read in {time.time() - t0:.1f} s")
    print("  All procedures:")
    for ln in lines(summarize(rows), "    "):
        print(ln)
    print("  Completed procedures only:")
    for ln in lines(summarize(rows, only_completed=True), "    "):
        print(ln)

    print("\n2. Report addresses that might hold payments (GET only)")
    found = []
    for path in CANDIDATES:
        p = path.format(f=since, t=until)
        try:
            data = od._get(p, {"json": "true"})
        except requests.HTTPError as e:
            code = getattr(getattr(e, "response", None), "status_code", "?")
            print(f"  {p:62} -> {code}")
            continue
        except Exception as e:
            print(f"  {p:62} -> failed ({e.__class__.__name__})")
            continue
        got = oc._rows(data)
        print(f"  {p:62} -> 200, {len(got)} row(s)")
        if got:
            found.append(p)
            for ln in lines(summarize(got), "      "):
                print(ln)
        time.sleep(0.3)
    print("\nAnswer: " + ("these addresses returned rows: " + ", ".join(found) if found else
                         "no payments report answered with rows. Check part 1 for a paid / insurance field on the procedures."))
    print("Nothing was changed.")


if __name__ == "__main__":
    main()

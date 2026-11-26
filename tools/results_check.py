"""Check the dashboard's Results numbers for one clinic, by recounting them a second, separate way.
Read-only: changes nothing in GHL, Oryx / Open Dental or the sync's files.

    python tools/results_check.py mississauga 2026-10-01
    python tools/results_check.py mississauga 2026-10-01 --csv     # also writes every counted visit to a CSV (team only)

It prints:
  1. Totals and months, counted again here: they should match the Results screen.
  2. How the sync's files are spread over time (to see whether a month is low because nothing was recorded then).
  3. How many leads came before the start date (they are not counted).
  4. The biggest wins and visits: check a few of these by hand in GHL and in Oryx.
  5. Things that look odd (visits with no fee, visits dated in the future, wins with no date).
The CSV has contact IDs and patient numbers (no names) and stays in /var/data: never put it in git or chat.
"""
import csv
import json
import os
import sys
from collections import Counter, defaultdict
from datetime import date

DATA_ROOT = os.environ.get("DATA_ROOT", "/var/data")


def load(cid, name):
    p = os.path.join(DATA_ROOT, cid, name)
    try:
        with open(p) as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def day(v):
    s = str(v or "")[:10]
    try:
        return date.fromisoformat(s).isoformat()
    except ValueError:
        return ""


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if len(args) != 2:
        print(__doc__)
        return 1
    cid, start = args[0], day(args[1])
    if not start:
        print("The start date must look like 2026-10-01")
        return 1
    today = date.today().isoformat()
    contacts, apts = load(cid, "contact_map.json"), load(cid, "apt_map.json")
    lead_days = load(cid, "win_dates.json")
    all_wins = {}
    for k, v in contacts.items():
        if isinstance(v, dict) and v.get("status") == "new":
            lead = day((lead_days.get(k) or {}).get("lead"))
            if lead and (not day(v.get("since")) or lead < day(v.get("since"))):
                v = dict(v, since=lead)
            made = day((lead_days.get(k) or {}).get("patient_created"))
            if made and day(v.get("since")) and made < day(v.get("since")):
                v = dict(v, lead_first=True)
            all_wins[k] = v
    earlier = {k for k, v in all_wins.items() if day(v.get("since")) and day(v.get("since")) < start}
    wins = {k: v for k, v in all_wins.items() if k not in earlier}
    print(f"\n{cid}: {len(contacts)} contacts in the sync's list, {len(all_wins)} marked as marketing wins, "
          f"{len(earlier)} of them leads from before {start} (not counted), {len(wins)} counted. "
          f"{len(apts)} appointments recorded. Today {today}.\n")

    # 1. recount
    months = defaultdict(lambda: {"wins": 0, "already": 0, "visits": 0, "value": 0.0})
    counted, no_date, odd = [], [], []
    per_win = defaultdict(float)
    for k, c in wins.items():
        since = day(c.get("since"))
        if not since:
            no_date.append(k)
            continue
        months[since[:7]]["wins"] += 1
        months[since[:7]]["already"] += 1 if c.get("lead_first") else 0
    for aid, e in apts.items():
        if not isinstance(e, dict) or e.get("contact_id") not in wins:
            continue
        when = day(e.get("datetime"))
        c = wins[e["contact_id"]]
        frm = max(day(c.get("since")), start)
        reason = None
        if not e.get("arrived"):
            reason = "not completed"
        elif e.get("cancelled"):
            reason = "cancelled"
        elif e.get("count_value") is False:
            reason = "marked not to count"
        elif when and when < frm:
            reason = "before the lead / start"
        if reason:
            continue
        fee = float(e.get("fee") or 0)
        if not when:
            odd.append(f"appointment {aid}: completed but no date (C${fee:,.2f})")
            continue
        if when > today:
            odd.append(f"appointment {aid}: completed but dated in the future ({when})")
        if fee == 0:
            odd.append(f"appointment {aid}: completed visit with C$0 fee ({when}, contact {e['contact_id']})")
        months[when[:7]]["visits"] += 1
        months[when[:7]]["value"] += fee
        per_win[e["contact_id"]] += fee
        counted.append({"appointment": aid, "contact_id": e["contact_id"], "pat_num": c.get("pat_num"),
                        "lead_since": day(c.get("since")), "counted_from": frm, "visit_date": when, "fee": fee})

    print("1. RECOUNT (compare with the Results screen)")
    print(f"   {'Month':<9}{'Wins':>6}{'Already patients':>18}{'Visits':>8}{'Value':>14}")
    tw = tv = 0
    for m in sorted(months, reverse=True):
        r = months[m]
        tw += r["wins"]
        tv += r["value"]
        print(f"   {m:<9}{r['wins']:>6}{r['already']:>18}{r['visits']:>8}{'C$' + format(r['value'], ',.2f'):>14}")
    if no_date:
        print(f"   {'No date':<9}{len(no_date):>6}")
    tw += len(no_date)
    print(f"   {'Total':<9}{tw:>6}{'':>18}{len(counted):>8}{'C$' + format(tv, ',.2f'):>14}\n")

    print("2. WHAT THE SYNC'S FILES HOLD, BY MONTH (all patients, not only wins)")
    linked = Counter(day(v.get("since"))[:7] for v in contacts.values() if isinstance(v, dict) and day(v.get("since")))
    apt_m = Counter(day(e.get("datetime"))[:7] for e in apts.values() if isinstance(e, dict) and day(e.get("datetime")))
    done_m = Counter(day(e.get("datetime"))[:7] for e in apts.values()
                     if isinstance(e, dict) and e.get("arrived") and day(e.get("datetime")))
    for m in sorted(set(linked) | set(apt_m))[-8:]:
        print(f"   {m}: {linked[m]:>5} contacts linked   {apt_m[m]:>5} appointments recorded   {done_m[m]:>5} completed")
    first_apt = min((day(e.get('datetime')) for e in apts.values() if isinstance(e, dict) and day(e.get('datetime'))), default="none")
    print(f"   Earliest appointment the sync recorded: {first_apt}\n")

    print(f"3. LEADS FROM BEFORE {start}, NOT COUNTED: {len(earlier)}  (dates from the sync, else win_dates.json)")
    print()

    print("4. TO CHECK BY HAND: the 10 wins with the most value (open each in GHL and in Oryx)")
    for k, v in sorted(per_win.items(), key=lambda x: -x[1])[:10]:
        n = sum(1 for r in counted if r["contact_id"] == k)
        print(f"   contact {k}  pat {wins[k].get('pat_num')}  lead {day(wins[k].get('since')) or '?'}  "
              f"{n} visit(s)  C${v:,.2f}")
    print(f"   Wins with no counted visit yet: {sum(1 for k in wins if k not in per_win)}\n")

    print(f"5. LOOKS ODD: {len(odd) + len(no_date)}")
    for line in odd[:15]:
        print("   " + line)
    if no_date:
        print(f"   {len(no_date)} win(s) with no date: {', '.join(no_date[:5])}")
    if not odd and not no_date:
        print("   nothing")

    if "--csv" in sys.argv:
        out = os.path.join(DATA_ROOT, cid, f"results_check_{today}.csv")
        with open(out, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(counted[0]) if counted else ["appointment"])
            w.writeheader()
            w.writerows(sorted(counted, key=lambda r: r["visit_date"]))
        print(f"\nEvery counted visit: {out}  (team only, never in git or chat)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

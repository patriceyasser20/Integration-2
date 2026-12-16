"""The clinic's total production per month, for the dashboard (saved in production.json in the clinic's folder).

Runs inside each clinic's server, in the background:
  at start-up     when production.json is missing or more than a day old
  every night     at NIGHT_HOUR (clinic time), before the pipeline count (3) and the win dates (4)

The rule (checked against Oryx's own Production Report, Nov 28 2026): every procedure whose status is Completed or
CompletedArchived, in the month of its completedDate, adding up its total (procedure charge + lab fee). The value
shown is exactly what the practice system's reporting API gives. Every month from the 1st of the integration's start
month (INTEGRATION_START; without it, the last 6 months) is counted again each run, so later edits are picked up.

Open Dental: one read-only query adds up the same thing (completed procedures, fee x units, by procedure date; the
"Production" column of Open Dental's Production and Income report). Oryx: its procedures report, added up here.
A practice system whose client can do neither is skipped. It only READS the practice system and only writes production.json. A failure is one log line and never stops the sync;
the last saved numbers stay. The log never shows amounts.
"""
import json
import os
import re
import threading
import time
from datetime import date, datetime, timedelta

import config

FILE = "production.json"
VERSION = 2             # 2: production per day as well (date ranges on the Numbers page); 1 had months only
NIGHT_HOUR = 2
FRESH_HOURS = 24
DEFAULT_MONTHS = 6
CHECK_EVERY = 600


def log(msg):
    print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}", flush=True)


def now_local():
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo(getattr(config, "GHL_TIMEZONE", "") or os.environ.get("GHL_TIMEZONE")
                                     or "America/Toronto")).replace(tzinfo=None)   # (Dec 16) the clinic's own zone first
    except Exception:
        return datetime.now()


def _day(v):
    """A date the practice system sends ({"year","month","day"} or "YYYY-MM-DD...") as "YYYY-MM-DD", else None."""
    try:
        if isinstance(v, dict):
            return date(int(v["year"]), int(v["month"]), int(v["day"])).isoformat()
        if isinstance(v, str) and re.match(r"^\d{4}-\d{2}-\d{2}", v.strip()):
            return date.fromisoformat(v.strip()[:10]).isoformat()
    except (KeyError, TypeError, ValueError):
        pass
    return None


def _money(v):
    try:
        return float(str(v).replace(",", "").replace("$", "").strip() or 0)
    except ValueError:
        return 0.0


def _done(status):
    return re.sub(r"[^a-z]", "", str(status or "").lower()) in ("completed", "completedarchived")


def _months(first, last):
    """"YYYY-MM" from the month of `first` to the month of `last` (both "YYYY-MM-DD")."""
    y, m = int(first[:4]), int(first[5:7])
    out = []
    while (y, m) <= (int(last[:4]), int(last[5:7])):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def since_date(start, today):
    """The 1st of the integration's start month; without a (valid) start date, of the month 5 months before today's."""
    d = _day(str(start or "").strip())
    if d:
        return d[:8] + "01"
    y, m = int(today[:4]), int(today[5:7]) - (DEFAULT_MONTHS - 1)
    while m < 1:
        y, m = y - 1, m + 12
    return f"{y:04d}-{m:02d}-01"


def day_totals(rows, since, today):
    """Oryx: {"YYYY-MM-DD": {"count", "total"}} of the completed procedures, by their completedDate, from `since` to
    `today` (only days with something done)."""
    out = {}
    for r in rows:
        if not isinstance(r, dict) or not _done(r.get("status")):
            continue
        d = _day(r.get("completedDate"))
        if not d or not since <= d <= today:
            continue
        v = out.setdefault(d, {"count": 0, "total": 0.0})
        v["count"] += 1
        v["total"] = round(v["total"] + _money(r.get("total")), 2)
    return out


def months_of(days, since, today):
    """The days added up per month, every month from `since` to today's month listed (empty ones at 0)."""
    out = {k: {"count": 0, "total": 0.0} for k in _months(since, today)}
    for d, v in days.items():
        if d[:7] in out:
            out[d[:7]]["count"] += int(v.get("count") or 0)
            out[d[:7]]["total"] = round(out[d[:7]]["total"] + float(v.get("total") or 0), 2)
    return out


def month_totals(rows, since, today):
    """{"YYYY-MM": {"count", "total"}} for every month from `since` to today's month (empty months at 0)."""
    return months_of(day_totals(rows, since, today), since, today)


def in_range(by_day, since, today):
    """Days the practice system already added up, keeping only `since` to `today`."""
    out = {}
    for k, v in (by_day or {}).items():
        if isinstance(v, dict) and _day(k) == k and since <= k <= today:
            out[k] = {"count": int(v.get("count") or 0), "total": round(float(v.get("total") or 0), 2)}
    return out


def load():
    try:
        with open(FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def due(state, now, startup):
    """Start-up: when there are no numbers or they're over a day old. Otherwise: once a night at NIGHT_HOUR."""
    try:
        updated = datetime.fromisoformat(str(state.get("updated") or ""))
    except ValueError:
        updated = None
    if startup:
        return updated is None or now - updated > timedelta(hours=FRESH_HOURS) or state.get("version") != VERSION
    return now.hour == NIGHT_HOUR and (updated is None or updated.date() != now.date())


def run_once(client, start, now):
    """Reads the procedures, saves production.json. Returns the number of months saved, or None (nothing saved)."""
    by_day = getattr(client, "production_by_day", None)              # Open Dental: one read-only query
    read = getattr(client, "procedures_changed_since", None)          # Oryx: the procedures report
    if by_day is None and read is None:
        return None
    today = now.strftime("%Y-%m-%d")
    since = since_date(start, today)
    try:
        got = by_day(since) if by_day else read(since)
    except Exception as e:
        log(f"Production: couldn't read the procedures ({str(e)[:150]}); the last numbers stay. Trying again later.")
        return None
    if not got:
        log("Production: the practice system returned no procedures; the last numbers stay.")
        return None
    days = in_range(got, since, today) if by_day else day_totals(got, since, today)
    months = months_of(days, since, today)
    data = {"version": VERSION, "updated": now.strftime("%Y-%m-%dT%H:%M:%S"), "since": since,
            "source": "practice system reporting API: completed procedures by completed date (charge + lab fee)",
            "days": days, "months": months}
    tmp = FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=1)
    os.replace(tmp, FILE)
    log(f"Production: {len(months)} month(s) saved from {since} ({sum(v['count'] for v in months.values())} "
        f"completed procedures counted).")
    return len(months)


def start():
    """Background thread: counts at start-up if needed, then checks every 10 minutes whether the night count is due."""
    def loop():
        startup = True
        while True:
            try:
                now = now_local()
                if due(load(), now, startup):
                    import pms
                    run_once(pms.make_client(), getattr(config, "INTEGRATION_START", ""), now)
            except Exception as e:
                log(f"Production: {str(e)[:150]}")
            startup = False
            time.sleep(CHECK_EVERY)
    t = threading.Thread(target=loop, name="production", daemon=True)
    t.start()
    return t

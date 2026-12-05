"""Read-only report feed for Profound's agency dashboard (clients.profoundmarketing.com): one clinic's production,
marketing results, appointment counts and patient value by acquisition month (cohorts.json) as JSON, so the clinic's reporting page there can show them next to its
ads and leads. Counts and amounts only: no patient names, contact ids, phone numbers or emails.

    GET /dashboard/feed/<clinic>        header  Authorization: Bearer <key>

The key is the clinic's own <ID>__REPORT_FEED_KEY (e.g. MISSISSAUGA__REPORT_FEED_KEY), else the shared REPORT_FEED_KEY
(both Render environment variables, at least 24 characters). Neither set: the feed is off and answers 404, so a clinic
only has a feed when someone turned it on for it. A wrong key answers 403.
It only READS what the sync and production_job.py already saved (the same numbers as the Overview page).
"""
import hmac
import os
import re
from datetime import datetime, timezone

from . import clinics

MIN_KEY = 24


def _key(cid):
    prefix = re.sub(r"[^A-Z0-9]", "_", cid.upper()) + "__"      # the same prefix the launcher uses
    return os.environ.get(prefix + "REPORT_FEED_KEY") or os.environ.get("REPORT_FEED_KEY") or ""


def allowed(cid, authorization):
    """None: the feed is off for this clinic (no key set). True / False: the caller's key matches / doesn't."""
    key = _key(cid)
    if len(key) < MIN_KEY:
        return None
    got = authorization[7:].strip() if str(authorization or "").startswith("Bearer ") else ""
    return hmac.compare_digest(got.encode(), key.encode())


def payload(cid, today=None):
    c = clinics.info(cid)
    start = clinics.setting(c, "INTEGRATION_START")
    out = {"clinic": cid, "name": c.get("name"), "system": c.get("system_key"),
           "integration_start": start if isinstance(start, str) else None,
           "value_mode": c.get("value_mode", "fees"),
           "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "production": None, "results": None, "appointments": None}
    if c.get("system_key") == "ghl_only":        # no practice system: nothing synced to report
        return out
    p = clinics.production(cid)
    if p:
        months = {}
        for day, v in p["days"].items():
            m = months.setdefault(day[:7], {"count": 0, "total": 0.0})
            m["count"] += v["count"]
            m["total"] = round(m["total"] + v["total"], 2)
        out["production"] = {"updated": p.get("updated"), "days": p["days"], "months": dict(sorted(months.items()))}
    r = clinics.results(cid, out["value_mode"], today=today, start=start)
    out["results"] = {k: r.get(k) for k in ("months", "total_wins", "total_value", "per_win", "undated_wins",
                                             "undated_value", "start_set")}
    out["results"]["months"] = [{k: m.get(k) for k in ("month", "wins", "lead_first", "value", "visits")}
                                for m in (r.get("months") or [])]
    co = clinics.load_json(cid, "cohorts.json")          # cohort_job.py: patient value by acquisition month (no ids)
    if co.get("months"):
        out["cohorts"] = {k: co.get(k) for k in ("updated", "since", "basis", "months", "cohorts")}
    a = clinics.appointments(cid, today=today)
    out["appointments"] = {"weeks": [{k: w.get(k) for k in ("week", "to", "total", "came", "noshow", "cancelled", "by",
                                                             "future")} for w in a.get("weeks", [])],
                           "totals": a.get("totals")}
    return out

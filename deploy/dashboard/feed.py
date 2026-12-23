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
    out["wins"] = wins_breakdown(cid, out["value_mode"], start, today)
    a = clinics.appointments(cid, today=today)
    out["appointments"] = {"weeks": [{k: w.get(k) for k in ("week", "to", "total", "came", "noshow", "cancelled", "by",
                                                             "future")} for w in a.get("weeks", [])],
                           "totals": a.get("totals")}
    return out


def wins_breakdown(cid, value_mode="fees", start=None, today=None):
    """The marketing wins (the Results' "new patients from marketing") of each month, broken down: by where the lead
    came from (the contact's source in GHL, grouped as on the Appointments tab, and its first-click channel from GHL's
    attribution: sources.channel_of), whether they were already a patient,
    and how far they got (came in / booked / missed / no appointment yet), with the fees of the visits completed
    since the lead. Counts and amounts only: no names or contact ids."""
    from . import sources as src
    today = (today or clinics.clinic_today(cid)).isoformat() if not isinstance(today, str) else today
    wins, _days, _values, _contacts = clinics._marketing(cid, value_mode, start)
    saved = src.load(cid)
    known, chans = (saved.get("sources") or {}), (saved.get("channels") or {})
    start_day = str(start or "")[:10]
    by_contact = {}
    for e in clinics._load(cid, "apt_map.json").values():
        if isinstance(e, dict) and e.get("contact_id") in wins:
            by_contact.setdefault(e["contact_id"], []).append(e)
    months = {}
    for k, v in wins.items():
        since = str(v.get("since") or "")[:10]
        frm = max(since, start_day) if (since or start_day) else ""
        row = months.setdefault(since[:7] or "undated", {"wins": 0, "lead_first": 0, "came": 0, "booked": 0, "missed": 0,
                                                         "no_appointment": 0, "value": 0.0, "by_source": {}, "by_channel": {},
                                                         "raw": {}})
        raw = str(known.get(k, "") or "").strip()
        cat = src.category(raw)
        grp = row["by_source"].setdefault(cat, {"wins": 0, "lead_first": 0, "came": 0, "value": 0.0})
        chg = row["by_channel"].setdefault(chans.get(k) or src.NOT_TRACKED, {"wins": 0, "lead_first": 0, "came": 0, "value": 0.0})
        es = by_contact.get(k, [])
        when = lambda e: str(e.get("datetime") or e.get("ghl_dt") or "")[:10]
        came = [e for e in es if e.get("arrived") and not e.get("cancelled") and e.get("count_value") is not False
                and (not frm or when(e) >= frm)]
        fee = 0.0
        if value_mode != "payments":
            fee = sum(float(e.get("counted_fee") if e.get("counted_fee") is not None else e.get("fee") or 0) for e in came)
        if came:
            state = "came"
        elif any(not e.get("cancelled") and not e.get("noshow") and not e.get("arrived") and when(e) >= today for e in es):
            state = "booked"
        elif es:
            state = "missed"
        else:
            state = "no_appointment"
        row["wins"] += 1
        row[state] += 1
        row["value"] += fee
        for g in (grp, chg):
            g["wins"] += 1
            g["value"] += fee
            if state == "came":
                g["came"] += 1
            if v.get("lead_first"):
                g["lead_first"] += 1
        if v.get("lead_first"):
            row["lead_first"] += 1
        label = raw or "Not recorded"
        row["raw"][label] = row["raw"].get(label, 0) + 1
    for row in months.values():
        row["value"] = round(row["value"], 2)
        for key in ("by_source", "by_channel"):
            for g in row[key].values():
                g["value"] = round(g["value"], 2)
            row[key] = dict(sorted(row[key].items(), key=lambda kv: -kv[1]["wins"]))
        row["raw"] = sorted(row["raw"].items(), key=lambda kv: -kv[1])[:12]
    return {"months": dict(sorted(months.items()))}


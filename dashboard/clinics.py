"""What the dashboard knows about each clinic. It only READS what the sync already saves on the disk
(<DATA_ROOT>/<clinic>/contact_map.json, apt_map.json, ...) and each clinic's settings (through probe.py, run in that
clinic's environment). It never calls Open Dental, Oryx or GHL.
"""
import json
import os
import subprocess
import sys
import threading
import time
from collections import defaultdict
from datetime import date, datetime, timedelta

import clinic_time
import problem_help
from .store import DATA_ROOT

SYSTEMS = {"oryx": "Oryx", "opendental": "Open Dental", "ghl_only": "Booking-only"}   # ghl_only: no practice system
PROBE_TTL = 300          # seconds a clinic's settings are cached
PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # the program folder (config.py, pms/, ...)
_cache, _cache_lock = {}, threading.Lock()

# ── which clinics exist, and their settings ──────────────────────────────────────────────────────────────────────


def clinic_ids():
    """The clinics this server runs (the same list the launcher uses). DASHBOARD_CLINICS overrides it (tests)."""
    if os.environ.get("DASHBOARD_CLINICS"):
        return [c.strip() for c in os.environ["DASHBOARD_CLINICS"].split(",") if c.strip()]
    try:
        import launcher
        return list(launcher.clinic_ids(os.environ))
    except Exception:
        return [c.strip() for c in os.environ.get("CLINICS", "").split(",") if c.strip()]


def _probe(cid):
    """The clinic's system and settings, read by probe.py in that clinic's own environment."""
    try:
        import launcher
        ids = list(dict.fromkeys(launcher.clinic_ids(os.environ) + [cid]))
        env = launcher.child_environment(cid, ids, os.environ, 0, "/tmp/dashboard_probe")
    except Exception as e:
        return {"error": f"couldn't build the clinic's environment: {e}"}
    env["PYTHONPATH"] = PROJECT
    try:
        r = subprocess.run([sys.executable, "-m", "dashboard.probe"], env=env, cwd=PROJECT,
                           capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:
        return {"error": "reading the clinic's settings took too long"}
    lines = [ln for ln in (r.stdout or "").splitlines() if ln.startswith("{")]
    if not lines:
        return {"error": f"couldn't read the clinic's settings (exit {r.returncode})"}
    try:
        return json.loads(lines[-1])
    except ValueError:
        return {"error": "the clinic's settings came back unreadable"}


PROBE = _probe           # tests replace this


def info(cid, fresh=False):
    with _cache_lock:
        hit = _cache.get(cid)
        if hit and not fresh and time.time() - hit[0] < PROBE_TTL:
            return hit[1]
    data = PROBE(cid) or {}
    data.setdefault("system_key", "unknown")
    data.setdefault("system", SYSTEMS.get(data["system_key"], "Unknown"))
    data.setdefault("settings", {})
    data["id"] = cid
    data["name"] = cid.replace("_", " ").replace("-", " ").title()
    named = setting(data, "CLINIC_NAME")       # e.g. MISSISSAUGA__CFG_CLINIC_NAME = Mississauga Smiles Dentistry
    if isinstance(named, str) and named.strip():
        data["name"] = named.strip()[:80]
    try:                                       # a clinic added from the dashboard has its own name
        import clinic_registry
        e = clinic_registry.get(cid) if clinic_registry.available() else None
        if e and e.get("name"):
            data["name"] = e["name"]
    except Exception:
        pass
    with _cache_lock:
        _cache[cid] = (time.time(), data)
    return data


def all_clinics():
    return [info(c) for c in clinic_ids()]


def by_system(key):
    return [c for c in all_clinics() if c["system_key"] == key]


# ── the sync's files ─────────────────────────────────────────────────────────────────────────────────────────────


def data_dir(cid):
    return os.path.join(DATA_ROOT, cid)


def _load(cid, name):
    try:
        with open(os.path.join(data_dir(cid), name)) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _month(v):
    s = str(v or "")[:7]
    return s if len(s) == 7 and s[4] == "-" and s[:4].isdigit() and s[5:].isdigit() else ""


def _months_between(first, last):
    y, m = int(first[:4]), int(first[5:])
    out = []
    while (y, m) <= (int(last[:4]), int(last[5:])) and len(out) < 60:
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def bookings(cid):
    """A booking-only clinic's online bookings (bookings.json, written by booking_card.record): {"rows": upcoming
    soonest first, then past latest first}. Each: when ("2026-12-08T14:00"), type, name, form, at (when it was
    booked) and status: "cancelled" (cancelled in GHL), "upcoming" or "complete" (its time has passed)."""
    try:
        with open(os.path.join(data_dir(cid), "bookings.json")) as f:
            rows = json.load(f)
    except (OSError, ValueError):
        rows = []
    rows = [dict(r) for r in rows if isinstance(r, dict) and isinstance(r.get("when"), str)] if isinstance(rows, list) else []
    now = clinic_now(cid).strftime("%Y-%m-%dT%H:%M")
    coming = sorted((r for r in rows if r["when"] >= now), key=lambda r: r["when"])
    past = sorted((r for r in rows if r["when"] < now), key=lambda r: r["when"], reverse=True)
    for r in coming + past:
        r["status"] = "cancelled" if r.get("status") == "cancelled" else ("upcoming" if r["when"] >= now else "complete")
    return {"rows": coming + past}


def load_json(cid, name):
    """A small JSON file from the clinic's folder ({} if missing)."""
    v = _load(cid, name)
    return v if isinstance(v, dict) else {}


def clinic_now(cid=None):
    """The clinic's time now, by its own time zone (Dec 23: the server is on UTC, where Toronto's evening is already
    tomorrow). Without a clinic, or when its settings can't be read: the zone the clinics share."""
    name = ""
    try:
        name = str(setting(info(cid), "GHL_TIMEZONE") or "").strip('" ') if cid else ""
        return clinic_time.now(name or clinic_time.shared())
    except Exception:
        return clinic_time.now(clinic_time.DEFAULT)


def clinic_today(cid=None):
    return clinic_now(cid).date()


def setting(c, name):
    """A clinic's (non-secret) setting value, or None."""
    v = (c.get("settings") or {}).get(name) or {}
    return None if v.get("secret") else v.get("value")


def takes_codes(c):
    """An Oryx clinic's services have procedure codes only once bookings go into Oryx (ORYX_WRITES, Dec 31)."""
    return c.get("system_key") == "oryx" and setting(c, "ORYX_WRITES") == "test"


def _day(v):
    s = str(v or "")[:10]
    try:
        return date.fromisoformat(s).isoformat()
    except ValueError:
        return ""


def nice_max(v):
    """A round top for a chart axis: 1, 2, 2.5 or 5 times a power of ten, at least v."""
    import math
    if v <= 0:
        return 1.0
    e = 10 ** math.floor(math.log10(v))
    for m in (1, 2, 2.5, 5, 10):
        if m * e >= v:
            return m * e
    return 10 * e


def value_chart(months, minimum=6):
    """The "Treatment value by month" chart: at least `minimum` months (earlier ones shown as zero, marked as before
    the integration started), y-axis steps, and each bar's height in percent."""
    from . import ui
    bars = [dict(m, pre=False) for m in months]
    first = months[0]["month"] if months else clinic_today().strftime("%Y-%m")
    y, mo = int(first[:4]), int(first[5:7])
    while len(bars) < minimum:
        mo -= 1
        if mo == 0:
            y, mo = y - 1, 12
        m = f"{y:04d}-{mo:02d}"
        bars.insert(0, {"month": m, "value": 0.0, "wins": 0, "pre": True,
                        "label": datetime.strptime(m, "%Y-%m").strftime("%b %Y")})
    top = nice_max(max([b["value"] for b in bars] + [0]))
    for b in bars:
        b["h"] = round(b["value"] / top * 100, 2) if top else 0
        b["short"] = b["label"][:3] + (" '" + b["label"][-2:] if b["label"][:3] == "Jan" else "")
    ticks = [{"pct": round(i * 25, 1), "label": ui.short_money(top * i / 4).replace(".0K", "K").replace(".0M", "M")}
             for i in range(4, -1, -1)]
    return {"bars": bars, "ticks": ticks}


def _marketing(cid, value_mode="fees", start=None):
    """The marketing wins and their treatment value, each with its day (the counting rules of results(), below).
    Returns (wins, win_days, values, contacts): win_days = [day or "" per win]; values = [(day or "", amount, visit)]
    where visit is True for a completed visit (fees mode) and False for a payment (payments mode)."""
    contacts = _load(cid, "contact_map.json")
    apts = _load(cid, "apt_map.json")
    lead_days = _load(cid, "win_dates.json")
    start_day = _day(start)
    wins = {}
    for k, v in contacts.items():
        if not isinstance(v, dict) or v.get("status") != "new":
            continue
        lead = _day((lead_days.get(k) or {}).get("lead"))
        if lead and (not _day(v.get("since")) or lead < _day(v.get("since"))):
            v = dict(v, since=lead)     # the lead came in before the sync linked them: the GHL lead date counts
        made = _day((lead_days.get(k) or {}).get("patient_created"))
        if made and _day(v.get("since")) and made < _day(v.get("since")) and not v.get("lead_first"):
            v = dict(v, lead_first=True)    # the patient was created before the lead: already a patient
        if start_day and _day(v.get("since")) and _day(v.get("since")) < start_day:
            continue            # a lead from before the integration started: not counted
        wins[k] = v

    def from_day(c):
        """The first day this win's visits count: the lead's day, never before the integration started."""
        return max(_day(c.get("since")), start_day) if (_day(c.get("since")) or start_day) else ""
    win_days = [_day(c.get("since")) or "" for c in wins.values()]
    values = []
    if value_mode == "payments":
        for c in wins.values():
            dates = c.get("payment_dates") or {}
            for pay, amt in (c.get("counted_payments") or {}).items():
                if start_day and _day(dates.get(pay)) and _day(dates.get(pay)) < start_day:
                    continue
                values.append((_day(dates.get(pay)) or "", float(amt or 0), False))
    else:
        for e in apts.values():
            if not isinstance(e, dict) or e.get("cancelled") or not e.get("arrived"):
                continue
            if e.get("contact_id") not in wins or e.get("count_value") is False:
                continue
            when = str(e.get("datetime") or e.get("ghl_dt") or "")[:10]
            since = from_day(wins[e["contact_id"]])
            if since and when and when < since:
                continue        # before the lead (or before the integration started): not the win's
            fee = float(e.get("counted_fee") if e.get("counted_fee") is not None else e.get("fee") or 0)
            values.append((_day(when) or "", fee, True))
    return wins, win_days, values, contacts


def results(cid, value_mode="fees", today=None, start=None):
    """Marketing wins and their treatment value, by month, since the integration started.

    Marketing win: a contact the sync marked "new" - a GHL lead (form, call, ad) who became a patient, including a lead
    who was already a patient when they came in (the sync's lead-first rule). Its month is the day the sync linked
    them ("since").
    Treatment value: fees mode (default) - the fees of the visits the patient COMPLETED (arrived) after that, by the
    visit's month; payments mode (Open Dental clinics set to payments) - what they paid after that, by payment month.
    Existing patients (came to the clinic directly) are never counted.
    start: the day the clinic's integration went live (its INTEGRATION_START setting). Only leads that came in on or
    after it count (Patrice, Nov 15: leads from before the integration aren't shown at all, nor their value). A win's
    date is its GHL lead date from win_dates.json (win_dates.py) when that is earlier than the day the sync linked it. Without the setting,
    the start is guessed from the sync's files (and can be too early)."""
    today = today or clinic_today(cid)
    start_day = _day(start)
    wins, _days, values, contacts = _marketing(cid, value_mode, start)
    by_m = defaultdict(lambda: {"wins": 0, "lead_first": 0, "value": 0.0, "visits": 0})
    undated_wins = 0
    for c in wins.values():
        m = _month(c.get("since"))
        if not m:
            undated_wins += 1
            continue
        by_m[m]["wins"] += 1
        if c.get("lead_first"):
            by_m[m]["lead_first"] += 1
    undated_value = 0.0
    for day, amount, visit in values:
        m = _month(day)
        if m:
            by_m[m]["value"] += amount
            if visit:
                by_m[m]["visits"] += 1
        else:
            undated_value += amount
    now_m = f"{today.year:04d}-{today.month:02d}"
    # the months run from the integration's start: the INTEGRATION_START setting, else a guess from the files
    if start_day:
        start = start_day[:7]
    else:
        start = min([m for m in (_month(v.get("since")) for v in contacts.values() if isinstance(v, dict)) if m]
                    + list(by_m), default="")
    months = []
    if start:
        for m in _months_between(start, max(list(by_m) + [now_m])):
            row = by_m.get(m) or {"wins": 0, "lead_first": 0, "value": 0.0, "visits": 0}
            months.append(dict(row, month=m, value=round(row["value"], 2),
                               label=datetime.strptime(m, "%Y-%m").strftime("%b %Y")))
    total_value = round(sum(r["value"] for r in months) + undated_value, 2)
    total_wins = len(wins)
    return {
        "months": months,
        "total_wins": total_wins,
        "total_value": total_value,
        "per_win": round(total_value / total_wins, 2) if total_wins else 0.0,
        "undated_wins": undated_wins,
        "undated_value": round(undated_value, 2),
        "started": months[0]["label"] if months else None,
        "start_set": bool(start_day),
        "value_mode": value_mode,
        "max_value": max([r["value"] for r in months] or [0]),
        "chart": value_chart(months),
    }


def production(cid):
    """The clinic's production as production_job.py saved it (production.json): {"updated", "days"} with days
    {"YYYY-MM-DD": {"count", "total"}}, or None (no file, a broken one, or an older one with months only)."""
    d = _load(cid, "production.json")
    days = d.get("days")
    if not isinstance(days, dict):
        return None
    out = {}
    for k, v in days.items():
        if _day(k) == k and isinstance(v, dict):
            try:
                out[k] = {"count": int(v.get("count") or 0), "total": round(float(v.get("total") or 0), 2)}
            except (TypeError, ValueError):
                continue
    return {"updated": d.get("updated"), "days": out}


RANGES = [("all", "Since the start"), ("this_month", "This month"), ("last_month", "Last month"),
          ("last_3_months", "Last 3 months"), ("this_year", "This year"), ("custom", "From / To")]
GROUPS = [("day", "By day"), ("week", "By week"), ("month", "By month")]
MAX_DAY_ROWS = 92          # longer day-by-day lists are shown by week


def _month_start(d, back=0):
    y, m = d.year, d.month - back
    while m < 1:
        y, m = y - 1, m + 12
    return date(y, m, 1)


def date_range(choice, frm, to, start, today=None):
    """(from, to, choice) for the Numbers page. A ready-made choice gives its own dates; dates typed in (different
    from the choice's own) win and make it "custom"; unreadable ones fall back to "all" (since the start)."""
    today = today or clinic_today()
    first = _day(start) or _month_start(today, 5).isoformat()
    first = first[:8] + "01"
    presets = {
        "all": (first, today.isoformat()),
        "this_month": (_month_start(today).isoformat(), today.isoformat()),
        "last_month": (_month_start(today, 1).isoformat(), (_month_start(today) - timedelta(days=1)).isoformat()),
        "last_3_months": (_month_start(today, 2).isoformat(), today.isoformat()),
        "this_year": (date(today.year, 1, 1).isoformat(), today.isoformat()),
    }
    f, t = _day(frm), _day(to)
    if f and t and (choice == "custom" or (f, t) != presets.get(choice)):
        f, t = sorted((f, t))
        return f, min(t, today.isoformat()), "custom"
    if choice in presets:
        return presets[choice] + (choice,)
    return presets["all"] + ("all",)


def _bucket(day, group):
    """(key, label) of the row a day belongs to: the day, its week (from Monday) or its month."""
    d = date.fromisoformat(day)
    if group == "day":
        return day, d.strftime("%a %b ") + str(d.day)
    if group == "week":
        mon = d - timedelta(days=d.weekday())
        return mon.isoformat(), "Week of " + mon.strftime("%b ") + str(mon.day)
    return day[:7], d.strftime("%b %Y")


def numbers(cid, value_mode="fees", start=None, frm=None, to=None, group="month"):
    """The clinic's Numbers for a date range (from/to, "YYYY-MM-DD", both included), in rows by day, week or month:
    production (production.json, per day) next to what came from marketing (the counting of results()). The marketing
    investment isn't known yet, so investment and ROI are None. Production is None when it isn't known (no
    production.json, or an older one without days) -- never shown as $0."""
    group = group if group in dict(GROUPS) else "month"
    f, t = _day(frm), _day(to)
    if not f or not t:
        f, t, _choice = date_range("all", "", "", start, clinic_today(cid))
    if group == "day" and (date.fromisoformat(t) - date.fromisoformat(f)).days >= MAX_DAY_ROWS:
        group = "week"
    p = production(cid)
    wins, win_days, values, _contacts = _marketing(cid, value_mode, start)
    rows = {}
    d = date.fromisoformat(f)
    while d.isoformat() <= t:
        k, label = _bucket(d.isoformat(), group)
        rows.setdefault(k, {"key": k, "label": label, "production": 0.0 if p else None, "procedures": 0 if p else None,
                            "wins": 0, "marketing": 0.0, "investment": None, "roi": None})
        d += timedelta(days=1)
    if p:
        for day, v in p["days"].items():
            if f <= day <= t:
                r = rows[_bucket(day, group)[0]]
                r["production"] = round(r["production"] + v["total"], 2)
                r["procedures"] += v["count"]
    for day in win_days:
        if day and f <= day <= t:
            rows[_bucket(day, group)[0]]["wins"] += 1
    for day, amount, _visit in values:
        if day and f <= day <= t:
            r = rows[_bucket(day, group)[0]]
            r["marketing"] = round(r["marketing"] + amount, 2)
    out = list(rows.values())
    return {"rows": out, "from": f, "to": t, "group": group,
            "production": round(sum(r["production"] for r in out), 2) if p else None,
            "procedures": sum(r["procedures"] for r in out) if p else None,
            "marketing": round(sum(r["marketing"] for r in out), 2), "wins": sum(r["wins"] for r in out),
            "investment": None, "roi": None, "production_updated": p["updated"] if p else None}


def appointments(cid, today=None, back_weeks=12, ahead_weeks=4):
    """Per week (Monday to Sunday, by the appointment's own date): the appointments the sync linked, by where the
    patient came from (their GHL contact's source: phone call, Facebook, Google, ...), plus came in, no-shows and
    cancelled. Counts only, from the sync's apt_map.json and the sources read from GHL (sources.py): no names."""
    from datetime import timedelta
    from . import sources as src
    today = today or clinic_today(cid)
    monday = today - timedelta(days=today.weekday())
    weeks = [(monday + timedelta(weeks=i)) for i in range(-back_weeks + 1, ahead_weeks + 1)]
    known = (src.load(cid).get("sources") or {})
    rows = {w.isoformat(): {"week": w.isoformat(), "to": (w + timedelta(days=6)).isoformat(), "total": 0,
                            "by": defaultdict(int), "came": 0, "noshow": 0, "cancelled": 0, "future": w > today}
            for w in weeks}
    raws = defaultdict(int)
    for e in _load(cid, "apt_map.json").values():
        if not isinstance(e, dict):
            continue
        d = _day(e.get("datetime") or e.get("ghl_dt"))
        if not d:
            continue
        dd = date.fromisoformat(d)
        r = rows.get((dd - timedelta(days=dd.weekday())).isoformat())
        if r is None:
            continue
        raw = known.get(e.get("contact_id"), "") if e.get("contact_id") else ""
        r["total"] += 1
        r["by"][src.category(raw)] += 1
        if not r["future"]:
            raws[(src.category(raw), raw or "-")] += 1
        if e.get("cancelled"):
            r["cancelled"] += 1
        elif e.get("noshow"):
            r["noshow"] += 1
        elif e.get("arrived"):
            r["came"] += 1
    out = [dict(rows[w.isoformat()], by=dict(rows[w.isoformat()]["by"])) for w in weeks]
    past = [r for r in out if not r["future"]]
    by_total = defaultdict(int)
    for r in past:
        for k, n in r["by"].items():
            by_total[k] += n
    cats = sorted({k for r in out for k in r["by"]}, key=src.rank)
    return {"weeks": out, "cats": cats, "by_total": dict(by_total),
            "totals": {k: sum(r[k] for r in past) for k in ("total", "came", "noshow", "cancelled")},
            "peak": max([r["total"] for r in out] + [1]), "this_week": monday.isoformat(),
            "raw": sorted(((c, s, n) for (c, s), n in raws.items()), key=lambda x: (src.rank(x[0]), -x[2])),
            "sources": {k: v for k, v in src.load(cid).items() if k != "sources"}}


def local_time(ts):
    """A file time in the clinics' time zone (the server itself runs in UTC). DASHBOARD_TIMEZONE, else GHL_TIMEZONE,
    else America/Toronto."""
    try:
        from zoneinfo import ZoneInfo
        tz = ZoneInfo(os.environ.get("DASHBOARD_TIMEZONE") or os.environ.get("GHL_TIMEZONE") or "America/Toronto")
        return datetime.fromtimestamp(ts, tz).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


def open_leads(cid):
    """The OPEN cards in the lead columns of the GHL pipeline: every column BEFORE Appointment Booked, from the sync's
    latest daily pipeline count (what the GHL board shows, for every clinic, events or not). None when there's no
    count yet or the clinic's Appointment Booked column isn't known."""
    d = _load(cid, "pipeline_daily.json")
    days = d.get("days") or {}
    order = [s["id"] for s in d.get("stages") or [] if s.get("id")]
    booked = setting(info(cid), "GHL_STAGE_ID_NEW_APPOINTMENT")
    if booked not in order:                                   # not set: the column named "Appointment Booked"
        booked = next((s["id"] for s in d.get("stages") or [] if "appointment booked" in str(s.get("name", "")).lower()), None)
    if not days or not order or booked not in order:
        return None
    snap = days[max(days)]
    return sum(int((snap.get(sid) or {}).get("open", 0) or 0) for sid in order[:order.index(booked)])


def ghl_patients(cid, scan=None):
    """(Dec 6) Every patient with a GHL contact, once: linked by the sync (contact_map.json, apt_map.json), made by the
    one-time contacts import (oryx_contacts_done.json: patient -> contact id, or "created") or found in GHL by the
    contacts scan. The same patients as the Contacts screen counts. A set of patient numbers (as text)."""
    pats = set()
    for v in _load(cid, "contact_map.json").values():
        if isinstance(v, dict) and v.get("pat_num") not in (None, ""):
            pats.add(str(v["pat_num"]))
    for e in _load(cid, "apt_map.json").values():
        if isinstance(e, dict) and e.get("contact_id") and e.get("pat_num") not in (None, ""):
            pats.add(str(e["pat_num"]))
    for pat, contact_id in _load(cid, "oryx_contacts_done.json").items():
        if contact_id:
            pats.add(str(pat))
    if scan is None:
        try:
            from . import contacts_scan
            scan = contacts_scan.load(cid)
        except Exception:
            scan = {}
    for pat, contact_id in ((scan or {}).get("ghl") or {}).items():
        if contact_id:
            pats.add(str(pat))
    return pats


def overview(cid, start=None):
    """Counts and freshness from the sync's files (no patient details).
    (Dec 6) contacts = patients in GHL (ghl_patients); new = the marketing wins as Results counts them (since the
    integration started: `start`); existing = patients in GHL who aren't marketing wins."""
    contacts = _load(cid, "contact_map.json")
    apts = _load(cid, "apt_map.json")
    st = defaultdict(int)
    for v in contacts.values():
        if isinstance(v, dict):
            st[v.get("status") or "linked"] += 1
    patients = ghl_patients(cid)
    wins_ever = {str(v["pat_num"]) for v in contacts.values()
                 if isinstance(v, dict) and v.get("status") == "new" and v.get("pat_num") not in (None, "")}
    last = 0.0
    for name in ("contact_map.json", "apt_map.json", "sync_state.json", "heartbeat.json"):
        try:
            last = max(last, os.path.getmtime(os.path.join(data_dir(cid), name)))
        except OSError:
            pass
    hb = _load(cid, "heartbeat.json")
    beat = hb.get("at")
    health, health_label, health_note = "unknown", "No signal", "No heartbeat yet: the sync hasn't reported in."
    if hb.get("setup"):
        import clinic_registry
        health, health_label, health_note = (
            ("red", "Stopped", "Stopped from the dashboard: press Start on its Setup page to turn it on again.")
            if clinic_registry.stopped(cid) else
            ("unknown", "Setting up", "Not started yet: finish its Setup page."))
    elif isinstance(beat, (int, float)):
        age = time.time() - beat
        if age < 10 * 60:
            health, health_label, health_note = "green", "Running", "The sync reported in the last 10 minutes."
        elif age < 60 * 60:
            health, health_label, health_note = "amber", "Delayed", f"No sign of life for {int(age // 60)} min."
        else:
            health, health_label, health_note = "red", "Stopped", f"No sign of life for {int(age // 3600)} h."
    agent = agent_status(cid, hb)
    if agent and agent["route"] != "cloud" and not agent["online"] and health == "green":
        health, health_label = "amber", "Computer offline"
        health_note = (offline_reason(cid, agent) + " "
                       + ("Open Dental's online service is used meanwhile."
                          if agent["route"] == "agent_then_cloud" else
                          "Online bookings still go through and are added to Open Dental when it's back.")
                       + " See the clinic's Clinic computer tab.")
    done = resolved(cid)                 # the same open problems the Problems tab lists (not the ones marked resolved)
    probs = [e for k, e in _load(cid, "problems.json").items()
             if isinstance(e, dict) and not (k in done and done[k] == e.get("last"))]
    day_ago = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - 86400))
    failing = sum(1 for e in probs if e.get("kind") == "failed" and str(e.get("last") or "") >= day_ago)
    if failing and health == "green":
        health, health_label = "amber", "Errors"
        health_note = f"Running, but {failing} change(s) failed in the last 24 h: see Problems."
    auth = _load(cid, "ghl_auth.json")          # which GHL sign-in the sync uses (ghl_auth.py)
    if auth.get("wanted") == "app" and auth.get("using") != "app" and health in ("green", "amber"):
        why = str(auth.get("error") or "not started yet")[:150]
        health, health_label = "amber", "GHL sign-in"
        health_note = ((f"The GHL app connection isn't working ({why}) and there's no private token: the sync can't "
                        f"reach GHL." if auth.get("using") == "none" else
                        f"The GHL app connection isn't working ({why}); the sync uses the older private token "
                        f"meanwhile.") + " Connect GHL again on the clinic's Settings tab.")
    return {
        "contacts": len(patients),
        "leads": open_leads(cid),
        "new": len(_marketing(cid, "fees", start)[0]),
        "existing": len(patients - wins_ever),
        "appointments": sum(1 for e in apts.values() if isinstance(e, dict) and not e.get("cancelled")),
        "last_change": local_time(last) if last else None,
        "health": health,
        "health_label": health_label,
        "health_note": health_note,
        "last_ts": last or None,
        "problems": len(probs),
        "failing": failing,
        "waiting": hb.get("queued") if isinstance(beat, (int, float)) else None,
        "has_data": os.path.isdir(data_dir(cid)),
        "agent": agent,
    }


AGENT_OFFLINE_SECONDS = 180      # the agent asks for work every ~20 s: 3 minutes without it is offline


def agent_status(cid, hb=None):
    """The clinic's Profound Agent from its heartbeat (Dec 15): {"route", "online", "last_seen", "version",
    "computer"}, or None when the clinic has no agent token. last_seen: a time.time() value or None (never seen)."""
    hb = _load(cid, "heartbeat.json") if hb is None else hb
    a = hb.get("agent") if isinstance(hb, dict) else None
    if not isinstance(a, dict):
        return None
    seen = a.get("last_seen") if isinstance(a.get("last_seen"), (int, float)) else None
    beat_fresh = isinstance(hb.get("at"), (int, float)) and time.time() - hb["at"] < 10 * 60
    return {"route": a.get("route") or "cloud", "last_seen": seen, "version": a.get("version") or "",
            "computer": a.get("computer") or "",
            "computers": [r for r in a.get("computers") or [] if isinstance(r, dict)] if isinstance(a.get("computers"), list) else [],
            "online": bool(seen and beat_fresh and time.time() - seen < AGENT_OFFLINE_SECONDS),
            "health": a.get("health") if isinstance(a.get("health"), dict) else (_load(cid, "agent_health.json") or None)}


# ── Dec 20: what happened to the clinic's computer, in plain words ──────────────────────────────────────────────────
def _clock(ts):
    """'6:04 PM', or 'Dec 18, 6:04 PM' when it isn't today (clinic time)."""
    try:
        from zoneinfo import ZoneInfo
        tz = ZoneInfo(os.environ.get("DASHBOARD_TIMEZONE") or os.environ.get("GHL_TIMEZONE") or "America/Toronto")
        t, today = datetime.fromtimestamp(ts, tz), datetime.now(tz).date()
    except Exception:
        t, today = datetime.fromtimestamp(ts), datetime.now().date()
    hm = t.strftime("%I:%M %p").lstrip("0")
    return hm if t.date() == today else f"{t.strftime('%b')} {t.day}, {hm}"


def _took(a, b):
    """'25 min', '3 h 10 min', '2 days': how long something lasted."""
    s = max(0, int(b - a))
    if s < 3600:
        return f"{max(1, s // 60)} min"
    if s < 48 * 3600:
        h, m = s // 3600, (s % 3600) // 60
        return f"{h} h" + (f" {m} min" if m and h < 10 else "")
    return f"{s // 86400} days"


# kind -> (what happened, how it reads: good / quiet / warn / bad)
_EVENT = {"installed": ("Installed", "good"), "updated": ("Updated to the newest program", "good"),
          "shutdown": ("Shut down properly", "quiet"), "program_stopped": ("The program restarted", "quiet"),
          "asleep": ("The computer was asleep", "quiet"), "no_internet": ("No internet", "warn"),
          "restart_unclean": ("Restarted without a proper shutdown", "warn"),
          "power_lost": ("Lost power or crashed", "bad"), "program_crashed": ("The program stopped by itself", "bad"),
          "stopping": ("Shutting down", "quiet")}


def _event(e):
    """One line of the computer's history: {"at", "time", "title", "detail", "tone"}, or None."""
    k = e.get("kind")
    if k not in _EVENT:
        return None
    title, tone = _EVENT[k]
    a, b = e.get("from"), e.get("to")
    start = a if isinstance(a, (int, float)) else (e.get("at") or 0)
    detail = ""
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        back = {"shutdown": "Back on", "program_stopped": "Running again", "asleep": "Awake",
                "no_internet": "Back online", "power_lost": "Back on", "restart_unclean": "Back on",
                "program_crashed": "Running again"}.get(k, "Back")
        detail = f"{back} at {_clock(b)}, after {_took(a, b)}."
        if k == "program_stopped":
            detail = f"For an update, or someone stopped it. {detail}"
        elif k in ("power_lost", "restart_unclean"):
            detail = f"About this time, with no proper shutdown. {detail}"
    return {"at": e.get("at") or start, "time": _clock(start), "title": title, "detail": detail, "tone": tone}


def agent_events(cid, n=12):
    """The computer's history, newest first. 'Shutting down' is left out once the start after it says how it went."""
    try:
        with open(os.path.join(data_dir(cid), "agent_events.json")) as f:
            items = json.load(f)
    except (OSError, ValueError):
        return []
    items = [e for e in items if isinstance(e, dict)] if isinstance(items, list) else []
    out = []
    several = len({e.get("computer") for e in items if e.get("computer")}) > 1      # an Oryx clinic: which one it was
    for i, e in enumerate(items):
        later = [x for x in items[i + 1:] if not several or x.get("computer") == e.get("computer")]
        if e.get("kind") == "stopping" and any(x.get("kind") != "stopping" for x in later):
            continue
        row = _event(e)
        if row and several and e.get("computer"):
            row["detail"] = f"{e['computer']}. {row['detail']}".strip()
        if row:
            out.append(row)
    return sorted(out, key=lambda x: -x["at"])[:n]


def offline_reason(cid, st):
    """Why the clinic's computer isn't connected, in plain words: it said goodbye (shut down properly) or not."""
    try:
        with open(os.path.join(data_dir(cid), "agent_events.json")) as f:
            items = json.load(f)
    except (OSError, ValueError):
        items = []
    last = items[-1] if isinstance(items, list) and items and isinstance(items[-1], dict) else {}
    seen = (st or {}).get("last_seen")
    if last.get("kind") == "stopping" and isinstance(last.get("at"), (int, float)) and (
            not seen or last["at"] >= seen - 120):
        return f"Shut down properly at {_clock(last['at'])} (the clinic is probably closed)."
    if seen:
        return (f"Not heard from since {_clock(seen)}, without a proper shutdown: it may have lost power or its "
                f"internet, or be asleep.")
    return "Not connected yet."


OPENDENTAL_STATE = {"ready": ("ok", "Working"), "starting": ("warn", "Getting ready"),
                    "database": ("warn", "Waiting for Open Dental's data"), "update": ("warn", "Open Dental is being updated"),
                    "signin": ("bad", "Open Dental's sign-in needs attention"), "start": ("bad", "Open Dental doesn't open")}


#             tone, on its tile, at the top of the page (only when somebody has to know)
ORYX_STATE = {"in": ("ok", "Working", ""),
              "starting": ("warn", "Getting ready", ""),
              "out": ("warn", "Signing in again", ""),
              "box": ("bad", "Needs a sign-in", "Somebody at the clinic has to sign in to Oryx: in the small box at the bottom right of that "
                                                "computer's screen. Until then Oryx isn't read."),
              "nobody": ("warn", "Nobody is signed in to Windows", "The computer is on, but nobody is signed in to Windows there. Oryx is read "
                                                                    "again as soon as somebody signs in."),
              "runtime": ("bad", "A part of Windows is missing", "That computer doesn't have Microsoft Edge WebView2, which the program needs to "
                                                                 "open Oryx. It's free from Microsoft (Evergreen WebView2 Runtime)."),
              "off": ("bad", "Not running", "The hidden Oryx window doesn't stay open on that computer. Restart the computer; if it still says "
                                            "this after 10 minutes, tell Profound's developer.")}


def computers(st, ago):
    """An Oryx clinic's computers, [{"name", "tone", "text"}]: one is in charge, the others stand by."""
    rows = (st or {}).get("computers") or []
    out = []
    for r in rows:
        tone, label = ORYX_STATE.get(r.get("oryx"), ("warn", "Getting ready"))[:2]
        fresh = r.get("on") and (st or {}).get("online")
        if not fresh:
            tone, label = "off", f"Off or not connected. Last contact {ago(r.get('last_seen'))}"
        elif tone == "ok":
            label = "In charge: Oryx is read here" if r.get("charge") else "Ready, takes over when needed"
        elif r.get("charge"):
            label = f"In charge. {label}"
        out.append({"name": r.get("name") or "A computer", "tone": tone, "text": label, "charge": bool(r.get("charge") and fresh)})
    return out


def oryx_note(st):
    """What somebody has to do about Oryx on the clinic's computer, or ""."""
    return ORYX_STATE.get(((st or {}).get("health") or {}).get("oryx"), ("", "", ""))[2] if (st or {}).get("online") else ""


def agent_checks(st):
    """The computer's checks in plain words: [(what, ok, text)]."""
    h = (st or {}).get("health") or {}
    if not h:
        return []
    rows = []
    own = OPENDENTAL_STATE.get(h.get("opendental"))      # Dec 22: Open Dental itself does the writes on this computer
    if own:
        rows.append(("Open Dental's connection", own[0] == "ok", own[1]))
    db = h.get("database")
    if db in ("ok", "failed"):
        rows.append(("Reading Open Dental's data", db == "ok", "Working" if db == "ok" else "Not working"))
    gb, pct = h.get("disk_free_gb"), h.get("disk_free_pct")
    if isinstance(gb, (int, float)):
        low = gb < 2 or (isinstance(pct, (int, float)) and pct < 5)
        rows.append(("Disk space", not low, f"{gb:g} GB free" + (" (almost full)" if low else "")))
    mem = h.get("memory_free_pct")
    if isinstance(mem, (int, float)):
        rows.append(("Memory", mem >= 10, f"{mem:.0f}% free"))
    if h.get("restart_pending") is not None:
        rows.append(("Windows restart waiting", not h["restart_pending"], "Yes" if h["restart_pending"] else "No"))
    off = h.get("clock_off")
    if isinstance(off, (int, float)):
        rows.append(("Clock", abs(off) < 300, "Right" if abs(off) < 120 else f"{abs(off) / 60:.0f} minutes off"))
    return rows


def contacts(cid, scan, names=False):
    """The Contacts screen: the sync's own contact list (counts) and, from the last scan, active patients in GHL or
    not and families sharing a phone / email. Names only when `names`.

    "In GHL" = linked by the sync (contact_map.json, apt_map.json), made / named by the one-time contacts import
    (oryx_contacts_done.json: patient -> contact id, or "created"), or found in GHL by the scan itself ("ghl"). A family that shares a phone AND an email (or
    whose members chain together through them) is ONE card."""
    cmap = _load(cid, "contact_map.json")
    st = defaultdict(int)
    by_pat = {}
    for contact_id, v in cmap.items():
        if isinstance(v, dict):
            st[v.get("status") or "linked"] += 1
            if v.get("pat_num") not in (None, ""):
                by_pat.setdefault(str(v["pat_num"]), contact_id)
    for e in _load(cid, "apt_map.json").values():                 # an appointment linked to a contact counts too
        if isinstance(e, dict) and e.get("contact_id") and e.get("pat_num") not in (None, ""):
            by_pat.setdefault(str(e["pat_num"]), e["contact_id"])
    imported = _load(cid, "oryx_contacts_done.json")
    for pat, contact_id in imported.items():                      # the one-time contacts import
        if contact_id:
            by_pat.setdefault(str(pat), str(contact_id))
    for pat, contact_id in (scan.get("ghl") or {}).items():       # the scan's own look in GHL (phone / email / name)
        if contact_id:
            by_pat.setdefault(str(pat), str(contact_id))
    holder_of = {}                                                 # contact id -> patient
    for pat, contact_id in by_pat.items():
        holder_of.setdefault(contact_id, pat)
    out = {"total": sum(st.values()), "leads": st.get("lead", 0), "new": st.get("new", 0),
           "existing": st.get("existing", 0), "scanned": "active" in scan,
           "imported": sum(1 for v in imported.values() if v),
           "ghl_total": scan.get("ghl_total"),                     # every contact in the sub-account (last scan)
           "open_leads": open_leads(cid),                          # open cards before Appointment Booked
           "patients_in_ghl": len({p for p in by_pat} | {str(p) for p in (scan.get("ghl") or {})})}
    if not out["scanned"]:
        return out
    active = [str(p) for p in scan.get("active") or []]
    no_details = {str(p.get("pat")) for p in scan.get("patients") or []}
    out["active"] = len(active)
    out["in_ghl"] = sum(1 for p in active if p in by_pat)
    out["not_in_ghl"] = out["active"] - out["in_ghl"]
    out["no_details"] = sum(1 for p in active if p in no_details and p not in by_pat)

    # one card per family: shared phones / emails whose members overlap are joined
    parent = {}

    def find(x):
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    raw = [f for f in scan.get("families") or [] if f.get("members")]
    for f in raw:
        pats = [str(m.get("pat")) for m in f["members"]]
        for q in pats[1:]:
            parent[find(q)] = find(pats[0])
    cards = {}
    for f in raw:
        root = find(str(f["members"][0].get("pat")))
        card = cards.setdefault(root, {"shared": [], "people": {}})
        card["shared"].append(f)
        for m in f["members"]:
            card["people"].setdefault(str(m.get("pat")), m)
    fams = []
    for card in cards.values():
        holds = defaultdict(list)                                  # patient -> the masked phone / email they hold
        notes = []
        for f in card["shared"]:
            holder = f.get("holder")
            hp = holder_of.get(holder) if holder else None
            if hp in card["people"]:
                if f.get("kind") not in holds[hp]:
                    holds[hp].append(f.get("kind"))
            elif holder:
                notes.append(f"The GHL contact with {f.get('mask')} isn't linked to any of these patients "
                             f"(a lead, or someone the sync hasn't matched yet).")
            elif holder == "":
                notes.append(f"No GHL contact has {f.get('mask')} yet: it's in the practice system but on none of "
                             f"these patients' GHL contacts.")
        members = []
        for pat, m in sorted(card["people"].items(), key=lambda kv: (kv[0] not in holds, kv[0] not in by_pat,
                                                                        int(kv[0]) if kv[0].isdigit() else 0)):
            if pat in holds:
                state = "holds the " + " and the ".join(sorted(holds[pat], key=lambda x: x != "phone"))
            elif pat in by_pat:
                state = "in GHL, on a contact of their own"
            else:
                state = "not in GHL yet"
            members.append({"pat": pat, "state": state, "in_ghl": pat in by_pat, "holds": pat in holds,
                            "name": f"{m.get('first', '')} {(m.get('last') or '')[:1]}.".strip() if names else ""})
        n_in = sum(1 for m in members if m["in_ghl"])
        fams.append({"label": " · ".join(f.get("mask") for f in card["shared"]), "members": members,
                     "in_ghl": n_in, "notes": notes, "all_in": n_in == len(members)})
    fams.sort(key=lambda f: (f["in_ghl"] == len(f["members"]), -len(f["members"]), f["label"]))
    out["families"] = fams
    loc = scan.get("location") or ""
    if scan.get("dups") is not None:
        out["dups"] = [{"name": f"{d.get('first', '')} {d.get('last', '')}".strip() if names else "",
                        "created": d.get("created", ""),
                        "url": f"https://app.gohighlevel.com/v2/location/{loc}/contacts/detail/{d.get('id')}" if loc else ""}
                       for d in scan["dups"]]
    out["dup_records"] = scan.get("dup_records", 0)
    out["family_patients"] = sum(len(f["members"]) for f in fams)
    out["family_all_in"] = sum(1 for f in fams if f["in_ghl"] == len(f["members"]))
    return out


# ── Pipeline and Problems (files the sync writes: snapshots.py, problems.py) ─────────────────────────────────────

def _day_sum(d, days, today):
    from datetime import timedelta
    keys = {(today - timedelta(days=i)).isoformat() for i in range(days)}
    return {k: v for k, v in d.items() if k in keys}


PIPELINE_STATUSES = {"all": "All cards", "open": "Open", "won": "Won", "lost": "Lost", "abandoned": "Abandoned"}


CARD_STATUSES = ("open", "won", "lost", "abandoned")


def _pick_statuses(status):
    """"open,won" -> ["open", "won"] (in the usual order); nothing, "all", unknown words or all four -> []."""
    picked = {s.strip().lower() for s in str(status or "").split(",")} & set(CARD_STATUSES)
    return [] if len(picked) == len(CARD_STATUSES) else [s for s in CARD_STATUSES if s in picked]


def pipeline(cid, today=None, status="all", hide_empty=False):
    """Cards per column on the latest count, and how many moved INTO / OUT OF each column in the last 7 / 30 days.
    status: one or more GHL statuses, comma separated ("open,won"): only those cards in the Cards and Value columns.
    "all" (or nothing) = every card."""
    picked = _pick_statuses(status)
    status = ",".join(picked) or "all"
    d = _load(cid, "pipeline_daily.json")
    days = d.get("days") or {}
    if not days:
        return {"ready": False}
    latest = max(days)
    today = today or date.fromisoformat(latest)
    names = {s["id"]: s["name"] for s in d.get("stages") or []}
    order = [s["id"] for s in d.get("stages") or []]
    snap = days[latest]
    moved_in = {7: defaultdict(int), 30: defaultdict(int)}
    moved_out = {7: defaultdict(int), 30: defaultdict(int)}
    for n in (7, 30):
        for _day, mv in _day_sum(d.get("moves") or {}, n, today).items():
            for k, cnt in (mv or {}).items():
                a, _, b = k.partition(">")
                moved_in[n][b] += cnt
                moved_out[n][a] += cnt
    rows = []
    for sid in order + [s for s in snap if s not in order]:
        c = snap.get(sid) or {}
        if not picked:
            n_cards, val = c.get("cards", 0), c.get("value", 0.0)
        else:
            n_cards = sum(c.get(s, 0) for s in picked)
            # a column with no card of that status has nothing to add (C$0); only a column that HAS such cards but
            # comes from an older count without values by status is unknown
            vals = [0.0 if c.get(f"value_{s}") is None and (not c.get("cards") or (s in c and not c[s]))
                    else c.get(f"value_{s}") for s in picked]
            val = None if any(v is None for v in vals) else round(sum(vals), 2)   # None: an older count without it
        if hide_empty and not n_cards:
            continue
        rows.append({"name": names.get(sid, "Not in the pipeline any more" if sid != "?" else "No column"),
                     "cards": n_cards, "value": val, "all_cards": c.get("cards", 0), "open": c.get("open", 0),
                     "won": c.get("won", 0), "lost": c.get("lost", 0), "abandoned": c.get("abandoned", 0),
                     "in7": moved_in[7].get(sid, 0), "out7": moved_out[7].get(sid, 0),
                     "in30": moved_in[30].get(sid, 0), "out30": moved_out[30].get(sid, 0)})
    new = d.get("new") or {}
    first = min(days)
    taken = (d.get("taken") or {}).get(latest) or {}
    return {"ready": True, "day": latest, "first": first, "rows": rows, "at": taken.get("at"),
            "ghl_total": taken.get("ghl_total"), "read": taken.get("cards"),
            "status": status, "picked": picked, "hide_empty": hide_empty, "statuses": PIPELINE_STATUSES,
            "label": " + ".join(PIPELINE_STATUSES[s] for s in picked) if picked else "All cards",
            "chips": _chips(picked, hide_empty),
            "value_known": all(r["value"] is not None for r in rows),
            "total": sum(r["cards"] for r in rows), "value": round(sum(r["value"] or 0 for r in rows), 2),
            "new7": sum(_day_sum(new, 7, today).values()), "new30": sum(_day_sum(new, 30, today).values()),
            "moves7": sum(r["in7"] for r in rows), "moves30": sum(r["in30"] for r in rows),
            "tracked_days": len(days)}


def _chips(picked, hide_empty):
    """The Show: buttons. Each status button adds itself to the selection or takes itself out; All cards clears it."""
    hide = "&hide=1" if hide_empty else ""
    out = [{"label": PIPELINE_STATUSES["all"], "on": not picked, "href": "?status=all" + hide}]
    for s in CARD_STATUSES:
        nxt = [x for x in picked if x != s] if s in picked else [x for x in CARD_STATUSES if x in picked or x == s]
        out.append({"label": PIPELINE_STATUSES[s], "on": s in picked,
                    "href": "?status=" + (",".join(_pick_statuses(",".join(nxt))) or "all") + hide})
    return out


PROBLEM_KINDS = {"no_details": "Missing phone & email",      # the counts above the list; each problem has its own words (problem_help.py)
                 "refused_detail": "Invalid phone/email",
                 "failed": "Changes not copied",
                 "waiting": "Online booking waiting",
                 "waited_taken": "Online booking cancelled",
                 "double_booked": "Two at one time",
                 "move_stuck": "Move not finished"}
PROBLEM_SEVERITY = {"failed": "red", "refused_detail": "amber", "no_details": "amber", "waiting": "amber",
                    "waited_taken": "red", "move_stuck": "red", "double_booked": "amber"}


def _resolved_file():
    from . import store
    return os.path.join(store.dash_dir(), "problems_resolved.json")


def resolved(cid):
    try:
        with open(_resolved_file()) as f:
            return (json.load(f) or {}).get(cid) or {}
    except (OSError, ValueError):
        return {}


def mark_resolved(cid, key, last):
    """Hides one problem from the Problems tab until it happens again (the sync's own file is never changed: when
    the sync records it again, its "last seen" changes and it shows again)."""
    try:
        with open(_resolved_file()) as f:
            data = json.load(f) or {}
    except (OSError, ValueError):
        data = {}
    data.setdefault(cid, {})[key] = last
    tmp = _resolved_file() + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f)
    os.replace(tmp, _resolved_file())


def _computer_now(cid):
    """What keeps the clinic's computer from taking changes right now, for the waiting ones: {"off": why} or
    {"opendental": state}; {} when it's fine or the clinic has none."""
    try:
        st = agent_status(cid)
        if not st or st["route"] == "cloud":
            return {}
        if not st["online"]:
            return {"off": offline_reason(cid, st)}
        own = (st.get("health") or {}).get("opendental")
        return {"opendental": own} if own else {}
    except Exception:
        return {}


def problems(cid, names=False):
    """The sync's open problems, newest first. Patient names only when names=True (the caller checks the role)."""
    rows = []
    done = resolved(cid)
    contact_of = {}
    for contact_id, v in _load(cid, "contact_map.json").items():
        if isinstance(v, dict) and v.get("pat_num") not in (None, ""):
            contact_of.setdefault(str(v["pat_num"]), contact_id)
    for pat, contact_id in _load(cid, "oryx_contacts_done.json").items():
        if contact_id and contact_id != "created":
            contact_of.setdefault(str(pat), str(contact_id))
    c = info(cid)
    loc, pms = setting(c, "GHL_LOCATION_ID"), c.get("system") if c.get("system_key") in ("opendental", "oryx") else ""
    now, computer = clinic_now(cid).strftime("%Y-%m-%d %H:%M"), _computer_now(cid)
    for key, e in _load(cid, "problems.json").items():
        if not isinstance(e, dict) or (key in done and done[key] == e.get("last")):
            continue
        p = e.get("patient") or {}
        about = e.get("about") if isinstance(e.get("about"), dict) else {}
        contact = about.get("contact") or (contact_of.get(str(p.get("pat_num"))) if p.get("pat_num") not in (None, "") else None)
        h = problem_help.explain(e, pms=pms or "the practice system", now=now, computer=computer)
        raw = str(e.get("text") or "") + "".join(f" ({about[k]})" for k in ("said", "reason") if about.get(k))
        rows.append({"key": key, "kind": e.get("kind", ""), "first": e.get("first", ""),
                     "text": raw if names else problem_help.hide_names(raw, p.get("name")),
                     "title": h["title"], "what": h["what"], "why": h["why"], "todo": h["todo"], "who": h["who"],
                     "who_label": problem_help.WHO.get(h["who"], ""), "tech": h["tech"],
                     "last": e.get("last", ""), "count": e.get("count", 1),
                     "severity": "amber" if h["who"] == "itself" else PROBLEM_SEVERITY.get(e.get("kind"), "amber"),
                     "ghl_url": f"https://app.gohighlevel.com/v2/location/{loc}/contacts/detail/{contact}" if contact and loc else "",
                     "patient": (p.get("name") or "") if names else ("hidden" if p else ""),
                     "pat_num": p.get("pat_num") if names else None,
                     "contact": (p.get("detail") or "") if names else ""})
    rows.sort(key=lambda r: r["last"], reverse=True)
    return rows


# ── the Configuration tab ────────────────────────────────────────────────────────────────────────────────────────

RULES = ("GHL_EVENTS", "GHL_AUTH", "INTEGRATION_START", "VALUE_MODE", "LEAD_FIRST_IS_WIN", "CARDS_FOR_EXISTING_PATIENTS", "CARD_SOURCE_FROM_PMS",
         "PAYMENT_CHECK_MINUTES", "POLL_INTERVAL_SECONDS", "NON_BLOCKING_APT_STATUSES", "FAMILY_CHECK_TAG")
SYSTEM_PREFIX = {"oryx": ("ORYX_",), "opendental": ("OPENDENTAL_", "TREATMENT_CONFIRMED_")}


def config_groups(c):
    """The clinic's settings in the groups its system's Configuration tab shows. Each system gets its own first
    group (Oryx connection / Open Dental connection); then GHL, pipeline stages, sync rules."""
    s = c.get("settings") or {}
    sysname = c.get("system") or "Practice system"
    prefixes = SYSTEM_PREFIX.get(c.get("system_key"), ())
    groups = [
        (f"{sysname} connection", [n for n in s if n.startswith(prefixes)] if prefixes else []),
        ("GoHighLevel connection", [n for n in s if n.startswith("GHL_") and not n.startswith("GHL_STAGE_ID_")
                                    and not n.startswith(("GHL_CUSTOM_FIELD_", "GHL_TAG"))]),
        ("Pipeline stages", [n for n in s if n.startswith("GHL_STAGE_ID_")]),
        ("Sync rules", [n for n in RULES if n in s]),
        ("Tags and custom fields", [n for n in s if n.startswith(("GHL_TAG", "GHL_CUSTOM_FIELD_"))]),
    ]
    out = []
    for title, names in groups:
        rows = []
        for n in sorted(names):
            v = s[n]
            rows.append({"name": n, "secret": v.get("secret"), "set": v.get("set"), "value": v.get("value")})
        if rows:
            out.append({"title": title, "rows": rows})
    return out


def update_state(cid, st, rel_version):
    """Dec 20: the Clinic program page's progress line for one clinic's computer:
    {"state": done / waiting / off / downloading / checking / restarting / stuck / failed, "pct", "text"}."""
    import agent_release
    v = (st or {}).get("version") or ""
    vt = agent_release.version_tuple
    if not rel_version or (v and vt(v) >= vt(rel_version)):
        return {"state": "done", "pct": 100, "text": "Up to date"}
    try:
        with open(os.path.join(data_dir(cid), "agent_update.json")) as f:
            p = json.load(f)
    except (OSError, ValueError):
        p = {}
    p = p if isinstance(p, dict) and p.get("version") == rel_version and isinstance(p.get("at"), (int, float)) else {}
    age = time.time() - p["at"] if p else None
    online = bool((st or {}).get("online"))
    stage = p.get("stage")
    if stage == "done":
        return {"state": "restarting", "pct": 97, "text": "Starting the new version"}
    if stage == "restarting":
        if age > 180 and not online:
            return {"state": "stuck", "pct": 95, "text": "The new version didn't start. Someone needs to check the "
                                                         "clinic's computer; tell Profound's developer."}
        return {"state": "restarting", "pct": 95, "text": "Starting the new version"}
    if stage == "checking" and age < 120:
        return {"state": "checking", "pct": 88, "text": "Checking the file"}
    if stage == "downloading" and age < 120:
        pct = p.get("percent") or 0
        return {"state": "downloading", "pct": 5 + int(pct * 0.8), "text": f"Downloading, {pct}%"}
    if stage == "failed" and age < 3600:
        return {"state": "failed", "pct": 0, "text": f"Didn't update: {p.get('reason') or 'something went wrong'}. "
                                                     f"It tries again within the hour."}
    if not online:
        return {"state": "off", "pct": 0, "text": "Not connected: updates when it's back"}
    return {"state": "waiting", "pct": 3, "text": "Waiting for the computer to start (usually a minute or two)"}


def _since(ts):
    s = max(0, int(time.time() - ts))
    if s < 90:
        return "Just now"
    if s < 90 * 60:
        return f"{s // 60} min ago"
    if s < 36 * 3600:
        return f"{s // 3600} h ago"
    return _clock(ts)


def sync_checks(cid, st):
    """Dec 20 (Patrice: "something related to the integration, not computer specs"): the Clinic computer tab's tiles,
    [(what, tone, text)], tone ok / warn / bad. The computer's own checks (disk, memory, a Windows restart, the clock)
    only appear when something is wrong with them."""
    rows = []
    h = (st or {}).get("health") or {}
    own = OPENDENTAL_STATE.get(h.get("opendental"))
    if own:
        rows.append(("Writing into Open Dental", own[0], own[1]))
    ox = ORYX_STATE.get(h.get("oryx"))
    if ox:
        rows.append(("Reading Oryx", ox[0], ox[1]))
    db = h.get("database")
    if db in ("ok", "failed"):
        rows.append(("Reading Open Dental", "ok" if db == "ok" else "bad", "Working" if db == "ok" else "Not working"))
    last = 0.0
    for name in ("contact_map.json", "apt_map.json", "sync_state.json"):
        try:
            last = max(last, os.path.getmtime(os.path.join(data_dir(cid), name)))
        except OSError:
            pass
    rows.append(("Last change synced", "ok", _since(last) if last else "None yet"))
    done = resolved(cid)
    probs = [e for k, e in _load(cid, "problems.json").items()
             if isinstance(e, dict) and not (k in done and done[k] == e.get("last"))]
    waiting = sum(1 for e in probs if e.get("kind") == "waiting")
    rows.append(("Online bookings waiting", "warn" if waiting else "ok",
                 f"{waiting} (see Problems)" if waiting else "None"))
    day_ago = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - 86400))
    failed = sum(1 for e in probs if e.get("kind") == "failed" and str(e.get("last") or "") >= day_ago)
    rows.append(("Changes that failed today", "bad" if failed else "ok", f"{failed} (see Problems)" if failed else "None"))
    queued = _load(cid, "heartbeat.json").get("queued")
    if isinstance(queued, int):
        rows.append(("Changes in line", "warn" if queued > 20 else "ok", "None" if not queued else str(queued)))
    for what, ok, text in agent_checks(st):              # the computer itself: only when something is wrong
        if not ok and what not in ("Open Dental's connection", "Reading Open Dental's data"):
            rows.append((what, "bad", text))
    return rows

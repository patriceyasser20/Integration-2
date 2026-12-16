"""Patient value by acquisition month ("cohorts") for the dashboards: cohorts.json in the clinic's folder. Oryx only for
now (its procedures report has each procedure's patient and completed date); other practice systems are skipped.

Runs inside each clinic's server, in the background:
  start-up        10 minutes after start, when cohorts.json is missing, over a day old or an older version
  every night     at NIGHT_HOUR (5, clinic time): after production (2), the pipeline count (3) and the win dates (4)

A patient's ACQUISITION month:
  * a marketing win (contact_map.json status "new"): the month of their first visit since the lead came in (their first
    appointment in Oryx on/after the lead's day, or a completed procedure from the lead's month on), so a lead counts as
    a patient once they've been seen. A win not seen since the lead yet is counted apart, in the lead's month, as
    "waiting" (booked or no appointment yet) and isn't in that month's patients. The lead's day: win_dates.json "lead",
    else the day the sync linked them, the same rule as the dashboard's Results;
  * anyone else: their first real appointment in Oryx (not cancelled / no show / unscheduled), read once from the
    appointments report since ORYX_PATIENTS_SINCE and kept in first_visits.json; later visits keep it up to date (a
    first completed procedure counts too).
A patient acquired before COHORT_SINCE (default 2025-01-01) is an EXISTING patient.
Production: every COMPLETED procedure (Completed / CompletedArchived), in the month of its completedDate, NET of
write-offs (total - writeOff), from COHORT_SINCE on. Kept per procedure in cohort_procs.json so a night only reads what
changed since the last read (3 days' overlap); the whole period is read again on Sunday nights and when the start
date changes.
Saved, with no patient ids or names: per month, the production of the patients acquired that month, acquired earlier
(since COHORT_SINCE) and existing, each split marketing / other; per acquisition month, how many patients and their
production in each later month, and how many marketing wins of that month haven't been seen yet ("waiting").
It only READS the practice system and only writes its own three files. A failure is one log line and never stops the
sync; the last saved numbers stay.
"""
import json
import os
import re
import threading
import time
from datetime import date, datetime, timedelta

import config

FILE = "cohorts.json"
PROCS_FILE = "cohort_procs.json"
VISITS_FILE = "first_visits.json"
VERSION = 2          # 2: a marketing win counts from its first visit since the lead; unseen wins are "waiting"
NIGHT_HOUR = 5
FRESH_HOURS = 24
STARTUP_DELAY = 600
CHECK_EVERY = 600
OVERLAP_DAYS = 3
PAGE_MAX = 100000


def log(msg):
    print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}", flush=True)


def now_local():
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo(getattr(config, "GHL_TIMEZONE", "") or os.environ.get("GHL_TIMEZONE")
                                     or "America/Toronto")).replace(tzinfo=None)   # (Dec 16) the clinic's own zone first
    except Exception:
        return datetime.now()


def cohort_since():
    s = str(getattr(config, "COHORT_SINCE", "") or "2025-01-01")[:10]
    return s if re.match(r"^\d{4}-\d{2}-\d{2}$", s) else "2025-01-01"


def _day(v):
    """{"year","month","day"} or "YYYY-MM-DD..." -> "YYYY-MM-DD", else None."""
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
    y, m = int(first[:4]), int(first[5:7])
    out = []
    while (y, m) <= (int(last[:4]), int(last[5:7])):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def _load(name):
    try:
        with open(name) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(name, data):
    tmp = name + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, separators=(",", ":"))
    os.replace(tmp, name)


# ── reading Oryx (page by page, so a large read never sits in memory at once) ───────────────────

def apply_procedures(procs, visits, rows, since):
    """Folds rows of the procedures report into procs {procedure id: [patient, "YYYY-MM", net]} (completed ones from
    `since` on; anything else that changed is taken out) and visits {patient: first day} (a completed procedure is a
    visit). Returns how many rows were looked at."""
    n = 0
    for r in rows:
        if not isinstance(r, dict) or r.get("id") is None:
            continue
        n += 1
        pid, key = r.get("patientId"), str(r.get("id"))
        day = _day(r.get("completedDate"))
        if _done(r.get("status")) and day and pid is not None:
            if day >= since:
                procs[key] = [str(pid), day[:7], round(_money(r.get("total")) - _money(r.get("writeOff")), 2)]
            else:
                procs.pop(key, None)
            if str(pid) not in visits or day < visits[str(pid)]:
                visits[str(pid)] = day
        else:
            procs.pop(key, None)
    return n


def read_procedures(client, changed_since, procs, visits, since):
    from pms.oryx import client as oc
    page, n = 1, 0
    while True:
        got = oc._rows(client._get(f"/api/dso/v2/report/procedures/{changed_since}", {"json": "true", "page": page}))
        n += apply_procedures(procs, visits, got, since)
        if len(got) < PAGE_MAX or page >= 20:
            break
        page += 1
    return n


def apply_appointments(visits, rows):
    """First real appointment per patient (not cancelled / no show / unscheduled)."""
    from pms.oryx import client as oc
    for r in rows:
        if not isinstance(r, dict):
            continue
        r = oc._flatten(r)
        pid = oc._pick(r, "patient")
        if pid is None or oc._status(oc._pick(r, "status")) in ("Broken", "UnschedList"):
            continue
        d = oc._part(r.get("date"), "year", "month", "day")
        day = f"{d[0]:04d}-{d[1]:02d}-{d[2]:02d}" if d and d[0] > 1900 else None
        if day and (str(pid) not in visits or day < visits[str(pid)]):
            visits[str(pid)] = day


def read_appointments(client, first, last, visits):
    """The appointments report from `first` to `last`, a year at a time."""
    from pms.oryx import client as oc
    y0, y1 = int(first[:4]), int(last[:4])
    for y in range(y0, y1 + 1):
        a, b = (first if y == y0 else f"{y}-01-01"), (last if y == y1 else f"{y}-12-31")
        page = 1
        while True:
            got = oc._rows(client._get(f"/api/dso/v2/report/appointments/{a}/{b}", {"json": "true", "page": page}))
            apply_appointments(visits, got)
            if len(got) < PAGE_MAX:
                break
            page += 1


# ── adding it up (no patient ids leave this function) ───────────────────────────────────────────

def marketing_wins(contacts, win_dates):
    """{patient: acquisition day} of the marketing wins (contact_map status "new"; the lead's day when earlier)."""
    out = {}
    for k, v in (contacts or {}).items():
        if not isinstance(v, dict) or v.get("status") != "new" or not v.get("pat_num"):
            continue
        days = [d for d in (_day(v.get("since")), _day(((win_dates or {}).get(k) or {}).get("lead"))) if d]
        if not days:
            continue
        pid = str(v["pat_num"])
        out[pid] = min(days + ([out[pid]] if pid in out else []))
    return out


def acquisitions(procs, visits, wins):
    """{patient: (acquisition month, "marketing" | "other", seen)}. Anyone: the month of their first visit. A marketing
    win: the month of their first visit since the lead (first appointment on/after the lead's day, or a completed
    procedure from the lead's month on); not seen since the lead yet: the lead's month, seen False."""
    acq = {pid: (day[:7], "other", True) for pid, day in visits.items()}
    proc_months = {}
    for pid, m, _net in procs.values():
        proc_months.setdefault(pid, []).append(m)
    for pid, lead in wins.items():
        seen = [m for m in proc_months.get(pid, []) if m >= lead[:7]]
        first = visits.get(pid)
        if first and first[:10] >= lead[:10]:
            seen.append(first[:7])
        acq[pid] = (min(seen), "marketing", True) if seen else (lead[:7], "marketing", False)
    return acq


def build(procs, visits, wins, since, today):
    """The saved numbers: months {m: {total, new{marketing,other}, earlier{marketing,other}, existing}} and cohorts
    {acquisition month: {patients{marketing,other}, waiting{marketing}, production{m: {marketing, other}}}}."""
    first_m, last_m = since[:7], today[:7]
    months = {m: {"total": 0.0, "new": {"marketing": 0.0, "other": 0.0}, "earlier": {"marketing": 0.0, "other": 0.0},
                  "existing": 0.0} for m in _months(since, today)}
    acq = acquisitions(procs, visits, wins)
    cohorts = {}
    new_cohort = lambda: {"patients": {"marketing": 0, "other": 0}, "waiting": {"marketing": 0}, "production": {}}
    for cm, grp, seen in acq.values():
        if first_m <= cm <= last_m:
            c = cohorts.setdefault(cm, new_cohort())
            if seen:
                c["patients"][grp] += 1
            else:
                c["waiting"][grp] += 1
    for pid, m, net in procs.values():
        if m not in months:
            continue
        row = months[m]
        row["total"] += net
        cm, grp, _seen = acq.get(pid, ("", "other", True))
        if not cm or cm < first_m or cm > m:     # acquired before the start (or treated before they came as a lead)
            row["existing"] += net
            continue
        row["new" if cm == m else "earlier"][grp] += net
        p = cohorts.setdefault(cm, new_cohort())["production"]
        cell = p.setdefault(m, {"marketing": 0.0, "other": 0.0})
        cell[grp] += net
    for row in months.values():
        row["total"] = round(row["total"], 2)
        row["existing"] = round(row["existing"], 2)
        for k in ("new", "earlier"):
            row[k] = {g: round(v, 2) for g, v in row[k].items()}
    for c in cohorts.values():
        c["production"] = {m: {g: round(v, 2) for g, v in cell.items()} for m, cell in sorted(c["production"].items())}
    return {"months": months, "cohorts": dict(sorted(cohorts.items()))}


# ── the job ─────────────────────────────────────────────────────────────────────────────────────

def due(state, now, startup):
    try:
        updated = datetime.fromisoformat(str(state.get("updated") or ""))
    except ValueError:
        updated = None
    if startup:
        return updated is None or now - updated > timedelta(hours=FRESH_HOURS) or state.get("version") != VERSION
    return now.hour == NIGHT_HOUR and (updated is None or updated.date() != now.date())


def run_once(client, now):
    """Reads what changed, saves cohorts.json. True when saved, None when skipped or failed (the last numbers stay)."""
    if not hasattr(client, "procedures_changed_since") or not hasattr(client, "_get"):
        return None                                  # not Oryx: nothing to read here
    today, since = now.strftime("%Y-%m-%d"), cohort_since()
    pstate, visits = _load(PROCS_FILE), _load(VISITS_FILE)
    procs = pstate.get("procs") if isinstance(pstate.get("procs"), dict) else {}
    full = (not procs or pstate.get("since") != since or now.weekday() == 6 or not pstate.get("read_at"))
    t0 = time.time()
    try:
        if not visits.get("_read_to"):
            start = str(getattr(config, "ORYX_PATIENTS_SINCE", "2000-01-01"))[:10]
            read_appointments(client, start, today, visits)
        else:
            read_appointments(client, (date.fromisoformat(visits["_read_to"]) - timedelta(days=7)).isoformat(), today, visits)
        visits["_read_to"] = today
        if full:
            procs = {}
            n = read_procedures(client, since, procs, visits, since)
        else:
            changed = (date.fromisoformat(str(pstate["read_at"])[:10]) - timedelta(days=OVERLAP_DAYS)).isoformat()
            n = read_procedures(client, max(changed, since), procs, visits, since)
    except Exception as e:
        log(f"Cohorts: couldn't read Oryx ({str(e)[:150]}); the last numbers stay. Trying again later.")
        return None
    _save(VISITS_FILE, visits)
    _save(PROCS_FILE, {"since": since, "read_at": today, "procs": procs})
    wins = marketing_wins(_load("contact_map.json"), _load("win_dates.json"))
    real_visits = {k: v for k, v in visits.items() if not k.startswith("_")}
    data = {"version": VERSION, "updated": now.strftime("%Y-%m-%dT%H:%M:%S"), "since": since[:7],
            "basis": "net production: completed procedures by completed date, total minus write-off",
            **build(procs, real_visits, wins, since, today)}
    _save(FILE, data)
    log(f"Cohorts: saved from {since[:7]} ({'full read' if full else 'changes'}, {n} procedure rows looked at, "
        f"{len(data['cohorts'])} acquisition month(s), {time.time() - t0:.0f} s).")
    return True


def start():
    """Background thread: waits 10 minutes after start-up, then counts if needed, then checks every 10 minutes."""
    def loop():
        time.sleep(STARTUP_DELAY)
        startup = True
        while True:
            try:
                now = now_local()
                if due(_load(FILE), now, startup):
                    import pms
                    run_once(pms.make_client(), now)
            except Exception as e:
                log(f"Cohorts: {str(e)[:150]}")
            startup = False
            time.sleep(CHECK_EVERY)
    t = threading.Thread(target=loop, name="cohorts", daemon=True)
    t.start()
    return t

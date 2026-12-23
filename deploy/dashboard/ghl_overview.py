"""The Overview (Results, Numbers, Appointments) of a booking-only clinic, read from its GHL (Dec 4).

A clinic without a practice system has nothing synced to count, so the numbers come from its GHL sub-account,
through Profound's app:
  - contacts: the day each was added, and its source (the same grouping as the Appointments tab of other clinics)
  - the appointments of its booking calendars (the forms' calendars): day, the day it was booked, status
  - the cards of its pipeline: status (open / won / lost / abandoned), value, the day the status last changed
Kept per clinic in DATA_ROOT/dashboard/ghl_overview/<clinic>.json (ids, days, statuses, values and sources only:
never a name, phone or email). Read again in the background when the Overview opens and the snapshot is over an
hour old, or with the button.

How it's counted (Patrice, Dec 4: "all of the above" for new patients, the card's value for money):
  - a lead from marketing: a GHL contact added on or after the integration start (INTEGRATION_START)
  - new patients, three ways: Booked (the lead has an appointment: by the month it was booked), Showed (one of
    their appointments marked Showed: by its month), Won (their card marked Won: by the month it was won)
  - treatment value: the values of those leads' Won cards, by the month won
  - production (Numbers): every Won card's value (any contact), by the month won; visits: appointments marked Showed
"""
import json
import os
import threading
import time
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from . import clinics, sources

_RUNNING = set()
STALE_MIN = 60
AHEAD_DAYS = 28
CHUNK_DAYS = 31
PAUSE = 0.15          # between GHL pages, as sources.py (GHL allows about 100 requests per 10 seconds)


def _dir():
    root = os.environ.get("DATA_ROOT") or os.environ.get("DATA_DIR") or "."
    d = os.path.join(os.environ.get("DASHBOARD_DIR") or os.path.join(root, "dashboard"), "ghl_overview")
    os.makedirs(d, exist_ok=True)
    return d


def load(cid):
    try:
        with open(os.path.join(_dir(), f"{cid}.json")) as f:
            d = json.load(f)
    except (OSError, ValueError):
        d = {}
    if d.get("state") == "running" and cid not in _RUNNING:
        d["state"] = "interrupted"
    return d


def save(cid, d):
    p = os.path.join(_dir(), f"{cid}.json")
    with open(p + ".tmp", "w") as f:
        json.dump(d, f)
    os.replace(p + ".tmp", p)


def _now():
    return time.strftime("%Y-%m-%d %H:%M", time.gmtime())


def stale(d, now=None):
    """True when the snapshot was never read, or was read more than an hour ago."""
    at = (d or {}).get("at")
    if not at:
        return True
    try:
        then = datetime.strptime(at, "%Y-%m-%d %H:%M")
        cur = datetime.strptime(now or _now(), "%Y-%m-%d %H:%M")
    except ValueError:
        return True
    return (cur - then).total_seconds() > STALE_MIN * 60


# ── Reading GHL ─────────────────────────────────────────────────────

def _ms(d):
    return str(int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp() * 1000))


def fetch(cid, location, calendars, pipeline, start, ghl_get, today=None):
    """The clinic's GHL as the Overview needs it: {"contacts", "events", "opps"} (see the top of this file)."""
    today = today or clinics.clinic_today(cid)
    if not location:
        raise RuntimeError("this clinic isn't connected to Profound's GHL app")
    contacts, unknown, params = {}, [], {"locationId": location, "limit": 100}
    for _ in range(500):                                      # at most 50,000 contacts
        d = ghl_get(cid, "/contacts/", params)
        rows = d.get("contacts") or []
        for c in rows:
            if c.get("id"):
                contacts[c["id"]] = {"made": str(c.get("dateAdded") or "")[:10], "src": sources.raw_source(c)}
                if sources.explain(c)[1] == "nothing to go on":
                    unknown.append(c)
        meta = d.get("meta") or {}
        if not meta.get("startAfterId") or not rows:
            break
        params = dict(params, startAfterId=meta["startAfterId"], startAfter=meta.get("startAfter"))
        time.sleep(PAUSE)

    first = date.fromisoformat(clinics._day(start)) if clinics._day(start) else today - timedelta(days=365)
    last = today + timedelta(days=AHEAD_DAYS)
    events = {}
    for cal in [c for c in dict.fromkeys(calendars or []) if c]:
        lo = first - timedelta(days=1)
        while lo <= last:
            hi = min(lo + timedelta(days=CHUNK_DAYS), last + timedelta(days=1))
            d = ghl_get(cid, "/calendars/events", {"locationId": location, "calendarId": cal, "startTime": _ms(lo),
                                                  "endTime": _ms(hi)}, version="2021-04-15")
            for e in d.get("events") or []:
                if not e.get("id") or not e.get("contactId"):
                    continue                                  # a block ("Busy"), not a patient's appointment
                events[e["id"]] = {"id": e["id"], "contact": e["contactId"], "day": str(e.get("startTime") or "")[:10],
                                   "booked": str(e.get("dateAdded") or e.get("startTime") or "")[:10],
                                   "status": str(e.get("appointmentStatus") or e.get("status") or "").lower(),
                                   "cal": e.get("calendarId") or cal}
            lo = hi
            time.sleep(PAUSE)
    booked = {e["contact"] for e in events.values()}
    todo = [c for c in unknown if c["id"] in booked][:500]
    if todo:            # no source but an appointment: the number they called, as for the other clinics (sources.py)
        names = sources.number_names(cid, location, ghl_get)
        for c in todo:
            try:
                name = sources.called_number_name(cid, location, c["id"], names, ghl_get)
            except Exception:                                 # HIPAA mode (no call can be read), or calls not readable
                break
            if name:
                contacts[c["id"]]["src"] = sources.raw_source(c, name)
            time.sleep(PAUSE)
    sources._write(cid, {"state": "done", "sources": {k: v["src"] for k, v in contacts.items()}, "at": _now(),
                         "by": "the Overview (GHL)"})
    opps = {}
    if pipeline:
        params = {"location_id": location, "pipeline_id": pipeline, "status": "all", "limit": 100}
        for _ in range(500):
            d = ghl_get(cid, "/opportunities/search", params)
            rows = d.get("opportunities") or []
            for o in rows:
                if not o.get("id"):
                    continue
                try:
                    value = round(float(o.get("monetaryValue") or 0), 2)
                except (TypeError, ValueError):
                    value = 0.0
                opps[o["id"]] = {"id": o["id"], "contact": o.get("contactId") or (o.get("contact") or {}).get("id"),
                                 "status": str(o.get("status") or "").lower(), "value": value,
                                 "made": str(o.get("createdAt") or "")[:10],
                                 "changed": str(o.get("lastStatusChangeAt") or o.get("updatedAt") or "")[:10]}
            meta = d.get("meta") or {}
            if not meta.get("startAfterId") or not rows:
                break
            params = dict(params, startAfterId=meta["startAfterId"], startAfter=meta.get("startAfter"))
            time.sleep(PAUSE)
    return {"contacts": contacts, "events": list(events.values()), "opps": list(opps.values())}


FETCH = fetch          # tests replace this


def refresh(cid, who, location, calendars, pipeline, start, wait=False):
    """"" or why not. Reads the clinic's GHL in the background (or right away with wait=True)."""
    if cid in _RUNNING:
        return "already reading this clinic's GHL"
    old = load(cid)
    _RUNNING.add(cid)
    save(cid, dict(old, state="running"))

    def go():
        from .app import _ghl_get
        try:
            data = dict(FETCH(cid, location, calendars, pipeline, start, _ghl_get), state="done", at=_now(), by=who)
        except Exception as e:
            data = dict(old, state="error", error=str(e)[:200])
        finally:
            _RUNNING.discard(cid)
        save(cid, data)
    if wait:
        go()
    else:
        threading.Thread(target=go, daemon=True).start()
    return ""


# ── Counting ────────────────────────────────────────────────────────

def _counted(cid, start):
    """(snapshot, leads, booked {contact: day}, showed {contact: day}, won {contact: day}, values [(day, amount)])."""
    d = load(cid)
    start_day = clinics._day(start)
    contacts = d.get("contacts") or {}
    leads = {k for k, v in contacts.items() if not start_day or (v.get("made") or "") >= start_day}
    booked, showed = {}, {}
    for e in d.get("events") or []:
        k = e.get("contact")
        if k not in leads or e.get("status") == "invalid":
            continue
        b = e.get("booked") or e.get("day") or ""
        if b and (k not in booked or b < booked[k]):
            booked[k] = b
        if e.get("status") == "showed" and e.get("day") and (k not in showed or e["day"] < showed[k]):
            showed[k] = e["day"]
    won, values = {}, []
    for o in d.get("opps") or []:
        if o.get("status") != "won" or o.get("contact") not in leads or not o.get("changed"):
            continue
        k = o["contact"]
        if k not in won or o["changed"] < won[k]:
            won[k] = o["changed"]
        values.append((o["changed"], float(o.get("value") or 0)))
    return d, leads, booked, showed, won, values


def results(cid, start, today=None):
    """New patients from marketing (Booked / Showed / Won) and the treatment value, by month."""
    today = today or clinics.clinic_today(cid)
    d, leads, booked, showed, won, values = _counted(cid, start)
    by_m = defaultdict(lambda: {"booked": 0, "showed": 0, "won": 0, "value": 0.0})
    for days, key in ((booked, "booked"), (showed, "showed"), (won, "won")):
        for day in days.values():
            by_m[day[:7]][key] += 1
    for day, amount in values:
        by_m[day[:7]]["value"] += amount
    start_day = clinics._day(start)
    now_m = today.isoformat()[:7]
    if start_day:
        first = start_day[:7]
    else:
        made = [v.get("made", "")[:7] for k, v in (d.get("contacts") or {}).items() if k in leads and v.get("made")]
        first = min(made + list(by_m), default="")
    months = []
    if first:
        for m in clinics._months_between(first, max(list(by_m) + [now_m])):
            row = by_m.get(m) or {"booked": 0, "showed": 0, "won": 0, "value": 0.0}
            months.append(dict(row, month=m, value=round(row["value"], 2), wins=row["won"],
                               label=datetime.strptime(m, "%Y-%m").strftime("%b %Y")))
    value = round(sum(a for _d, a in values), 2)
    return {"months": months, "booked": len(booked), "showed": len(showed), "won": len(won), "value": value,
            "per_won": round(value / len(won), 2) if won else 0.0,
            "started": months[0]["label"] if months else None, "start_set": bool(start_day),
            "chart": clinics.value_chart(months), "snapshot": _state(d)}


def numbers(cid, start, frm=None, to=None, group="month"):
    """The Numbers for a date range: production (every Won card), visits (Showed), new patients and treatment value."""
    group = group if group in dict(clinics.GROUPS) else "month"
    f, t = clinics._day(frm), clinics._day(to)
    if not f or not t:
        f, t, _c = clinics.date_range("all", "", "", start, clinics.clinic_today(cid))
    if group == "day" and (date.fromisoformat(t) - date.fromisoformat(f)).days >= clinics.MAX_DAY_ROWS:
        group = "week"
    d, _leads, booked, showed, won, values = _counted(cid, start)
    rows = {}
    day = date.fromisoformat(f)
    while day.isoformat() <= t:
        k, label = clinics._bucket(day.isoformat(), group)
        rows.setdefault(k, {"key": k, "label": label, "production": 0.0, "procedures": 0, "booked": 0, "showed": 0,
                            "won": 0, "wins": 0, "marketing": 0.0, "investment": None, "roi": None})
        day += timedelta(days=1)

    def row(x):
        return rows[clinics._bucket(x, group)[0]] if x and f <= x <= t else None
    for o in d.get("opps") or []:
        r = row(o.get("changed")) if o.get("status") == "won" else None
        if r:
            r["production"] = round(r["production"] + float(o.get("value") or 0), 2)
    for e in d.get("events") or []:
        r = row(e.get("day")) if e.get("status") == "showed" else None
        if r:
            r["procedures"] += 1
    for days, key in ((booked, "booked"), (showed, "showed"), (won, "won")):
        for x in days.values():
            r = row(x)
            if r:
                r[key] += 1
                if key == "won":
                    r["wins"] += 1
    for x, amount in values:
        r = row(x)
        if r:
            r["marketing"] = round(r["marketing"] + amount, 2)
    out = list(rows.values())
    total = {k: sum(r[k] for r in out) for k in ("procedures", "booked", "showed", "won", "wins")}
    return dict(total, rows=out, group=group, production=round(sum(r["production"] for r in out), 2),
                marketing=round(sum(r["marketing"] for r in out), 2), investment=None, roi=None,
                production_updated=None, snapshot=_state(d), **{"from": f, "to": t})


def appointments(cid, today=None, back_weeks=12, ahead_weeks=4):
    """Per week (Monday to Sunday): the booking calendars' appointments by the contact's source, with showed /
    no-show / cancelled. The same shape as clinics.appointments(), so the same section shows it."""
    today = today or clinics.clinic_today(cid)
    d = load(cid)
    known = dict(sources.load(cid).get("sources") or {})
    known.update({k: v.get("src") or "" for k, v in (d.get("contacts") or {}).items()})   # the snapshot's own first
    monday = today - timedelta(days=today.weekday())
    weeks = [(monday + timedelta(weeks=i)) for i in range(-back_weeks + 1, ahead_weeks + 1)]
    rows = {w.isoformat(): {"week": w.isoformat(), "to": (w + timedelta(days=6)).isoformat(), "total": 0,
                            "by": defaultdict(int), "came": 0, "noshow": 0, "cancelled": 0, "future": w > today}
            for w in weeks}
    raws = defaultdict(int)
    for e in d.get("events") or []:
        day = clinics._day(e.get("day"))
        if not day:
            continue
        dd = date.fromisoformat(day)
        r = rows.get((dd - timedelta(days=dd.weekday())).isoformat())
        if r is None:
            continue
        raw = known.get(e.get("contact"), "")
        cat = sources.category(raw)
        r["total"] += 1
        r["by"][cat] += 1
        if not r["future"]:
            raws[(cat, raw or "-")] += 1
        st = e.get("status")
        if st == "cancelled":
            r["cancelled"] += 1
        elif st == "noshow":
            r["noshow"] += 1
        elif st == "showed":
            r["came"] += 1
    out = [dict(rows[w.isoformat()], by=dict(rows[w.isoformat()]["by"])) for w in weeks]
    past = [r for r in out if not r["future"]]
    by_total = defaultdict(int)
    for r in past:
        for k, n in r["by"].items():
            by_total[k] += n
    cats = sorted({k for r in out for k in r["by"]}, key=sources.rank)
    return {"weeks": out, "cats": cats, "by_total": dict(by_total),
            "totals": {k: sum(r[k] for r in past) for k in ("total", "came", "noshow", "cancelled")},
            "peak": max([r["total"] for r in out] + [1]), "this_week": monday.isoformat(),
            "raw": sorted(((c, s, n) for (c, s), n in raws.items()), key=lambda x: (sources.rank(x[0]), -x[2])),
            "sources": {k: v for k, v in sources.load(cid).items() if k != "sources"}, "snapshot": _state(d)}


def _state(d):
    return {k: d.get(k) for k in ("state", "at", "by", "error") if d.get(k)}

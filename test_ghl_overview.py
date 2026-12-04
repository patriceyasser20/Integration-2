"""The Overview of a booking-only clinic (no practice system), read from GHL (Dec 4):  python test_ghl_overview.py
dashboard/ghl_overview.py reads the clinic's GHL (contacts, its booking calendars' appointments, its pipeline's cards)
into a snapshot, and counts from it:
  - a lead from marketing: a GHL contact added on or after the integration start
  - new patients, three ways: Booked (the lead has an appointment), Showed (one marked Showed), Won (their card Won)
  - treatment value: the Won cards' values of those leads, by the month they were won; production: every Won card
  - appointments per week: by the contact's source, with showed / no-show / cancelled
No names are kept: ids, days, statuses, values and sources only."""
import json
import os
import shutil
import sys
import tempfile
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = tempfile.mkdtemp()
os.environ.update(DATA_ROOT=ROOT, DASHBOARD_DIR=os.path.join(ROOT, "dashboard"))
from dashboard import ghl_overview as go  # noqa: E402
from dashboard import sources  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    if not ok:
        failed += 1


# ── a fake GHL ──
CONTACTS = [
    {"id": "c-old", "dateAdded": "2026-09-20T10:00:00.000Z", "source": "Facebook", "firstName": "Jane"},
    {"id": "c1", "dateAdded": "2026-11-02T15:00:00.000Z", "source": "Google Ads", "firstName": "Ann"},
    {"id": "c2", "dateAdded": "2026-11-10T15:00:00.000Z", "source": "Facebook Lead Form"},
    {"id": "c3", "dateAdded": "2026-11-20T15:00:00.000Z", "source": ""},
    {"id": "c4", "dateAdded": "2026-12-01T15:00:00.000Z", "source": "website"},
]
EVENTS = {
    "CAL-A": [
        {"id": "e1", "contactId": "c1", "startTime": "2026-11-05T10:00:00-05:00", "dateAdded": "2026-11-03T12:00:00Z",
         "appointmentStatus": "showed", "title": "Ann - Cleaning"},
        {"id": "e2", "contactId": "c2", "startTime": "2026-11-12T10:00:00-05:00", "dateAdded": "2026-11-11T12:00:00Z",
         "appointmentStatus": "noshow"},
        {"id": "e3", "contactId": "c-old", "startTime": "2026-11-13T10:00:00-05:00", "dateAdded": "2026-11-01T12:00:00Z",
         "appointmentStatus": "showed"},
        {"id": "busy", "startTime": "2026-11-14T10:00:00-05:00", "appointmentStatus": "confirmed"},   # a block
    ],
    "CAL-B": [
        {"id": "e4", "contactId": "c2", "startTime": "2026-12-02T09:00:00-05:00", "dateAdded": "2026-11-28T12:00:00Z",
         "appointmentStatus": "showed"},
        {"id": "e5", "contactId": "c3", "startTime": "2026-12-03T09:00:00-05:00", "dateAdded": "2026-11-21T12:00:00Z",
         "appointmentStatus": "cancelled"},
        {"id": "e6", "contactId": "c4", "startTime": "2026-12-20T09:00:00-05:00", "dateAdded": "2026-12-01T16:00:00Z",
         "appointmentStatus": "confirmed"},
    ],
}
OPPS = [
    {"id": "o1", "contactId": "c1", "status": "won", "monetaryValue": 450, "createdAt": "2026-11-02T15:00:00Z",
     "lastStatusChangeAt": "2026-11-06T12:00:00Z", "name": "Ann"},
    {"id": "o2", "contact": {"id": "c2"}, "status": "won", "monetaryValue": "1200.5",
     "createdAt": "2026-11-10T15:00:00Z", "lastStatusChangeAt": "2026-12-02T18:00:00Z"},
    {"id": "o3", "contactId": "c-old", "status": "won", "monetaryValue": 300, "createdAt": "2026-09-20T10:00:00Z",
     "lastStatusChangeAt": "2026-11-13T18:00:00Z"},
    {"id": "o4", "contactId": "c3", "status": "lost", "monetaryValue": 999, "createdAt": "2026-11-20T15:00:00Z",
     "lastStatusChangeAt": "2026-12-03T18:00:00Z"},
    {"id": "o5", "contactId": "c4", "status": "open", "monetaryValue": 0, "createdAt": "2026-12-01T15:00:00Z"},
]
asked = []


def ghl_get(cid, path, params=None, version=None):
    asked.append((path, dict(params or {}), version))
    params = params or {}
    if path == "/contacts/":
        if params.get("startAfterId"):
            return {"contacts": CONTACTS[3:], "meta": {}}
        return {"contacts": CONTACTS[:3], "meta": {"startAfterId": "c2", "startAfter": 1}}
    if path == "/calendars/events":
        lo, hi = int(params["startTime"]), int(params["endTime"])
        from datetime import datetime
        out = []
        for e in EVENTS.get(params["calendarId"], []):
            t = int(datetime.fromisoformat(e["startTime"]).timestamp() * 1000)
            if lo <= t < hi:
                out.append(e)
        return {"events": out}
    if path == "/opportunities/search":
        if params.get("startAfterId"):
            return {"opportunities": OPPS[3:], "meta": {}}
        return {"opportunities": OPPS[:3], "meta": {"startAfterId": "o3", "startAfter": 1}}
    raise AssertionError(path)


TODAY = date(2026, 12, 4)
START = "2026-11-01"
print("--- reading GHL")
snap = go.fetch("bk1", "LOC1", ["CAL-A", "CAL-B"], "PIPE1", START, ghl_get, today=TODAY)
check("every contact (all pages): the day it was added and its source, never a name",
      set(snap["contacts"]) == {"c-old", "c1", "c2", "c3", "c4"} and snap["contacts"]["c1"] == {
          "made": "2026-11-02", "src": "Google Ads"} and "Ann" not in json.dumps(snap) and "Jane" not in json.dumps(snap))
ev = {e["id"]: e for e in snap["events"]}
check("the booking calendars' appointments (both calendars): day, when booked, status, contact; blocks left out",
      set(ev) == {"e1", "e2", "e3", "e4", "e5", "e6"} and ev["e1"] == {
          "id": "e1", "contact": "c1", "day": "2026-11-05", "booked": "2026-11-03", "status": "showed", "cal": "CAL-A"})
check("... read month by month, from the start to 4 weeks ahead, in milliseconds (GHL's API)",
      all(p == "/calendars/events" and v == "2021-04-15" for p, a, v in asked if p == "/calendars/events")
      and sum(1 for p, _a, _v in asked if p == "/calendars/events") >= 4)
op = {o["id"]: o for o in snap["opps"]}
check("the pipeline's cards (all pages, all statuses): status, value, won day, contact (either way GHL gives it)",
      set(op) == {"o1", "o2", "o3", "o4", "o5"} and op["o2"] == {
          "id": "o2", "contact": "c2", "status": "won", "value": 1200.5, "made": "2026-11-10", "changed": "2026-12-02"}
      and any(p == "/opportunities/search" and a.get("pipeline_id") == "PIPE1" and a.get("status") == "all"
              for p, a, _v in asked))
check("sources kept for the Appointments section too", sources.load("bk1").get("sources", {}).get("c2") ==
      "Facebook Lead Form")
looked, real_nn, real_cn = [], sources.number_names, sources.called_number_name
sources.number_names = lambda cid, loc, g: {"9055550000": "Google Ads line"}
sources.called_number_name = lambda cid, loc, k, names, g: (looked.append(k), "Google Ads line" if k == "c3" else None)[1]
CONTACTS.append({"id": "c9", "dateAdded": "2026-11-25T10:00:00Z", "source": ""})   # no source, no appointment
snap2 = go.fetch("bk2", "LOC1", ["CAL-A", "CAL-B"], "PIPE1", START, ghl_get, today=TODAY)
CONTACTS.pop()
check("a contact with no source but an appointment: the number it called, as for the other clinics (only those)",
      looked == ["c3"] and snap2["contacts"]["c3"]["src"] == "Called: Google Ads line"
      and sources.load("bk2")["sources"]["c3"] == "Called: Google Ads line")
sources.called_number_name = lambda *a: (_ for _ in ()).throw(RuntimeError("HIPAA"))
snap3 = go.fetch("bk3", "LOC1", ["CAL-A", "CAL-B"], "PIPE1", START, ghl_get, today=TODAY)
check("... calls that can't be read (HIPAA): the rest is still read", snap3["contacts"]["c3"]["src"] == ""
      and len(snap3["events"]) == 6)
sources.number_names, sources.called_number_name = real_nn, real_cn
go.save("bk1", dict(snap, state="done", at="2026-12-04 10:00", by="test"))

print("--- Results")
r = go.results("bk1", START, today=TODAY)
by = {m["month"]: m for m in r["months"]}
check("months from the integration start to now", [m["month"] for m in r["months"]] == ["2026-11", "2026-12"])
check("Booked: leads (added since the start) with an appointment, by the month they booked; not the old contact",
      by["2026-11"]["booked"] == 3 and by["2026-12"]["booked"] == 1 and r["booked"] == 4)
check("Showed: leads with an appointment marked Showed, by that appointment's month",
      by["2026-11"]["showed"] == 1 and by["2026-12"]["showed"] == 1 and r["showed"] == 2)
check("Won: leads whose card is Won, by the month it was won; lost/open not counted",
      by["2026-11"]["won"] == 1 and by["2026-12"]["won"] == 1 and r["won"] == 2)
check("Treatment value: the Won cards' values, by month won (the old contact's 300 not counted)",
      by["2026-11"]["value"] == 450 and by["2026-12"]["value"] == 1200.5 and r["value"] == 1650.5
      and r["per_won"] == 825.25)
check("the chart and the start", r["chart"]["bars"] and r["started"] == "Nov 2026" and r["start_set"])
r0 = go.results("bk1", None, today=TODAY)
check("no start date: every contact counts (the old one too), the start guessed", r0["booked"] == 5 and not r0["start_set"])

print("--- Numbers")
n = go.numbers("bk1", START, "2026-11-01", "2026-12-04", "month")
rows = {x["key"]: x for x in n["rows"]}
check("production: every Won card's value by month won (the old contact's too)",
      rows["2026-11"]["production"] == 750 and rows["2026-12"]["production"] == 1200.5 and n["production"] == 1950.5)
check("visits: appointments marked Showed", rows["2026-11"]["procedures"] == 2 and rows["2026-12"]["procedures"] == 1)
check("new patients (booked / showed / won) and treatment value, as in Results",
      (n["booked"], n["showed"], n["won"], n["marketing"]) == (4, 2, 2, 1650.5) and n["wins"] == 2)
n2 = go.numbers("bk1", START, "2026-12-01", "2026-12-04", "week")
check("a shorter range by week", all(x["label"].startswith("Week of") for x in n2["rows"]) and n2["production"] == 1200.5)

print("--- Appointments")
a = go.appointments("bk1", today=TODAY)
w = {x["week"]: x for x in a["weeks"]}
check("per week (Monday), by source group; showed / no-show / cancelled",
      w["2026-11-02"]["total"] == 1 and w["2026-11-02"]["came"] == 1 and w["2026-11-09"]["noshow"] == 1
      and w["2026-11-09"]["total"] == 2 and w["2026-11-30"]["cancelled"] == 1 and w["2026-11-30"]["came"] == 1)
check("sources grouped like the other clinics' (Google ads, Facebook, Not recorded)",
      w["2026-11-02"]["by"] == {"Google ads": 1} and a["by_total"].get("Facebook / Instagram / social") == 3
      and a["by_total"].get(sources.UNKNOWN) == 1)
check("weeks ahead counted but not in the totals", w["2026-12-14"]["total"] == 1 and w["2026-12-14"]["future"]
      and a["totals"]["total"] == 5)

print("--- the snapshot")
check("load: what was saved", go.load("bk1")["state"] == "done")
check("stale after an hour (or never read)", go.stale({"at": "2026-12-04 10:00"}, now="2026-12-04 11:01")
      and not go.stale({"at": "2026-12-04 10:00"}, now="2026-12-04 10:30") and go.stale({}))
check("nothing read yet: empty sections, no error", go.results("none", START, today=TODAY)["booked"] == 0
      and go.appointments("none", today=TODAY)["totals"]["total"] == 0)

shutil.rmtree(ROOT, ignore_errors=True)
if failed:
    print(f"{failed} failed")
    sys.exit(1)
print("\nALL GHL OVERVIEW TESTS PASSED")

"""
Run this ONCE against the real practice to see what Oryx actually sends, so the field names can be checked.

    python oryx_probe.py

It logs in, reads the next 7 days of appointments and the last 30 days of new patients, and prints the raw field
names next to what the sync understood. Nothing is written anywhere.
"""
import json
from datetime import date, timedelta

import config
from pms.oryx import client as oryx_client


def show(title, rows, normalise=None):
    print(f"\n=== {title}: {len(rows)} row(s)")
    if not rows:
        return
    print("raw field names:", sorted(rows[0].keys()) if isinstance(rows[0], dict) else type(rows[0]))
    print("first raw row:\n" + json.dumps(rows[0], indent=2, default=str)[:1500])
    if normalise:
        print("understood as:", normalise(rows[0]))


def main():
    c = oryx_client.OryxClient()
    today = date.today()
    raw = c._get(f"/api/dso/v2/report/appointments/{today}/{today + timedelta(days=7)}",
                 {"json": "true", "includePatient": "true"})
    rows = oryx_client._rows(raw)
    if not rows:
        print("Raw answer (no rows found inside it):", json.dumps(raw, default=str)[:1500])
    show("appointments", rows, c._normalise)
    ops = sorted({str(c._normalise(r)["Op"]) for r in rows if c._normalise(r)})
    print("\nOperatory values seen (put these in CALENDAR_MAP as \"op\"):", ops or "(none)")
    unread = [r for r in rows if not c._normalise(r)]
    if unread:
        print(f"\n{len(unread)} row(s) could NOT be read (no id or start time). Example:\n",
              json.dumps(unread[0], indent=2, default=str)[:800])
        print("Fix: set ORYX_FIELDS in config.py, e.g.  ORYX_FIELDS = {\"start\": [\"theRealStartField\"]}")
    pr = c._get(f"/api/dso/v2/report/new-patients/{today - timedelta(days=30)}/{today}", {"json": "true"})
    show("new patients", oryx_client._rows(pr))


if __name__ == "__main__":
    main()

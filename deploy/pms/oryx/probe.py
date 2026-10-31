"""
Run this ONCE against the real practice to see what Oryx actually sends, so the field names can be checked.

    python oryx_probe.py

It logs in, reads the next 7 days of appointments, the last 30 days of new patients, today's operatory schedule and
procedures, and the patients report, and prints the field names next to what the sync understood. Patient
details (names, birth dates, phones, emails, addresses) are hidden, so the output can be shared. Nothing is written.
"""
import json
from datetime import date, timedelta

import config
from pms.oryx import client as oryx_client


PRIVATE = ("firstname", "lastname", "name", "dob", "birth", "phone", "mobile", "cell", "email", "address", "street",
           "city", "postal", "zip", "gender", "sex", "sin", "health", "insurance")


def redact(v, key=""):
    """The same shape with patient details hidden, so the output can be shared."""
    if any(p in str(key).lower().replace("_", "").replace(" ", "") for p in PRIVATE) and v not in (None, "", [], {}):
        return "<hidden " + type(v).__name__ + ">"
    if isinstance(v, dict):
        return {k: redact(x, k) for k, x in v.items()}
    if isinstance(v, list):
        return [redact(x, key) for x in v[:3]]
    return v


def show(title, rows, normalise=None):
    print(f"\n=== {title}: {len(rows)} row(s)")
    if not rows:
        return
    print("raw field names:", sorted(rows[0].keys()) if isinstance(rows[0], dict) else type(rows[0]))
    print("first row (patient details hidden):\n" + json.dumps(redact(rows[0]), indent=2, default=str)[:1500])
    if normalise:
        got = normalise(rows[0])
        print("understood as:", {k: v for k, v in got.items()} if got else None)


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
        print(f"\n{len(unread)} row(s) could NOT be read (no id or start time). Example (patient details hidden):\n",
              json.dumps(redact(unread[0]), indent=2, default=str)[:800])
        print("Fix: set ORYX_FIELDS in config.py, e.g.  ORYX_FIELDS = {\"start\": [\"theRealStartField\"]}")
    print("\n=== today's chair schedule (compare with the Day view in Oryx: which column is each operatory id?)")
    for r in sorted(c._schedule_for(today) or [], key=lambda r: (str(r.get("operatoryId")), str(r.get("providerId")))):
        a, b = oryx_client._part(r.get("startTime"), "hour", "minute"), oryx_client._part(r.get("endTime"), "hour", "minute")
        print(f"  operatory id {r.get('operatoryId')}: provider {r.get('providerId')}"
              + (f"  {a[0]:02d}:{a[1]:02d}-{b[0]:02d}:{b[1]:02d}" if a and b else ""))
    print("\n=== the first appointments and the chair worked out for each (check a few in Oryx):")
    for a in sorted(c.get_appointments(str(today), str(today + timedelta(days=7))), key=lambda x: x["AptDateTime"])[:12]:
        print(f"  {a['AptDateTime'][:16]}  {len(a['Pattern']) * 5:>3} min  chair: {a['Op']}")
    print("\n=== providers (staff, not patients) seen in the last 30 days of procedures - use the id as \"provider\":")
    names = {}
    for d in range(0, 30, 3):
        try:
            for r in oryx_client._rows(c._get(f"/api/dso/v2/report/procedures/{today - timedelta(days=d)}", {"json": "true"})):
                if isinstance(r, dict) and r.get("providerId") is not None:
                    names[str(r["providerId"])] = f"{r.get('providerFirstName') or ''} {r.get('providerLastName') or ''}".strip()
        except Exception:
            break
    for pid in sorted(names, key=lambda x: int(x) if x.isdigit() else 0):
        print(f"  provider {pid}: {names[pid]}")
    np = c.new_patients(str(today - timedelta(days=30)), str(today))
    print(f"\n=== new patients (last 30 days): {len(np)}; with a phone: {sum(1 for p in np if p['phone'])}, "
          f"with an email: {sum(1 for p in np if p['email'])}, with neither: {sum(1 for p in np if not (p['phone'] or p['email']))}")
    for title, path, params in (
            ("operatory schedule (today)", f"/api/dso/v1/operatory/schedule/{today}", None),
            ("procedures (today)", f"/api/dso/v2/report/procedures/{today}", {"json": "true"})):
        try:
            data = c._get(path, params)
            rows = oryx_client._rows(data) or (data if isinstance(data, list) else [])
            if not rows and isinstance(data, dict):
                rows = [data]
            show(title, rows)
        except Exception as e:
            print(f"\n=== {title}: not available ({str(e)[:200]})")


if __name__ == "__main__":
    main()

"""tools/oryx_production_fields.py: the read-only check of which Oryx procedure field gives the production month.

    python test_production_fields.py

Checks the summary with made-up rows: completed procedures are added up per month for each date-looking field,
other statuses are only counted, and NOTHING that identifies a patient or a procedure is ever printed.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["OPF_CHILD"] = "1"          # import the module as the child would, without starting a clinic

sys.path.insert(0, os.path.join(HERE, "tools"))
import oryx_production_fields as opf  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


print("--- 1. a date in any shape Oryx sends becomes its month")
check("ISO date and time", opf.month_of("2026-11-03T10:15:00") == "2026-11")
check("plain ISO date", opf.month_of("2026-09-30") == "2026-09")
check("year/month/day object", opf.month_of({"year": 2026, "month": 8, "day": 1}) == "2026-08")
check("not a date", opf.month_of("Completed") is None and opf.month_of(None) is None and opf.month_of(12.5) is None)

print("--- 2. the summary")
ROWS = [
    {"id": 9001, "patientId": 777, "code": "D1110", "status": "Completed", "total": 120.0,
     "procDate": "2026-10-04", "updated": "2026-11-20T09:00:00", "patientName": "Sara Secret"},
    {"id": 9002, "patientId": 778, "code": "D2740", "status": "CompletedArchived", "total": "1,000.50",
     "procDate": {"year": 2026, "month": 11, "day": 2}, "updated": "2026-11-21T09:00:00"},
    {"id": 9003, "patientId": 779, "code": "D0120", "status": "Scheduled", "total": 80,
     "procDate": "2026-12-01", "updated": "2026-11-22T09:00:00"},
    {"id": 9004, "patientId": 780, "code": "D0150", "status": "Not Completed", "total": 95,
     "procDate": "2026-11-05", "updated": "2026-11-23T09:00:00"},
]
s = opf.summarize(ROWS)
check("row count", s["rows"] == 4)
check("every field counted", s["fields"]["procDate"] == 4 and s["fields"]["patientName"] == 1)
check("status counts and totals", s["statuses"]["Completed"] == (1, 120.0)
      and s["statuses"]["CompletedArchived"] == (1, 1000.5) and s["statuses"]["Scheduled"] == (1, 80.0))
check("completed production per month, for each date-looking field",
      s["months"]["procDate"] == {"2026-10": (1, 120.0), "2026-11": (1, 1000.5)}
      and s["months"]["updated"] == {"2026-11": (2, 1120.5)})
check("scheduled / not completed never counted as production",
      "2026-12" not in s["months"]["procDate"] and s["completed"] == (2, 1120.5))
check("non-date fields aren't treated as dates", "code" not in s["months"] and "patientName" not in s["months"])

print("--- 3. the printed report names fields, statuses, months and amounts only")
text = "\n".join(opf.report(s))
for secret in ("9001", "777", "778", "Sara", "Secret", "D1110", "D2740"):
    check(f"never prints {secret!r}", secret not in text)
check("shows the field names", "procDate" in text and "patientId" in text)
check("shows the monthly totals", "2026-11" in text and "1,000.50" in text)

if failed:
    print(f"{failed} failed")
    sys.exit(1)
print("all passed")

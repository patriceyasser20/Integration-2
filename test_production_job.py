"""Tests for production_job.py: the clinic's total production per month, from the practice system. No Oryx, no GHL.

    python test_production_job.py
"""
import json
import os
import sys
import tempfile
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import production_job as j  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


print("--- 1. the counting rule (as measured against Oryx's Production Report, Nov 28)")
ROWS = [
    {"status": "Completed", "total": 2633.10, "completedDate": {"year": 2026, "month": 10, "day": 8}},
    {"status": "Completed", "total": "1,365.90", "completedDate": {"year": 2026, "month": 10, "day": 9}},
    {"status": "CompletedArchived", "total": 498, "completedDate": "2026-09-30"},
    {"status": "CompletedArchived", "total": 453.0},                                       # no done date: not counted
    {"status": "Not Completed", "total": 3999, "completedDate": {"year": 2026, "month": 10, "day": 2}},
    {"status": "Scheduled", "total": 200, "completedDate": {"year": 2026, "month": 10, "day": 3}},
    {"status": "Inactive", "total": 50, "completedDate": "2026-10-04"},
    {"status": "Completed", "total": 75, "completedDate": "2026-07-31"},                   # before the start month
    {"status": "Completed", "total": 10, "completedDate": "2026-12-01"},                   # after today's month
    {"status": "Completed", "total": 0, "completedDate": {"year": 2026, "month": 11, "day": 1}},
    "not a row",
]
m = j.month_totals(ROWS, "2026-08-01", "2026-11-28")
check("Completed and CompletedArchived count, by the month of completedDate",
      m.get("2026-10") == {"count": 2, "total": 3999.0} and m.get("2026-09") == {"count": 1, "total": 498.0})
check("a zero-fee completed procedure is counted (count) with $0", m.get("2026-11") == {"count": 1, "total": 0.0})
check("Not Completed / Scheduled / Inactive / no date never count", sum(v["count"] for v in m.values()) == 4)
check("months before the start and after today are left out", "2026-07" not in m and "2026-12" not in m)
check("a month with nothing done is still listed, at $0", m.get("2026-08") == {"count": 0, "total": 0.0})
check("totals are rounded to cents", j.month_totals([{"status": "Completed", "total": "0.1", "completedDate": "2026-10-01"},
                                                     {"status": "Completed", "total": "0.2", "completedDate": "2026-10-02"}],
                                                    "2026-10-01", "2026-10-31")["2026-10"]["total"] == 0.3)

print("--- 2. which months are read")
check("from the 1st of the integration's start month", j.since_date("2026-08-14", "2026-11-28") == "2026-08-01")
check("no start date: the last 6 months (this one included)", j.since_date("", "2026-11-28") == "2026-06-01")
check("a start date across a year", j.since_date(None, "2026-03-10") == "2025-10-01")
check("a broken start date is treated as none", j.since_date("soon", "2026-11-28") == "2026-06-01")

print("--- 3. when it runs")
night = datetime(2026, 11, 29, j.NIGHT_HOUR, 5)
check("at start-up with no saved numbers", j.due({}, datetime(2026, 11, 28, 19, 0), startup=True))
check("at start-up with numbers older than a day",
      j.due({"updated": "2026-11-27T01:00:00"}, datetime(2026, 11, 28, 19, 0), startup=True))
check("not at start-up with fresh numbers",
      not j.due({"updated": "2026-11-28T02:00:00"}, datetime(2026, 11, 28, 19, 0), startup=True))
check("every night at the night hour", j.due({"updated": "2026-11-28T02:00:00"}, night, startup=False))
check("only once that night", not j.due({"updated": "2026-11-29T02:00:00"}, night, startup=False))
check("not during the day", not j.due({"updated": "2026-11-27T02:00:00"}, datetime(2026, 11, 29, 14, 0), startup=False))
check("a broken saved date counts as no numbers", j.due({"updated": "?"}, datetime(2026, 11, 28, 19, 0), startup=True))

print("--- 4. one run: reads the practice system, saves production.json in one step")


class FakeOryx:
    def __init__(self, rows=None, boom=False):
        self.rows, self.boom, self.asked = rows or [], boom, []

    def procedures_changed_since(self, since):
        self.asked.append(since)
        if self.boom:
            raise RuntimeError("Oryx is down")
        return self.rows


class FakeOpenDental:   # no procedures_changed_since: production isn't read for it (yet)
    pass


old = os.getcwd()
with tempfile.TemporaryDirectory() as d:
    os.chdir(d)
    try:
        fake = FakeOryx(ROWS)
        n = j.run_once(fake, "2026-08-14", datetime(2026, 11, 28, 19, 0))
        saved = json.load(open(j.FILE))
        check("asks for the procedures changed since the start month", fake.asked == ["2026-08-01"])
        check("saves every month from the start to now", n == 4 and sorted(saved["months"]) ==
              ["2026-08", "2026-09", "2026-10", "2026-11"])
        check("saves when and from what", saved["updated"] == "2026-11-28T19:00:00" and saved["since"] == "2026-08-01"
              and saved["source"])
        check("no temporary file left behind", sorted(os.listdir(d)) == [j.FILE])
        before = open(j.FILE).read()
        check("a failed read returns None and keeps the last numbers",
              j.run_once(FakeOryx(boom=True), "2026-08-14", datetime(2026, 11, 29, 2, 0)) is None
              and open(j.FILE).read() == before)
        check("a system without production reading is skipped (no file change)",
              j.run_once(FakeOpenDental(), "2026-08-14", datetime(2026, 11, 29, 2, 0)) is None
              and open(j.FILE).read() == before)
        check("an empty answer is not saved over real numbers",
              j.run_once(FakeOryx([]), "2026-08-14", datetime(2026, 11, 29, 2, 0)) is None
              and open(j.FILE).read() == before)
        check("load() reads the saved file back", j.load()["months"]["2026-10"]["total"] == 3999.0)
    finally:
        os.chdir(old)

print("--- 5. the log never shows dollar amounts (business numbers stay in the file)")
lines = []
real_log = j.log
j.log = lines.append
with tempfile.TemporaryDirectory() as d:
    os.chdir(d)
    try:
        j.run_once(FakeOryx(ROWS), "2026-08-14", datetime(2026, 11, 28, 19, 0))
        j.run_once(FakeOryx(boom=True), "2026-08-14", datetime(2026, 11, 28, 19, 0))
    finally:
        os.chdir(old)
        j.log = real_log
check("it logs what happened", any("Production" in l for l in lines) and len(lines) == 2)
check("no amounts in the log", not any("$" in l or "3999" in l or "3,999" in l for l in lines))

print("--- 6. the Oryx client lists the procedures changed since a date (read-only, every page)")
from pms.oryx import client as oc  # noqa: E402
c = object.__new__(oc.OryxClient)   # no sign-in: _get is replaced below
calls = []


def fake_get(path, params=None):
    calls.append((path, dict(params or {})))
    page = (params or {}).get("page")
    return [{"id": i} for i in range(100000)] if page == 1 else [{"id": "last"}]


c._get = fake_get
got = c.procedures_changed_since("2026-08-01")
check("reads the procedures report from that date", calls[0][0] == "/api/dso/v2/report/procedures/2026-08-01"
      and calls[0][1].get("json") == "true")
check("reads the next page while a page is full", len(calls) == 2 and calls[1][1].get("page") == 2 and len(got) == 100001)
c._get = lambda path, params=None: []
check("an empty answer is an empty list", c.procedures_changed_since("2026-08-01") == [])

print("--- 7. the server starts it (never stopping the sync) and the deploy ships it")
import ast  # noqa: E402
src = open(os.path.join(HERE, "webhook_server.py"), encoding="utf-8").read()
main = next(n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name == "main")
guarded = [t for t in ast.walk(main) if isinstance(t, ast.Try)
           and "production_job.start()" in ast.get_source_segment(src, t)]
check("webhook_server.main starts production_job inside a try", len(guarded) == 1)
sys.path.insert(0, HERE)
import prepare_deploy  # noqa: E402
check("prepare_deploy ships production_job.py", "production_job.py" in prepare_deploy.PROGRAM_FILES)

if failed:
    print(f"{failed} failed")
    sys.exit(1)
print("all passed")

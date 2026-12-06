"""Tests for the cohort count (cohort_job.py): patient value by acquisition month (no network, no real clinic).

    python test_cohort_job.py
"""
import json
import os
import tempfile
from datetime import datetime

import config

WORK = tempfile.mkdtemp()
os.chdir(WORK)
config.COHORT_SINCE = "2025-01-01"
config.ORYX_PATIENTS_SINCE = "2024-01-01"
import cohort_job as cj  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


def proc(pid, pnum, day, total, wo=0, status="Completed"):
    y, m, d = map(int, day.split("-"))
    return {"id": pid, "patientId": pnum, "status": status, "total": total, "writeOff": wo,
            "completedDate": {"year": y, "month": m, "day": d}}


def apt(pnum, day, status="Checked out complete"):
    y, m, d = map(int, day.split("-"))
    return {"patientId": pnum, "status": status, "date": {"year": y, "month": m, "day": d}}


class FakeOryx:
    """Answers the procedures and appointments reports the way Oryx does (lists of rows)."""
    def __init__(self, procs, apts):
        self.procs, self.apts, self.calls = procs, apts, []

    def procedures_changed_since(self, since):
        return self.procs

    def _get(self, path, params=None):
        self.calls.append(path)
        if "/report/procedures/" in path:
            return self.procs
        if "/report/appointments/" in path:
            a, b = path.rstrip("/").split("/")[-2:]
            return [r for r in self.apts if a <= f"{r['date']['year']:04d}-{r['date']['month']:02d}-{r['date']['day']:02d}" <= b]
        return []


# patient 1: existing (first visit 2024); patient 2: new in March 2025 (first visit); patient 3: marketing lead in
# April 2025 (already seen once in 2024: the lead's day counts); patient 4: a cancelled first appointment, then a
# real one in March 2025.
# patient 5: a marketing lead in April 2025 not seen yet; patient 6: a marketing lead in March 2025 first seen in May.
APTS = [apt(1, "2024-05-02"), apt(2, "2025-03-04"), apt(3, "2024-08-10"), apt(4, "2025-02-01", "Cancelled"),
        apt(4, "2025-03-20"), apt(6, "2025-05-03")]
PROCS = [proc("a", 1, "2025-03-10", 500), proc("b", 2, "2025-03-04", 300, wo=50), proc("c", 2, "2025-04-15", 1000),
         proc("d", 3, "2025-04-20", 2000), proc("e", 3, "2025-05-02", 400), proc("f", 4, "2025-03-20", 100),
         proc("g", 2, "2025-04-16", 999, status="Not Completed"), proc("h", 1, "2024-12-01", 777)]
with open("contact_map.json", "w") as f:
    json.dump({"CONTACT3": {"status": "new", "pat_num": 3, "since": "2025-04-18"},
               "CONTACT5": {"status": "new", "pat_num": 5, "since": "2025-04-22"},
               "CONTACT6": {"status": "new", "pat_num": 6, "since": "2025-03-15"},
               "CONTACT9": {"status": "existing", "pat_num": 1}}, f)
with open("win_dates.json", "w") as f:
    json.dump({"CONTACT3": {"lead": "2025-04-12"}}, f)

print("--- 1. the first full count")
client = FakeOryx(PROCS, APTS)
NOW = datetime(2025, 5, 10, 5, 0)          # a Saturday night
check("saved", cj.run_once(client, NOW) is True)
d = json.load(open("cohorts.json"))
m = d["months"]
check("months from the start date to this month", list(m) == ["2025-01", "2025-02", "2025-03", "2025-04", "2025-05"])
check("March: patient 2 and 4 are new that month (net of write-off), patient 1 is existing",
      m["2025-03"]["new"]["other"] == 350.0 and m["2025-03"]["existing"] == 500.0 and m["2025-03"]["total"] == 850.0)
check("April: patient 2 is acquired earlier, patient 3 is a new marketing patient (the lead's day, not 2024)",
      m["2025-04"]["earlier"]["other"] == 1000.0 and m["2025-04"]["new"]["marketing"] == 2000.0)
check("May: patient 3 is acquired earlier, as marketing", m["2025-05"]["earlier"]["marketing"] == 400.0)
check("a procedure that isn't completed, or done before the start, isn't counted",
      m["2025-04"]["total"] == 3000.0 and "2024-12" not in m)
c = d["cohorts"]
check("March cohort: 2 patients (a cancelled appointment isn't a first visit), their production by month",
      c["2025-03"]["patients"] == {"marketing": 0, "other": 2}
      and c["2025-03"]["production"] == {"2025-03": {"marketing": 0.0, "other": 350.0}, "2025-04": {"marketing": 0.0, "other": 1000.0}})
check("April cohort: the marketing lead", c["2025-04"]["patients"] == {"marketing": 1, "other": 0}
      and c["2025-04"]["production"]["2025-05"]["marketing"] == 400.0)
check("a marketing lead not seen yet: waiting in the lead's month, not a patient",
      c["2025-04"]["waiting"] == {"marketing": 1} and c["2025-04"]["patients"]["marketing"] == 1)
check("a marketing lead counts from its first visit since the lead (March lead, seen in May)",
      c["2025-05"]["patients"] == {"marketing": 1, "other": 0} and c["2025-03"]["waiting"] == {"marketing": 0}
      and c["2025-03"]["patients"] == {"marketing": 0, "other": 2})
text = open("cohorts.json").read()
check("no patient ids or contact ids in the saved numbers", "CONTACT" not in text and '"patients": {"1"' not in text
      and "patientId" not in text)
check("first visits are kept for the next nights", json.load(open("first_visits.json"))["2"] == "2025-03-04")

print("--- 2. a night later: only what changed is read, an edited procedure replaces the old one")
client.procs = [proc("c", 2, "2025-04-15", 1200), proc("e", 3, "2025-05-02", 400, status="Not Completed")]
check("saved again", cj.run_once(client, datetime(2025, 5, 12, 5, 0)) is True)   # a Monday: not a full read
d2 = json.load(open("cohorts.json"))
check("the procedures read since the last read minus 3 days", any("/report/procedures/2025-05-07" in p for p in client.calls))
check("the edited fee counts, the one no longer completed is gone, the rest stays",
      d2["months"]["2025-04"]["earlier"]["other"] == 1200.0 and d2["months"]["2025-05"]["total"] == 0.0
      and d2["months"]["2025-03"]["total"] == 850.0)

print("--- 3. due: start-up when missing or old; then once a night at 5")
check("start-up with nothing saved", cj.due({}, NOW, True))
check("not at 4 am", not cj.due({"updated": "2025-05-09T05:00:00", "version": cj.VERSION}, datetime(2025, 5, 10, 4, 0), False))
check("at 5 am once", cj.due({"updated": "2025-05-09T05:00:00", "version": cj.VERSION}, datetime(2025, 5, 10, 5, 3), False))

print("--- 4. not Oryx: skipped")
class Other:
    pass
check("a practice system without the procedures report is skipped", cj.run_once(Other(), NOW) is None)

print()
print("ALL PASSED" if not failed else f"{failed} FAILED")
raise SystemExit(1 if failed else 0)

"""SCHEDULER_BREAKS: times never offered on a weekday (a lunch break), whether that day's hours come from
SCHEDULER_HOURS or from the Open Dental schedule (Dec 2: Aroma's Saturdays follow Open Dental, 9 AM - 2 PM,
but 12 - 1 is lunch). No network.

    python test_breaks.py
"""
import os
import sys
from datetime import date, datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import config  # noqa: E402
import envconfig  # noqa: E402
import scheduler  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


SAT, MON = date(2026, 12, 5), date(2026, 12, 7)
config.PMS = "opendental"
config.SCHEDULER_HOURS = {0: [("09:00", "17:00")]}
config.SCHEDULER_OD_SCHEDULE_DAYS = [5]
scheduler._od_windows = lambda day: [(540, 840)]          # Open Dental: Saturday 9 AM - 2 PM
config.SCHEDULER_BREAKS = {}
check("no breaks: the hours as before", scheduler._windows(SAT) == [(540, 840)] and scheduler._windows(MON) == [(540, 1020)])
envconfig.apply({"CFG_SCHEDULER_BREAKS": '{"5": [["12:00", "13:00"]], "0": [["12:00", "13:00"]]}'})
check("the setting is read from the clinic's file (day numbers become numbers)",
      {d: [list(x) for x in v] for d, v in config.SCHEDULER_BREAKS.items()} == {5: [["12:00", "13:00"]], 0: [["12:00", "13:00"]]})
check("Saturday from Open Dental, 9-2, lunch 12-1 taken out: 9-12 and 1-2", scheduler._windows(SAT) == [(540, 720), (780, 840)])
check("a weekday from the file, 9-5, lunch 12-1 taken out: 9-12 and 1-5", scheduler._windows(MON) == [(540, 720), (780, 1020)])
config.SCHEDULER_STEP_MINUTES, config.SCHEDULER_CLOSED_DATES = 60, []
starts = [c.strftime("%H:%M") for c in scheduler._candidates(SAT, 60, datetime.min)]
check("Saturday's 60-minute times: 9, 10, 11 and 1 (nothing at 12, nothing running into lunch)",
      starts == ["09:00", "10:00", "11:00", "13:00"])
config.SCHEDULER_BREAKS = {5: [["11:30", "12:30"]]}
check("a break inside a span splits it; a span shorter than the visit offers nothing there",
      scheduler._windows(SAT) == [(540, 690), (750, 840)]
      and [c.strftime("%H:%M") for c in scheduler._candidates(SAT, 60, datetime.min)] == ["09:00", "10:00", "12:30"])
config.SCHEDULER_BREAKS = {5: [["08:00", "15:00"]]}
check("a break covering the whole day: closed that day", scheduler._windows(SAT) == [])
config.SCHEDULER_BREAKS = {5: [["bad", "13:00"]]}
check("a badly written break is ignored (the hours stand), never an error", scheduler._windows(SAT) == [(540, 840)])
config.SCHEDULER_BREAKS = {}

if failed:
    print(f"{failed} failed")
    sys.exit(1)
print("all passed")

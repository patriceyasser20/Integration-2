"""(Dec 28, Aroma) Saving a booking form never changes what happens to double bookings in the clinic's OTHER chairs.
Aroma: double booking allowed in the whole clinic, two chairs bookable online. "Save form" wrote a list of those two chairs,
every other chair stopped allowing it, and the front desk's appointments there went to the Unscheduled List, again and again.
    python test_other_chairs_double.py"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.chdir(tempfile.mkdtemp())
import config  # noqa: E402
import config_defaults  # noqa: E402
for _k in dir(config_defaults):
    if _k.isupper():
        setattr(config, _k, getattr(config_defaults, _k))
import calendar_sync as cs  # noqa: E402
import chair_rules  # noqa: E402
import handlers  # noqa: E402
from dashboard import booking  # noqa: E402

fails = []
cs.log = handlers.log = lambda m: None


def check(name, ok):
    print(("PASS " if ok else "FAIL ") + name)
    if not ok:
        fails.append(name)


MAP = [{"op": 3, "ghl_calendar_id": "NP"}, {"op": 2, "ghl_calendar_id": "EM"},
       {"op": 9, "ghl_calendar_id": "OFF", "online": False}, {"op": "*", "ghl_calendar_id": "ALL", "online": False}]


def setting(ops, allowed=True, chairs=None):
    config.CALENDAR_MAP, config.PREVENT_DOUBLE_BOOKING = MAP, not allowed
    config.DOUBLE_BOOK_OPS, config.DOUBLE_BOOK_CHAIRS = ops, chairs


class OD:
    """Two appointments at the same time in each of the chairs given, the second one made later."""
    def __init__(self, *ops, same_patient=False):
        self.a = {}
        for i, op in enumerate(ops):
            for j in (0, 1):
                n = 100 * (i + 1) + j
                self.a[n] = {"AptNum": n, "PatNum": n, "Op": op, "AptStatus": "Scheduled",
                             "AptDateTime": f"{DAY} {9 + i:02d}:{j * 30:02d}:00", "Pattern": "X" * 12}
        self.gone = []

    def get_appointments(self, **k):
        return [dict(x) for x in self.a.values() if k.get("offset", 0) == 0]

    def get_appointment(self, n):
        return dict(self.a[int(n)])

    def break_appointment(self, n, **k):
        self.a[int(n)]["AptStatus"] = "UnschedList"
        self.gone.append(int(n))


DAY = (cs.clinic_time.today() + __import__("datetime").timedelta(days=5)).isoformat()

print("--- the clinic allows double booking; its form was saved with both online chairs on (Aroma)")
setting(["2", "3"])
od = OD(1, 2, 3, 5, 9)
check("the 15-minute clean-up takes nothing off the schedule, in any chair", cs.overlap_sweep(od, None) == 0 and od.gone == [])
check("an edit in Open Dental takes nothing off either", not any(cs.od_overlap_guard(n, od, None) for n in list(od.a)) and od.gone == [])
check("nothing to clean up: it isn't even looked for", not chair_rules.any_guarded())
setting(["2", "3"], chairs=["2", "3"])
check("...the same once the form page also saves which chairs it showed", chair_rules.double_ok(5) and chair_rules.double_ok(9)
      and not chair_rules.any_guarded())

print("--- one online chair switched off on the form")
setting(["3"], chairs=["2", "3"])
od = OD(2, 3, 5)
check("only that chair is looked at, and nothing is taken off there either (test_clinic_appointments_stay.py)",
      cs.overlap_sweep(od, None) == 0 and od.gone == [] and not chair_rules.double_ok(2) and chair_rules.double_ok(5))
setting(["3"])
check("...also with a list saved before today", not chair_rules.double_ok(2) and chair_rules.double_ok(3) and chair_rules.double_ok(5)
      and chair_rules.any_guarded())

print("--- a chair put online later, that nobody chose anything for")
MAP[2]["online"] = True
setting(["2", "3"], chairs=["2", "3"])
check("it keeps the clinic's one switch until somebody chooses", chair_rules.double_ok(9) and not chair_rules.any_guarded())
MAP[2]["online"] = False

print("--- the clinic doesn't allow double booking")
setting(["3"], allowed=False, chairs=["2", "3"])
check("its other chairs are looked at as before; the chair switched on isn't",
      not chair_rules.double_ok(5) and not chair_rules.double_ok(2) and chair_rules.double_ok(3) and chair_rules.any_guarded())
setting(None, allowed=False)
check("no list: no chair", not chair_rules.double_ok(3) and chair_rules.any_guarded() and not chair_rules.any_double())
setting(None)
check("no list, allowed: every chair", chair_rules.double_ok(3) and chair_rules.double_ok(5) and not chair_rules.any_guarded()
      and chair_rules.any_double())

print("--- the dashboard shows the same as the sync does")
same = True
for allowed in (True, False):
    for ops in (None, [], ["3"], ["2", "3"]):
        for chairs in (None, ["2", "3"]):
            setting(ops, allowed, chairs)
            cur = {"dbl_ops": ops, "dbl_chairs": chairs, "bookable": ["3", "2"], "double": allowed}
            same = same and all(booking.dbl_now(cur, op) == chair_rules.double_ok(op) for op in ("2", "3", "5", "9"))
check("every combination", same)

print("\n" + ("all passed" if not fails else f"{len(fails)} FAILED"))
sys.exit(1 if fails else 0)

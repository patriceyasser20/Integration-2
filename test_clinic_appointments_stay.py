"""(Dec 28, Aroma) The clinic's own appointments are never taken off its schedule because they share a time with another one,
whatever its settings say. Only an online booking our server itself made can be, and only when the front desk took its time
while it was being saved (test_waiting_booking.py, 10 to 13). An online booking and another appointment at one time are only
said on the Problems page, in a chair that doesn't allow double booking.
    python test_clinic_appointments_stay.py"""
import os
import random
import sys
import tempfile
from datetime import timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.chdir(tempfile.mkdtemp())
import config  # noqa: E402
import config_defaults  # noqa: E402
for _k in dir(config_defaults):
    if _k.isupper():
        setattr(config, _k, getattr(config_defaults, _k))
import calendar_sync as cs  # noqa: E402
import handlers  # noqa: E402
import problem_help  # noqa: E402
import problems  # noqa: E402

fails = []
cs.log = handlers.log = lambda m: None
config.CALENDAR_MAP = [{"op": 1, "ghl_calendar_id": "C1"}, {"op": 2, "ghl_calendar_id": "C2"}]


def check(name, ok):
    print(("PASS " if ok else "FAIL ") + name)
    if not ok:
        fails.append(name)


def setting(allowed=False, ops=None, chairs=None):
    config.PREVENT_DOUBLE_BOOKING, config.DOUBLE_BOOK_OPS, config.DOUBLE_BOOK_CHAIRS = not allowed, ops, chairs


DAY = cs.clinic_time.today() + timedelta(days=5)


def apt(n, at="09:00", op=1, pat=None, day=DAY, **more):
    return dict({"AptNum": n, "PatNum": pat or 1000 + n, "Op": op, "AptStatus": "Scheduled", "Pattern": "X" * 12,
                 "AptDateTime": f"{day.isoformat()} {at}:00"}, **more)


class OD:
    def __init__(self, *appts):
        self.a, self.gone, self.asked_names = {x["AptNum"]: x for x in appts}, [], 0

    def get_appointments(self, date_start=None, date_end=None, offset=0, **k):
        return [dict(x) for x in self.a.values() if date_start <= x["AptDateTime"][:10] <= date_end] if not offset else []

    def get_appointment(self, n):
        return dict(self.a[int(n)])

    def get_patient(self, n):
        self.asked_names += 1
        return {"PatNum": n, "FName": "Olive", "LName": f"Online{n}"}

    def break_appointment(self, n, **k):
        self.a[int(n)]["AptStatus"] = "UnschedList"
        self.gone.append(int(n))


def links(**to):
    """GHL bookings and their appointments: E1=(101, True) = made by our server."""
    st = cs._state()
    st["ghl"] = {ev: dict({"apt_num": n, "calendar_id": "C1", "start": "", "end": "", "status": "confirmed"}, **({"ours": True} if ours else {}))
                 for ev, (n, ours) in to.items()}
    cs._save(cs.BLOCKS_FILE, st)


def everything(od):
    """What the server does all day: every appointment is heard about, in both orders, and the clean-up runs."""
    for n in list(od.a) + list(reversed(od.a)):
        cs.od_overlap_guard(n, od, None)
    return cs.overlap_sweep(od, None)


def shared():
    return {k: v for k, v in problems._load().items() if v.get("kind") == "double_booked"}


print("--- the clinic's own appointments, with double booking NOT allowed anywhere (the setting that did the harm)")
setting(allowed=False)
links()
od = OD(apt(1), apt(2, "09:30"), apt(3, "09:15", op=2, pat=1001))
check("two patients in one chair, and one patient in two chairs: all stay", everything(od) == 0 and od.gone == [])
check("...and nobody is bothered about it", shared() == {})
setting(allowed=True, ops=["2"], chairs=["1", "2"])
check("the same with one chair switched off on the form page", everything(od) == 0 and od.gone == [])

print("--- an online booking and the clinic's own appointment")
setting(allowed=False)
links(E1=(1, True))
od = OD(apt(1), apt(2, "09:30"))
check("the front desk books next to it: both stay", everything(od) == 0 and od.gone == [])
got = shared()
check("the Problems page says it once, with the online patient's name", list(got) == ["double_booked:E1"]
      and got["double_booked:E1"]["patient"]["name"] == "Olive Online1001" and got["double_booked:E1"]["count"] == 1 and od.asked_names == 1)
check("...without the name in the text", "Olive" not in got["double_booked:E1"]["text"])
everything(od)
check("...and not again every 15 minutes (so 'Mark resolved' keeps it away)", shared() == got)
od.a[2]["AptDateTime"] = f"{DAY} 14:00:00"
everything(od)
check("one of them gets another time: the entry goes away", shared() == {})
links(E1=(2, True))
od = OD(apt(1), apt(2, "09:30"))
check("the front desk moves the online one onto a taken time: it stays there", everything(od) == 0 and od.gone == [])
check("...and it's said", list(shared()) == ["double_booked:E1"])
od.a[1]["AptStatus"] = "Broken"
cs.overlap_sweep(od, None)
check("the other one is cancelled: the entry goes away", shared() == {})
links(E1=(1, True))
od = OD(apt(1), apt(2, "09:15", op=2, pat=1001))
check("the online patient also gets a visit in another chair then: stays, and it's nothing to report", everything(od) == 0 and od.gone == [] and not shared())
cs.od_overlap_guard(2, od, None)
check("...also right when it's made", not shared())
setting(allowed=False, ops=["1"], chairs=["1", "2"])
od = OD(apt(1), apt(2, "09:30"))
check("a chair that allows double booking: nothing to report", everything(od) == 0 and od.gone == [] and not shared())
setting(allowed=False)
far = DAY + timedelta(days=100)
od = OD(apt(1, day=far), apt(2, "09:30", day=far))
cs.od_overlap_guard(2, od, None)
check("far ahead: said when it's made, and the clean-up (60 days) doesn't take it back", len(shared()) == 1 and cs.overlap_sweep(od, None) == 0
      and len(shared()) == 1)
setting(allowed=True)
cs.overlap_sweep(od, None)
check("the clinic allows double booking from now on: the entry goes away", shared() == {})
setting(allowed=False)

print("--- the words on the Problems page")
h = problem_help.explain({"kind": "double_booked", "text": "x", "about": {"when": f"{DAY} 09:00"}})
check(h["what"], "9:00 AM" in h["what"] and "nothing was moved" in h["why"].lower() and h["who"] == "clinic" and "purpose" in h["todo"])

print("--- only our own booking gives way, never one the clinic typed in")
for ours in (True, False):
    links(E1=(2, ours))
    st = cs._state(); st["ghl"]["E1"].update({"yields": True, "contact": "CX"}); cs._save(cs.BLOCKS_FILE, st)
    od = OD(apt(1), apt(2, "09:30"))
    cs.od_overlap_guard(1, od, type("G", (), {"set_calendar_appointment_status": lambda *a: None, "get_contact": lambda *a: {}})())
    check("made by our server: it goes" if ours else "not known to be ours: it stays", od.gone == ([2] if ours else []))

print("--- 400 made-up schedules, any settings: nothing leaves the schedule")
rnd, bad = random.Random(28), 0
for _ in range(400):
    chairs = rnd.choice([None, [], ["1"], ["1", "2"]])
    setting(rnd.random() < 0.5, rnd.choice([None, [], ["1"], ["2"], ["1", "2"]]), chairs)
    od = OD(*[apt(n, f"{rnd.randint(8, 10):02d}:{rnd.choice((0, 15, 30, 45)):02d}", op=rnd.choice((1, 2, 5)), pat=rnd.choice((7, 8, 9)))
              for n in range(1, 8)])
    links(E1=(rnd.randint(1, 7), True), E2=(rnd.randint(1, 7), False))
    everything(od)
    bad += len(od.gone)
check("none did", bad == 0)

print("\n" + ("all passed" if not fails else f"{len(fails)} FAILED"))
sys.exit(1 if fails else 0)

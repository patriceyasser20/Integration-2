"""Dec 23: a clinic's times are only ever compared with the CLINIC'S clock, wherever the program runs.

A 3:30 PM booking in Toronto was refused as "in the past" because the computer doing it was on Cairo time. The server had
the same mistake the other way round: it runs on UTC, 4 or 5 hours ahead of Toronto, so an appointment in the next hours
counted as over (an online booking on a taken time this afternoon wasn't caught, one broken without a label before its time was a
No Show, a card's new date booked a second appointment instead of moving the first), and after 7 or 8 PM "today" was
already tomorrow. Everything asks clinic_time now.

Run:  python test_clinic_clock.py     (any time of day, on a computer in any time zone)
"""
import json
import os
import re
import sys
import tempfile
import time
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
TMP = tempfile.mkdtemp()
os.environ.update(DATA_ROOT=TMP, DASHBOARD_DIR=os.path.join(TMP, "dashboard"), DASHBOARD_SECRET_KEY="x" * 40,
                  DASHBOARD_INSECURE_COOKIES="1", DASHBOARD_CLINICS="west,east")
for name in ("DASHBOARD_TIMEZONE", "GHL_TIMEZONE"):
    os.environ.pop(name, None)
LIKE_RENDER = hasattr(time, "tzset") and not os.environ.get("CLOCK_TEST_KEEP_TZ")
if LIKE_RENDER:
    os.environ["TZ"] = "UTC"               # like Render
    time.tzset()

import config  # noqa: E402
import handlers  # noqa: E402
import calendar_sync as cs  # noqa: E402
import card_value  # noqa: E402
import catchup  # noqa: E402
import patient_status  # noqa: E402

failed = 0


def check(what, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + what)
    failed += 0 if ok else 1


handlers.log = cs.log = lambda m: None
handlers.MAP_FILE = os.path.join(TMP, "apt_map.json")
handlers.CONTACTS_FILE = os.path.join(TMP, "contact_map.json")
cs.BLOCKS_FILE = os.path.join(TMP, "block_map.json")
config.PREVENT_DOUBLE_BOOKING, config.DOUBLE_BOOK_OPS = True, None
config.NOSHOW_IF_BROKEN_AFTER_START = True
config.PMS = "opendental"

# A zone at least 9 hours behind this computer, so "in 3 hours at the clinic" is over by this computer's clock; and one
# where it is another DAY right now (somewhere it always is: these two zones are 25 hours apart).
BEHIND = "Pacific/Pago_Pago"               # UTC-11
AHEAD = "Pacific/Kiritimati"               # UTC+14
OTHER_DAY = next(z for z in (BEHIND, AHEAD) if datetime.now(ZoneInfo(z)).date() != date.today())


def clinic_in(zone):
    config.GHL_TIMEZONE, config.GHL_TIMEZONE_OFFSET = zone, "+00:00"
    return datetime.now(ZoneInfo(zone)).replace(tzinfo=None, microsecond=0)


def text(t):
    return t.strftime("%Y-%m-%d %H:%M:%S")


class OD:
    def __init__(self, *appts, procs=()):
        self.appts, self.procs, self.broken, self.asked = {a["AptNum"]: a for a in appts}, list(procs), [], []

    def get_appointments(self, date_start=None, date_end=None, offset=0, pat_num=None):
        self.asked.append((date_start, date_end))
        return [a for a in self.appts.values() if date_start <= a["AptDateTime"][:10] <= date_end] if not offset else []

    def get_appointment(self, n):
        return self.appts[int(n)]

    def get_patient_procedures(self, pat):
        return self.procs

    def break_appointment(self, n, send_to_unscheduled_list=None, break_type=None):
        self.broken.append(n)
        self.appts[n]["AptStatus"] = "Broken"


def apt(n, start, pat=1, op=1):
    return {"AptNum": n, "PatNum": pat, "AptDateTime": text(start), "Op": op, "Pattern": "X" * 6, "AptStatus": "Scheduled"}


print("--- 1. an online booking that must leave its time to the front desk's, for later today (it was only seen from tomorrow on)")


class Quiet:
    def set_calendar_appointment_status(self, *a): pass
    def get_contact(self, c): return {}


def ours_gives_way():
    """Appointment 2 is an online booking of ours, and the front desk took its time while it was being saved."""
    cs._save(cs.BLOCKS_FILE, {"od": {}, "ghl": {"E": {"apt_num": 2, "calendar_id": "C", "start": "", "end": "", "ours": True, "yields": True}}})


ours_gives_way()
now = clinic_in(BEHIND)
if LIKE_RENDER:
    check("(the test's own times: later at the clinic, already over on this computer's clock)",
          now + timedelta(hours=4) < datetime.now())
soon = now + timedelta(hours=3)
if (soon + timedelta(minutes=10)).date() != soon.date():
    soon += timedelta(minutes=30)          # not across midnight there: no clinic books that (it failed 10 minutes a day)
od = OD(apt(1, soon, 1), apt(2, soon + timedelta(minutes=10), 2))
check("3 hours from now: sent to the Unscheduled List",
      cs.od_overlap_guard(2, od, Quiet()) is True and od.broken == [2])
od = OD(apt(1, soon, 1), apt(2, soon, 2))
ours_gives_way()
check("the 15-minute check finds it too", cs.overlap_sweep(od, Quiet()) == 1 and od.broken == [2])
check("...asking from the clinic's own today", od.asked[0][0] == now.strftime("%Y-%m-%d"))
over = now - timedelta(hours=3)
ours_gives_way()
od = OD(apt(1, over, 1), apt(2, over, 2))
check("one that is over stays as it is", cs.od_overlap_guard(2, od, None) is False and cs.overlap_sweep(od, None) == 0
      and od.broken == [])
ahead_now = clinic_in(AHEAD)
if ahead_now - timedelta(hours=3) > datetime.now():
    od = OD(apt(1, ahead_now - timedelta(hours=3), 1), apt(2, ahead_now - timedelta(hours=3), 2))
    check("...also when the clinic's clock is ahead of this computer's",
          cs.od_overlap_guard(2, od, None) is False and od.broken == [])

print("--- 2. broken without a label: before its time it's a cancellation, after it a No Show")
told = []
handlers.ON_MISSED[:], handlers.ON_CANCELLED[:] = [lambda n, g: told.append("missed")], [lambda n, g: told.append("cancelled")]
handlers._mark_no_show = lambda n, g, why: True
for when, want in ((3, "cancelled"), (-3, "missed")):
    now = clinic_in(BEHIND)
    told.clear()
    json.dump({"7": {"pat_num": 1, "datetime": text(now + timedelta(hours=when))}}, open(handlers.MAP_FILE, "w"))
    handlers.no_show_from_break(7, OD(), None, final=True)
    check(f"{abs(when)} hours {'before' if when > 0 else 'after'} its start: {want}", told == [want])

print("--- 3. a card's appointment isn't 'over' before the clinic's clock says so")
now = clinic_in(BEHIND)
check("3 hours from now: not over", card_value._is_past({"datetime": text(now + timedelta(hours=3))}) is False)
check("3 hours ago: over", card_value._is_past({"datetime": text(now - timedelta(hours=3))}) is True)

print("--- 4. 'today' is the clinic's today")
here = clinic_in(OTHER_DAY).strftime("%Y-%m-%d")
check("(the test's own days: another day at the clinic than on this computer)", here != date.today().isoformat())
json.dump({}, open(handlers.CONTACTS_FILE, "w"))
handlers.remember_status = lambda *a, **k: None
handlers._od_contact_status("C1", 5, {}, has_card=True)
check("the day a lead became a patient", handlers.load_contacts()["C1"].get("since") == here)
json.dump({}, open(handlers.CONTACTS_FILE, "w"))


class Tagged:
    def get_contact(self, cid):
        return {"tags": ["x"]}


patient_status._tagged_statuses = lambda tags: {"new"}
patient_status._merge_status = lambda local, tagged: "new"
patient_status.remember_status = lambda *a, **k: None
patient_status.contact_status(Tagged(), "C2")
check("...and when it is read back from GHL", handlers.load_contacts()["C2"].get("since") == here)
od = OD()
handlers._has_upcoming_appointment(od, 1)
check("'has a coming appointment' looks from the clinic's today", od.asked[0][0] == here)
broken_today = [{"ProcCode": handlers.MISSED_CODE, "ProcNum": 3, "ProcDate": here}]
json.dump({"8": {"pat_num": 1, "datetime": here + " 09:00:00"}}, open(handlers.MAP_FILE, "w"))
told.clear()
handlers.no_show_from_break(8, OD(procs=broken_today), None)
check("a Missed label written today counts", told == ["missed"])
od = OD()
catchup.handlers.synced_apt_nums = lambda: set()
try:
    catchup.catch_up(od, None)
except Exception:
    pass
yesterday = (date.fromisoformat(here) - timedelta(days=1)).isoformat()
check("the catch-up at start looks from the clinic's yesterday", od.asked[0][0] == yesterday)

print("--- 5. Oryx: today's No Show is given with the clinic's day")
from pms.oryx.client import OryxClient  # noqa: E402

ox = OryxClient.__new__(OryxClient)
ox._apts = {"1": {"AptNum": 1, "PatNum": 5, "AptStatus": "Broken", "OryxStatus": "No Show"}}
check("the day", ox.get_patient_procedures(5)[0]["ProcDate"] == here)

print("--- 6. the dashboard shows each clinic by its own clock")
from dashboard import clinics, ghl_overview  # noqa: E402

ZONES = {"west": BEHIND, "east": AHEAD}
clinics.PROBE = lambda cid: {"system": "Open Dental", "system_key": "opendental",
                             "settings": {"GHL_TIMEZONE": {"secret": False, "value": ZONES[cid]}}}
for cid, zone in ZONES.items():
    os.makedirs(os.path.join(TMP, cid), exist_ok=True)
    t = datetime.now(ZoneInfo(zone))
    json.dump([{"when": (t + timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M"), "type": "Exam", "name": "A"} for h in (2, -2)],
              open(os.path.join(TMP, cid, "bookings.json"), "w"))
    check(f"{cid}: a booking in 2 hours is Upcoming, one 2 hours ago Complete",
          [r["status"] for r in clinics.bookings(cid)["rows"]] == ["upcoming", "complete"])
    monday = (t.date() - timedelta(days=t.weekday())).isoformat()
    check(f"{cid}: this week is the clinic's week", clinics.appointments(cid)["this_week"] == monday
          and ghl_overview.appointments(cid)["this_week"] == monday)
    check(f"{cid}: its today", clinics.clinic_today(cid) == t.date())
check("a clinic whose settings can't be read: the shared zone, never an error",
      clinics.clinic_today("nobody") == datetime.now(ZoneInfo("America/Toronto")).date())

print("--- 7. the clock itself")
import clinic_time  # noqa: E402

clinic_in("America/Toronto")
near = lambda a, b: abs((a - b).total_seconds()) < 5  # noqa: E731
check("Toronto", near(clinic_time.now(), datetime.now(ZoneInfo("America/Toronto")).replace(tzinfo=None)))
config.GHL_TIMEZONE, config.GHL_TIMEZONE_OFFSET = "", "-05:30"
check("a fixed offset instead of a name", near(clinic_time.now(), datetime.now(ZoneInfo("UTC")).replace(tzinfo=None) - timedelta(hours=5.5)))
check("the calendar and the booking form use the same one",
      near(cs._now_local(), clinic_time.now()) and near(__import__("scheduler")._now(), clinic_time.now()))
clinic_in("America/Toronto")
winter, summer = (datetime(2026, m, 15, 12, tzinfo=cs._tz()).utcoffset() for m in (1, 7))
check("summer and winter time", (winter, summer) == (timedelta(hours=-5), timedelta(hours=-4)))

print("--- 8. nothing goes back to the computer's own clock")
SYNC = ("handlers", "calendar_sync", "card_value", "payments", "patient_status", "catchup", "scheduler", "booking_card",
        "reverse_sync", "clinic_registry")
bad = []
for name in SYNC:
    for i, line in enumerate(open(os.path.join(HERE, name + ".py"), encoding="utf-8"), 1):
        code = line.split("#")[0]
        if re.search(r"datetime\.now\(\)|date\.today\(\)|time\.localtime\(\)", code) and "print(f\"[" not in code:
            bad.append(f"{name}.py {i}")
check(f"no 'now' or 'today' of the computer itself in the sync's files {bad or ''}", not bad)
bad = [f"{f} {i}" for f in ("clinics", "feed", "ghl_overview", "app")
       for i, line in enumerate(open(os.path.join(HERE, "dashboard", f + ".py"), encoding="utf-8"), 1)
       if re.search(r"date\.today\(\)|time\.strftime\(\"%Y-%m-%d\"\)|time\.strftime\(\"%Y-%m-%dT", line.split("#")[0])]
check(f"...nor on the dashboard's clinic pages {bad or ''}", not bad)
check("the new file goes to the server", "\"clinic_time.py\"" in open(os.path.join(HERE, "prepare_deploy.py"), encoding="utf-8").read())

print("ALL CLINIC CLOCK CHECKS PASSED" if not failed else f"{failed} failed")
sys.exit(1 if failed else 0)

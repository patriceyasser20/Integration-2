"""Dec 27 (Patrice: "why times changes?"): a clinic was started on the wrong time zone (Chicago, the clinic is in Toronto), so
GHL showed 9:00 as 10:00. Putting the zone right must move the times in GHL, and never an appointment in Open Dental:
the clinic's clock times are right there. No network.   python test_zone_change.py"""
import datetime
import os

HERE = os.path.dirname(os.path.abspath(__file__))
exec(open(os.path.join(HERE, "test_calendar.py"), encoding="utf-8").read().split("od, ghl = OD(), GHL()")[0])
config.GHL_TIMEZONE_OFFSET = "+00:00"
failed = 0


class GHL(GHL):
    def update_block_slot(self, bid, *a, **k):      # like GHL: a slot that was deleted can't be updated
        if bid not in self.blocks:
            raise http404()
        return super().update_block_slot(bid, *a, **k)


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


def zone(name):
    config.GHL_TIMEZONE = name


def clock(iso, name="America/Toronto"):
    """What GHL shows a viewer in that zone."""
    from zoneinfo import ZoneInfo
    return datetime.datetime.fromisoformat(iso).astimezone(ZoneInfo(name)).strftime("%Y-%m-%d %H:%M")


def appt(n, when, op=1, pat=10):
    od.appts[n] = {"AptNum": n, "PatNum": pat, "AptDateTime": when, "Op": op, "Pattern": "X" * 6, "AptStatus": "Scheduled"}


def fresh():
    """A clinic on Chicago: a front desk appointment at 9:00 and a GHL booking that is 9:30 in Open Dental."""
    global od, ghl, D
    if os.path.exists(cs.BLOCKS_FILE):
        os.remove(cs.BLOCKS_FILE)
    od, ghl = OD(), GHL()
    D = (datetime.date.today() + datetime.timedelta(days=3)).isoformat()
    zone("America/Chicago")
    appt(1, f"{D} 09:00:00")
    cs.catch_up(od, ghl)
    ghl.events["E1"] = ev("CY", "CAL1", f"{D}T09:30:00-06:00" if D[5:7] not in SUMMER else f"{D}T09:30:00-05:00",
                          f"{D}T10:00:00-06:00" if D[5:7] not in SUMMER else f"{D}T10:00:00-05:00")
    cs.ghl_appointment_event("E1", ghl, od)
    return next(n for n in od.appts if n != 1)


SUMMER = ("04", "05", "06", "07", "08", "09", "10")
block = lambda: next(iter(ghl.blocks.values()))
moves = lambda: [c for c in od.calls if c[0] in ("move", "resize", "break")]

print("--- as it was: Chicago")
N = fresh()
check("(the picture: 9:00 and 9:30 in Open Dental, 10:00 and 10:30 in GHL)", od.appts[N]["AptDateTime"] == f"{D} 09:30:00"
      and clock(block()[1]) == f"{D} 10:00" and clock(ghl.events["E1"]["startTime"]) == f"{D} 10:30")

print("--- the zone is put right, the clinic restarts")
zone("America/Toronto")
cs.catch_up(od, ghl)
check("Open Dental: nothing moved", od.appts[N]["AptDateTime"] == f"{D} 09:30:00" and od.appts[1]["AptDateTime"] == f"{D} 09:00:00"
      and not moves() or print(od.calls))
check("GHL: the busy time now at 9:00", clock(block()[1]) == f"{D} 09:00" and clock(block()[2]) == f"{D} 09:30" and len(ghl.blocks) == 1
      or print(block()))
check("GHL: the booking now at 9:30", clock(ghl.events["E1"]["startTime"]) == f"{D} 09:30"
      and clock(ghl.events["E1"]["endTime"]) == f"{D} 10:00")
n = len(ghl.calls)
cs.ghl_appointment_event("E1", ghl, od); cs.catch_up(od, ghl)
check("done once: GHL's echo and the next start change nothing", len(ghl.calls) == n and not moves() or print(ghl.calls[n:]))

print("--- GHL's message about the booking comes before the start-up check")
N = fresh(); zone("America/Toronto")
cs.ghl_appointment_event("E1", ghl, od)
check("Open Dental still not moved, GHL put right", not moves() and clock(ghl.events["E1"]["startTime"]) == f"{D} 09:30")

print("--- the front desk changes the 9:00 one before the start-up check")
N = fresh(); zone("America/Toronto"); appt(1, f"{D} 11:00:00")
cs.od_block_event(1, od, ghl)
check("its busy time at 11:00, one only", clock(block()[1]) == f"{D} 11:00" and len(ghl.blocks) == 1)

N = fresh(); zone("America/Toronto")
cs.od_block_event(1, od, ghl)
check("...and one it only touched (the time is the same): at 9:00 at once", clock(block()[1]) == f"{D} 09:00")

print("--- somebody moved the booking in GHL meanwhile")
N = fresh(); zone("America/Toronto")
ghl.events["E1"].update(startTime=f"{D}T14:00:00-05:00", endTime=f"{D}T14:30:00-05:00")
if D[5:7] in SUMMER:
    ghl.events["E1"].update(startTime=f"{D}T14:00:00-04:00", endTime=f"{D}T14:30:00-04:00")
cs.catch_up(od, ghl)
check("that is a real move: 2:00 PM in both", od.appts[N]["AptDateTime"] == f"{D} 14:00:00"
      and clock(ghl.events["E1"]["startTime"]) == f"{D} 14:00")

print("--- GHL doesn't answer the first time")
N = fresh(); zone("America/Toronto")
real_t, real_b = ghl.update_calendar_appointment_time, ghl.update_block_slot


def down(*a, **k):
    raise requests.ConnectionError("no answer")


ghl.update_calendar_appointment_time = ghl.update_block_slot = down
cs.catch_up(od, ghl)
try:
    cs.ghl_appointment_event("E1", ghl, od)
except requests.ConnectionError:
    pass
check("Open Dental isn't touched meanwhile", not moves() and od.appts[N]["AptDateTime"] == f"{D} 09:30:00")
ghl.update_calendar_appointment_time, ghl.update_block_slot = real_t, real_b
cs.catch_up_ghl(od, ghl)
check("the next check finishes it", clock(ghl.events["E1"]["startTime"]) == f"{D} 09:30" and clock(block()[1]) == f"{D} 09:00"
      and not moves())

print("--- gone from GHL, over already, and switched back")
N = fresh(); ghl.blocks.clear(); zone("America/Toronto")
cs.catch_up(od, ghl)
check("a busy time that was gone is made again at the right time", len(ghl.blocks) == 1 and clock(block()[1]) == f"{D} 09:00")
N = fresh(); st = cs._state()
past = (datetime.date.today() - datetime.timedelta(days=9)).isoformat()
st["od"]["77"] = {"block_id": "OLD", "calendar_id": "CAL1", "start": f"{past} 09:00:00", "end": f"{past} 09:30:00", "title": "x"}
cs._save(cs.BLOCKS_FILE, st); n = len(ghl.calls); zone("America/Toronto")
cs.catch_up(od, ghl)
check("appointments that are over are left alone", not [c for c in ghl.calls[n:] if "OLD" in c])
zone("America/Chicago"); cs.catch_up(od, ghl)
check("switched back: GHL follows again, Open Dental stays", clock(block()[1]) == f"{D} 10:00" and not moves()
      and clock(ghl.events["E1"]["startTime"]) == f"{D} 10:30")

print("--- notes from before this version (no zone in them)")
N = fresh(); st = cs._state(); st.pop("zone", None); st.pop("shift", None); cs._save(cs.BLOCKS_FILE, st); n = len(ghl.calls)
cs.catch_up(od, ghl)
check("the zone in use is noted, nothing is moved", len(ghl.calls) == n and cs._state().get("zone") == "America/Chicago")

print("\n" + ("ALL ZONE CHANGE TESTS PASSED" if not failed else f"{failed} FAILED"))
raise SystemExit(1 if failed else 0)

"""One card, two appointments: the card shows ONE of them, so when the shown one changes, the date (and procedures)
the sync itself wrote for the other appointment must never be read as "staff changed it in GHL".

Found Dec 22, 2026 on the demo clinic: appointment 140 (Jan 5) went to the Unscheduled List, so its card showed the
patient's other appointment (131, Dec 23); 140 came back at a new time, and the sync moved it onto Dec 23.

Run:  python test_two_appointments_card.py
"""
import io
import json
import os
from contextlib import redirect_stdout

# the stand-in Open Dental and GHL of test_handlers.py (everything before its first test)
_src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_handlers.py"), encoding="utf-8").read()
exec(compile(_src[:_src.index("\nod, ghl = FakeOD(), FakeGHL()")], "test_handlers.py", "exec"))

A, B = 131, 140     # A: the earlier appointment; B: the later one, which the card normally shows
DT_A, DT_B, DT_B2 = "2027-02-10 09:00:00", "2027-03-05 09:00:00", "2027-03-05 11:00:00"


def start():
    for f in os.listdir(tmp):       # every state file: the map, the contacts, the lists of synced appointments
        os.remove(os.path.join(tmp, f))
    od, ghl = FakeOD(), FakeGHL()
    od.patients[201] = {"PatNum": 201, "FName": "Bob", "LName": "Two", "WirelessPhone": "5550020", "Email": "b@x.com"}
    add_contact(ghl, "CB", "Bob", "Two", "b@x.com", "5550020")
    ghl.new_card("GB", "CB", stage="S_LEAD2")
    for n, dt, code in ((A, DT_A, "T3541"), (B, DT_B, "T1356")):
        od.appts[n] = {"AptNum": n, "PatNum": 201, "AptDateTime": dt, "AptStatus": "Scheduled", "IsNewPatient": "True"}
        od.add_proc(n, code)
        handlers.od_appointment_event(n, od, ghl)
    assert shown(ghl) == DT_B[:16], shown(ghl)
    od.calls.clear()
    return od, ghl


def shown(ghl):
    return str(ghl.field("GB", "FID"))[:16].replace("T", " ")


def codes(od, n):
    return [p["ProcCode"] for p in od.procs[n]]


def unchanged(od, what):
    wrote = [c for c in od.calls if c[0] in ("update", "break", "proc", "create")]
    assert not wrote, f"{what}: the sync wrote into Open Dental: {wrote}"


print("--- 1. to the Unscheduled List, then back at a new time: Open Dental's new time wins")
od, ghl = start()
od.appts[B]["AptStatus"] = "UnschedList"
handlers.od_appointment_event(B, od, ghl)
assert shown(ghl) == DT_A[:16], "while B is away the card shows A"
od.appts[B].update(AptStatus="Scheduled", AptDateTime=DT_B2)
handlers.od_appointment_event(B, od, ghl)
handlers.ghl_opportunity_event("GB", ghl, od)      # GHL's own event about the card
unchanged(od, "back from the Unscheduled List")
assert od.appts[B]["AptDateTime"] == DT_B2 and shown(ghl) == DT_B2[:16], (od.appts[B], shown(ghl))
assert codes(od, B) == ["T1356"] and codes(od, A) == ["T3541"], "each keeps its own procedures"
print("ok")

print("--- 2. the other one was cancelled meanwhile: still not moved onto its old time")
od, ghl = start()
od.appts[B]["AptStatus"] = "UnschedList"
handlers.od_appointment_event(B, od, ghl)
od.appts[A]["AptStatus"] = "Broken"
handlers.od_appointment_event(A, od, ghl)
od.appts[B].update(AptStatus="Scheduled", AptDateTime=DT_B2)
handlers.od_appointment_event(B, od, ghl)
handlers.ghl_opportunity_event("GB", ghl, od)
unchanged(od, "back after the other was cancelled")
assert shown(ghl) == DT_B2[:16], shown(ghl)
print("ok")

print("--- 3. the earlier one moved past the later one: the card follows it, nothing moves in Open Dental")
od, ghl = start()
od.appts[A]["AptDateTime"] = "2027-04-01 10:00:00"
handlers.od_appointment_event(A, od, ghl)          # A isn't the shown one yet at this event
handlers.od_appointment_event(A, od, ghl)          # now it is, and the card still shows B's time
handlers.ghl_opportunity_event("GB", ghl, od)
unchanged(od, "the earlier one moved past the later one")
assert shown(ghl) == "2027-04-01 10:00", shown(ghl)
print("ok")

print("--- 3b. the same, but GHL's event comes right after the first Open Dental event")
od, ghl = start()
od.appts[A]["AptDateTime"] = "2027-04-01 10:00:00"
handlers.od_appointment_event(A, od, ghl)
handlers.ghl_opportunity_event("GB", ghl, od)      # the card still shows B's time, and A is the current one now
unchanged(od, "GHL's event while the card shows the other appointment")
assert codes(od, A) == ["T3541"], codes(od, A)
print("ok")

print("--- 4. a real change by staff in GHL still moves the appointment")
od, ghl = start()
ghl.set_card("GB", date="2027-03-08 14:00")
handlers.ghl_opportunity_event("GB", ghl, od)
assert ("update", B, "2027-03-08 14:00:00") in od.calls, od.calls
print("ok")

print("--- 5. staff changed the card just before an Open Dental event: their change isn't overwritten")
od, ghl = start()
ghl.set_card("GB", date="2027-03-08 14:00")
handlers.od_appointment_event(B, od, ghl)
assert shown(ghl) == "2027-03-08 14:00", shown(ghl)
handlers.ghl_opportunity_event("GB", ghl, od)
assert ("update", B, "2027-03-08 14:00:00") in od.calls, od.calls
print("ok")

print("--- 6. staff move it in GHL to a time an old, cancelled appointment had: allowed")
od, ghl = start()
od.appts[A]["AptStatus"] = "Broken"
handlers.od_appointment_event(A, od, ghl)
od.calls.clear()
ghl.set_card("GB", date=DT_A[:16])
handlers.ghl_opportunity_event("GB", ghl, od)
assert ("update", B, DT_A) in od.calls, od.calls
print("ok")

print("\nALL TWO-APPOINTMENT TESTS PASSED")

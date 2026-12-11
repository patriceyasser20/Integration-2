"""Booking alerts and the patient's email on an Open Dental / Oryx clinic too (Dec 4, part 29):
python test_part29_od.py
Its Online booking tab gets the Booking alerts card: each of its chairs' GHL calendars that patients can book online,
named as in its GHL, with extra emails and "Email the patient". Saving sets them on those calendars in its GHL."""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_booking_forms_od_screen.py"), encoding="utf-8").read()
exec(src.split("before = {k: st()[k]")[0])          # od100001 (CAL-3, CAL-2, CAL-ALL) and ox100001, boss signed in

MORE = [{"op": 5, "name": "Hygiene", "ghl_calendar_id": "CAL-5", "ghl_user_id": "U", "online": False},
        {"op": "*", "name": "Everything", "ghl_calendar_id": "CAL-STAR", "ghl_user_id": "U"}]
clinic_registry.update_settings("od100001", {"CFG_CALENDAR_MAP": json.dumps(CMAP + MORE),
                                             "CFG_GHL_WORKFLOW_EMAIL": "0"})   # Dec 11: GHL's calendar alerts, as before
real_probe = clinics.PROBE
clinics.PROBE = lambda cid: (dict(real_probe(cid), settings={"CALENDAR_MAP": {"value": CMAP}}) if cid == "aroma"
                             else real_probe(cid))   # a clinic on Render with chairs: still not run from here
appmod._ghl_calendar_names = lambda cid: {"CAL-3": "New Patient", "CAL-2": "Emergency", "CAL-P13": "Dr. Sam (GHL)"}
applied = []
calendars.set_booking_alerts = lambda cid, cal, emails, patient=None: applied.append((cid, cal, emails, patient))


def card_of(pg):
    return pg[pg.index('id="alerts"'):].split("</section>")[0] if 'id="alerts"' in pg else ""


print("--- an Open Dental clinic")
card = card_of(a.get(base).get_data(as_text=True))
check("the Booking alerts card is there (before: booking-only clinics only)", "Booking alerts" in card)
check("its chairs' calendars bookable online, named as in GHL", re.findall(r'name="alerts_([^"]+)"', card) == [
    "CAL-3", "CAL-2"] and ">New Patient</h4>" in card and ">Emergency</h4>" in card)   # (Dec 7: each calendar a heading)
check("not a chair switched off online, nor the full-schedule ('*') one", all(
    x not in card for x in ("CAL-ALL", "CAL-5", "CAL-STAR")))
check("each with 'Email the patient', on by default", all(
    re.search(rf'<input type="checkbox" name="patient_{c}" value="1" checked>', card) for c in ("CAL-3", "CAL-2")))
SAVE = "/dashboard/opendental/od100001/booking/alerts"
r = a.post(SAVE, data={"csrf": csrf_of(a.get(base)), "alerts_CAL-3": "front@welland.ca", "patient_CAL-3": "1",
                       "alerts_CAL-2": ""})
check("saved: set on each calendar in its GHL (extra emails, the patient's email on / off)", r.status_code == 302
      and applied == [("od100001", "CAL-3", ["front@welland.ca"], True), ("od100001", "CAL-2", [], False)])
check("kept", json.loads(st()["CFG_GHL_BOOKING_ALERTS"]) == {"CAL-3": ["front@welland.ca"], "CAL-2": []}
      and json.loads(st()["CFG_GHL_PATIENT_EMAIL"]) == {"CAL-3": True, "CAL-2": False})
card = card_of(a.get(base).get_data(as_text=True))
check("the card shows them", 'value="front@welland.ca"' in card
      and re.search(r'name="patient_CAL-2" value="1">', card) is not None)
cmap = json.loads(st()["CFG_CALENDAR_MAP"])
check("its chairs' calendars and forms untouched", cmap == CMAP + MORE)

print("--- an Oryx clinic")
card = card_of(a.get("/dashboard/oryx/ox100001/booking").get_data(as_text=True))
check("its calendars too (named as in GHL, else as in its list)", re.findall(r'name="alerts_([^"]+)"', card) == [
    "CAL-P13", "CAL-P14"] and ">Dr. Sam (GHL)</h4>" in card and ">Dr. Lee</h4>" in card)

print("--- a clinic not run from the dashboard (Aroma on Render)")
check("no card (nothing to set it from)", 'id="alerts"' not in a.get("/dashboard/opendental/aroma/booking").get_data(as_text=True))

if failed:
    print(f"{failed} failed")
    sys.exit(1)
print("\nALL PART 29 (OPEN DENTAL / ORYX) TESTS PASSED")

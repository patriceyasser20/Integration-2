"""(Dec 11, Patrice) The patient always gets GHL's "Appointment confirmed" email when they book: the Booking alerts
card has no "Email the patient" switch any more, and every Save sets it on (a calendar switched off before is
switched back on at the next Save).

    python test_patient_email_always.py
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_part21.py"), encoding="utf-8").read()
exec(src.split('print("--- the Booking alerts card")')[0])   # bk100001: a form on CAL-EM ("Emergencies"), admin (a)

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


got = []
calendars.team_member_email = lambda cid, cal, user=None: ""
calendars.set_booking_alerts = lambda cid, cal, emails, patient=None, profound_sends=False: got.append((cal, patient))

pg = a.get(base).get_data(as_text=True)
card = pg[pg.index('id="alerts"'):].split("</section>")[0]
check("the card: no 'Email the patient' switch", 'name="patient_' not in card and "Email the patient when" not in card)

clinic_registry.update_settings("bk100001", {"CFG_GHL_PATIENT_EMAIL": json.dumps({"CAL-EM": False})})   # off before
r = a.post(base, data=dict(BASE_FORM, csrf=csrf_of(a.get(base)), **{"alerts_CAL-EM": "front@clinic.com"}))
check("a calendar switched off before: the next Save switches the patient's email back on",
      got == [("CAL-EM", True)])
check("kept as on", json.loads(clinic_registry.get("bk100001")["settings"]["CFG_GHL_PATIENT_EMAIL"]) == {"CAL-EM": True})
got.clear()
r = a.post(base, data=dict(BASE_FORM, csrf=csrf_of(a.get(base)), to="alerts",
                           **{"alerts_CAL-EM": "front@clinic.com", "patient_CAL-EM": ""}))
check("even an old page that sends the switch off: on", got == [("CAL-EM", True)])

print("--- (Dec 11) the patient's email with the appointment's details: set once on every calendar")
got.clear()
r = a.post(base, data=dict(BASE_FORM, csrf=csrf_of(a.get(base)), **{"alerts_CAL-EM": "front@clinic.com"}))
check("already set (above): a Save with nothing changed sets nothing", got == [])
clinic_registry.update_settings("bk100001", {"CFG_GHL_PATIENT_SET": "old"})   # set before this deploy
r = a.post(base, data=dict(BASE_FORM, csrf=csrf_of(a.get(base)), **{"alerts_CAL-EM": "front@clinic.com"}))
check("a clinic set before the new email: the first Save sets every calendar again, even with nothing changed",
      got == [("CAL-EM", True)])
got.clear()
r = a.post(base, data=dict(BASE_FORM, csrf=csrf_of(a.get(base)), **{"alerts_CAL-EM": "front@clinic.com"}))
check("then once only", got == [])

print("\nall passed" if not failed else f"\n{failed} FAILED")
sys.exit(1 if failed else 0)

"""The patient's own email when they book online (Dec 4, part 29):  python test_part29.py
Each booking calendar's own GHL notification emails the patient when they book through the form: GHL's "Appointment
confirmed" email to the contact (the form books confirmed appointments), GHL's default text unless the clinic changes
it in GHL. Set from the Booking alerts card, one switch per calendar, on unless switched off; a calendar made with
"Create new calendar in GHL" gets it straight away. GHL's other patient notifications are left as they are."""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_part19.py"), encoding="utf-8").read()
exec(src.split('print("--- Profound sees everything")')[0])   # bk100001: form "emergency" on CAL-EM, clinic access open
import requests  # noqa: E402

print("--- GHL: the calendar's email to the patient")
calls, existing = [], []


class Resp:
    def __init__(self, code, data):
        self.status_code, self._d = code, data

    def json(self):
        return self._d


def fake(method):
    def go(url, json=None, headers=None, params=None, timeout=None, **kw):
        calls.append((method, url, json))
        return Resp(200, list(existing) if method == "get" else [] if method == "post" else {"message": "ok"})
    return go


PATIENT = {"receiverType": "contact", "channel": "email", "notificationType": "confirmation"}
real = (requests.get, requests.post, requests.put)
requests.get, requests.post, requests.put = fake("get"), fake("post"), fake("put")
real_token = calendars._token
calendars._token = lambda cid: ("https://ghl.test", "TOK")
try:
    calendars.set_booking_alerts("bk100001", "CAL-1", [], patient=True)
    posted = [x for c in calls if c[0] == "post" for x in c[2]]
    check("none there yet: made, on: GHL's 'Appointment confirmed' email to the patient (what the form books), "
          "GHL's own text (no subject / body sent)",
          dict(PATIENT, isActive=True) in posted and not any(x["receiverType"] == "contact" and x is not None
                                                             and x["notificationType"] != "confirmation" for x in posted)
          and all("body" not in x and "subject" not in x for x in posted))
    calls.clear()
    existing[:] = [dict(PATIENT, _id="P1", isActive=False),
                   {"_id": "P2", "receiverType": "contact", "channel": "email", "notificationType": "booked",
                    "isActive": False},
                   {"_id": "P3", "receiverType": "contact", "channel": "sms", "notificationType": "confirmation",
                    "isActive": False}]
    calendars.set_booking_alerts("bk100001", "CAL-1", [], patient=True)
    puts = {c[1].rsplit("/", 1)[1]: c[2] for c in calls if c[0] == "put"}
    posted = [x for c in calls if c[0] == "post" for x in c[2]]
    check("already there, off: switched on (changed, not doubled)", puts.get("P1", {}).get("isActive") is True
          and not any(x["receiverType"] == "contact" for x in posted))
    check("the patient's other notifications (unconfirmed, SMS) left as they are", "P2" not in puts and "P3" not in puts)
    calls.clear()
    existing[:] = [dict(PATIENT, _id="P1", isActive=True)]
    calendars.set_booking_alerts("bk100001", "CAL-1", [], patient=False)
    puts = {c[1].rsplit("/", 1)[1]: c[2] for c in calls if c[0] == "put"}
    check("switched off: the patient's email turned off in GHL", puts.get("P1", {}).get("isActive") is False)
    calls.clear()
    existing[:] = []
    calendars.set_booking_alerts("bk100001", "CAL-1", [], patient=False)
    posted = [x for c in calls if c[0] == "post" for x in c[2]]
    check("... and none there: nothing made for the patient", not any(x["receiverType"] == "contact" for x in posted))
    calls.clear()
    existing[:] = [dict(PATIENT, _id="P1", isActive=False)]
    calendars.set_booking_alerts("bk100001", "CAL-1", [])
    check("not asked about the patient: their email left as it is", not any(
        c[0] == "put" and c[1].endswith("/P1") for c in calls) and not any(
        x["receiverType"] == "contact" for c in calls if c[0] == "post" for x in c[2]))
finally:
    requests.get, requests.post, requests.put = real
    calendars._token = real_token

applied = []
calendars.set_booking_alerts = lambda cid, cal, emails, patient=None: applied.append((cal, emails, patient))


def patient_saved():
    return json.loads(st().get("CFG_GHL_PATIENT_EMAIL") or "{}")


print("--- Create new calendar in GHL")
path = base + "/forms/new"
nc = re.search(r'<details class="newcal"[^>]*>(.*?)</details>', a.get(path).get_data(as_text=True), re.S).group(1)
check("the panel says the patient gets an email too", "patient" in nc.lower())
made.clear()
save(path, action="new_calendar", new_cal_name="Hygiene", new_cal_user="U-2", title="X")
check("a calendar made from the editor: the patient's email on straight away (and kept as on)",
      applied == [("CAL-NEW", [], True)] and patient_saved().get("CAL-NEW") is True)

print("--- the Booking alerts card")
card_of = (lambda pg: pg[pg.index('id="alerts"'):].split("</section>")[0])
card = card_of(a.get(base).get_data(as_text=True))
box = re.search(r'<input type="checkbox" name="patient_CAL-EM"[^>]*>', card)
check("each calendar: a switch 'Email the patient', on by default", box is not None and "checked" in box.group(0)
      and "Email the patient" in card)
check("the card says what the patient gets (GHL's confirmation email, its text changed in GHL)",
      "Appointment confirmed" in card and "GHL" in card)
SAVE = "/dashboard/ghl_only/bk100001/booking/alerts"
applied.clear()
r = a.post(SAVE, data=dict(BASE_FORM, csrf=csrf_of(a.get(base)), **{"alerts_CAL-EM": ""}))   # switch left off
check("switched off and saved: set off in GHL, kept", r.status_code == 302 and applied == [("CAL-EM", [], False)]
      and patient_saved().get("CAL-EM") is False)
box = re.search(r'<input type="checkbox" name="patient_CAL-EM"[^>]*>', card_of(a.get(base).get_data(as_text=True)))
check("... the card shows it off", box is not None and "checked" not in box.group(0))
applied.clear()
r = a.post(SAVE, data=dict(BASE_FORM, csrf=csrf_of(a.get(base)), **{"alerts_CAL-EM": "f@clinic.com",
                                                                    "patient_CAL-EM": "1"}))
check("switched on and saved: set on in GHL, kept", r.status_code == 302
      and applied == [("CAL-EM", ["f@clinic.com"], True)] and patient_saved().get("CAL-EM") is True)
applied.clear()
r = a.post(SAVE, data=dict(BASE_FORM, csrf=csrf_of(a.get(base)), **{"alerts_CAL-EM": "x@", "patient_CAL-EM": "1"}))
check("a wrong email: nothing set, the switch not saved either", r.status_code == 200 and not applied
      and patient_saved().get("CAL-EM") is True)
r = a.post(SAVE, data=dict(BASE_FORM, csrf=csrf_of(a.get(base)), **{"alerts_CAL-EM": "x@"}))   # switched off, refused
box = re.search(r'<input type="checkbox" name="patient_CAL-EM"[^>]*>', card_of(r.get_data(as_text=True)))
check("... the page keeps what was typed (here: switched off)", box is not None and "checked" not in box.group(0)
      and not applied)
ca = login("admin@clinic.com")
check("not for a clinic account", 'name="patient_CAL-EM"' not in ca.get(base).get_data(as_text=True))

if failed:
    print(f"{failed} failed")
    sys.exit(1)
print("\nALL PART 29 TESTS PASSED")

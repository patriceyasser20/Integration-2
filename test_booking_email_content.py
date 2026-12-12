"""(Dec 11, Patrice) The booking emails' content.

The clinic's email (its GHL workflow: External Tracking Event -> Internal Notification) can only use the contact's
fields, so the booking writes four contact custom fields in the clinic's GHL (made when missing):
    "Booking New Patient"     Yes / No ("Are you an existing patient?" answered No -> Yes)
    "Booking Treatment"       what was booked
    "Booking Date and Time"   e.g. "Monday, December 14, 2026 at 10:30 AM"
    "Booking Message"         the patient's note ("-" when none, so an older message never shows)
and the form hands the details to GHL's tracker only once the booking worked (the workflow then reads them).
The patient's own email (GHL's "Appointment confirmed", set by the dashboard on each booking calendar) gets a
subject and body with the appointment's details.

    python test_booking_email_content.py
"""
import datetime
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


class R:
    def __init__(self, code, data):
        self.status_code, self._d, self.text = code, data, str(data)

    def json(self):
        return self._d

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


print("--- GHL: the contact's booking fields")
import ghl_client  # noqa: E402
calls = []
have = [{"id": "F1", "name": "Booking Treatment", "fieldKey": "contact.booking_treatment", "dataType": "TEXT"}]


def get(url, headers=None, params=None, timeout=None):
    calls.append(("get", url, params))
    return R(200, {"customFields": list(have)})


def post(url, headers=None, json=None, timeout=None):
    calls.append(("post", url, json))
    cf = {"id": f"F{len(have) + 1}", "name": json["name"], "fieldKey": "contact." + json["name"].lower().replace(" ", "_")}
    have.append(cf)
    return R(200, {"customField": cf})


def put(url, headers=None, json=None, timeout=None):
    calls.append(("put", url, json))
    return R(200, {"contact": {}})


ghl_client.requests.get, ghl_client.requests.post, ghl_client.requests.put = get, post, put
c = ghl_client.GHLClient.__new__(ghl_client.GHLClient)
c.base_url, c.headers = "https://ghl.test", {"Authorization": "Bearer T"}
c.set_contact_fields("CON1", {"Booking New Patient": "Yes", "Booking Treatment": "Dental Emergency"})
posts = [x for x in calls if x[0] == "post"]
check("a missing field is made (text, on the contact), an existing one reused by name",
      [p[2]["name"] for p in posts] == ["Booking New Patient"] and posts[0][2].get("dataType") == "TEXT"
      and posts[0][2].get("model") == "contact")
put_ = [x for x in calls if x[0] == "put"][-1]
check("the contact gets the values", put_[1] == "https://ghl.test/contacts/CON1" and sorted(
    (v["id"], v["field_value"]) for v in put_[2]["customFields"]) == [("F1", "Dental Emergency"), ("F2", "Yes")])
calls.clear()
c.set_contact_fields("CON2", {"Booking New Patient": "No"})
check("the fields are looked up once per run", [x[0] for x in calls] == ["put"])

print("--- the booking's values")
import scheduler  # noqa: E402
start = datetime.datetime(2026, 12, 14, 10, 30)
v = scheduler._booking_fields({"first": "sara", "last": "lewis", "existing": "no", "notes": "It hurts"},
                              "Dental Emergency", start)
check("a new patient (answered 'No, I'm new'), the treatment, the date and time, the message",
      v == {"Booking New Patient": "Yes", "Booking Treatment": "Dental Emergency",
            "Booking Date and Time": "Monday, December 14, 2026 at 10:30 AM", "Booking Message": "It hurts",
            "Booking Appointments": "<b>Sara Lewis</b> (new patient)<br>Dental Emergency<br>"
                                    "Monday, December 14, 2026 at 10:30 AM<br>Message: It hurts"})
v = scheduler._booking_fields({"existing": "yes", "notes": ""}, "Cleaning", start)
check("an existing patient, no message: '-'", v["Booking New Patient"] == "No" and v["Booking Message"] == "-")
v = scheduler._booking_fields({"existing": "", "notes": ""}, "Cleaning", start)
check("not answered (an older form): left empty", v["Booking New Patient"] == "")
src = open(os.path.join(HERE, "scheduler.py"), encoding="utf-8").read()
check("both booking paths write them (never stopping a booking)", src.count("_write_booking_fields(ghl, contact_id, f, t[\"name\"], start, info)") == 2)

print("--- the form: GHL's tracker only after the booking worked")
w = open(os.path.join(HERE, "scheduler_widget.js"), encoding="utf-8").read()
bk = w.split("function book()", 1)[1].split("\n  }\n", 1)[0]
check("not before the booking is sent", "ghlMirror" not in bk.split("fetch(", 1)[0])
check("after it: each patient whose appointment was booked", "mirrorBooked(" in bk.split("fetch(", 1)[1])

print("--- the patient's email: the appointment's details")
from dashboard import calendars  # noqa: E402
sent = []


def cget(url, headers=None, timeout=None, **k):
    return R(200, [])


def cpost(url, json=None, headers=None, timeout=None, **k):
    sent.append(json)
    return R(200, [])


calendars._token = lambda cid: ("https://ghl.test", "T")
calendars.requests.get, calendars.requests.post, calendars.requests.put = cget, cpost, put
calendars.set_booking_alerts("bk1", "CAL-1", [], patient=True)
pat = [n for n in (sent[0] if sent else []) if n["receiverType"] == "contact"]
body = pat[0].get("body", "") if pat else ""
check("subject and body set", pat and pat[0].get("subject") and body)
check("the body has the appointment: what, date and time, the clinic, its address and phone",
      all(x in body for x in ("{{appointment.title}}", "{{appointment.start_time}}", "{{location.name}}",
                              "{{location.full_address}}", "{{location.phone}}", "{{contact.first_name}}")))
sent.clear()
calendars.set_booking_alerts("bk1", "CAL-1", [], patient=None)
check("not asked about the patient: their email left as it is", not any(
    n["receiverType"] == "contact" for n in (sent[0] if sent else [])))

print("\nall passed" if not failed else f"\n{failed} FAILED")
sys.exit(1 if failed else 0)

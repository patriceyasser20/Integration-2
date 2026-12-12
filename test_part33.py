"""The confirmation for a patient booked with someone else's email (Dec 4, part 33):  python test_part33.py
A family member booked with an email another contact already has gets a contact of their own WITHOUT that email (so
they never land on the other person's chart), so GHL's own "Appointment confirmed" email can't reach them. Now the
server emails that address itself, through the clinic's GHL (it shows in that contact's conversation): one email per
visit, listing the appointments booked with it. Only when that calendar's "Email the patient" is on in GHL; never
for a patient whose contact has the email (GHL's own email reaches them); it never holds up or breaks a booking.
Also: in one visit, a family member who shares only the phone keeps their own email (before: both were left out)."""
import os

src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_scheduler.py"), encoding="utf-8").read()
exec(src.split('print("--- 1. config')[0])   # fake Open Dental / GHL, the scheduler app (c), book(), BODY, DAY
import scheduler  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


ghl.sent, ghl.switch, ghl.refuse_send, ghl.switch_error = [], {"CAL1": True, "CAL2": True}, None, None


def patient_email_on(cal):
    if ghl.switch_error:
        raise ghl.switch_error
    return ghl.switch.get(cal, False)


def send_email(contact_id, subject, html):
    if ghl.refuse_send and (not isinstance(ghl.refuse_send, dict) or contact_id in ghl.refuse_send):
        raise ghl.refuse_send if not isinstance(ghl.refuse_send, dict) else ghl.refuse_send[contact_id]
    ghl.sent.append((contact_id, subject, html))


ghl.patient_email_on, ghl.send_email = patient_email_on, send_email
ghl.extra_emails = {}


def get_contact(cid):   # the contact as GHL has it (the patient's own, or an existing one it was saved on)
    for i, x in enumerate(ghl.contacts, 1):
        if f"C{i}" == cid:
            return {"contact": {"id": cid, "email": x[3]}}
    for e, o in ghl.owners.items():
        if o[0] == cid:
            return {"contact": {"id": cid, "email": e}}
    return {"contact": {"id": cid, "email": ghl.extra_emails.get(cid, "")}}


ghl.get_contact = get_contact
scheduler._family_in_background = scheduler._send_family_emails   # inline here (a thread on the server)
config.SCHEDULER_CLINIC = {"name": "Demo Dental", "phone": "(416) 555-0100", "address": "1 Main St, Toronto"}
D2 = (d + timedelta(days=7)).isoformat()


def many(*people):
    scheduler._hits.clear()
    return c.post("/scheduler/book_many", json={"appointments": [dict(BODY, date=D2, **p) for p in people]})


def one(**kw):
    scheduler._hits.clear()
    return book(**kw)


print("--- one patient, with an email another contact (a different name) already has")
ghl.owners = {"fam@t.com": ("OLDA", "Allan", "Lewis")}
searched, real_find = [], ghl.find_contact_by_phone_or_email
ghl.find_contact_by_phone_or_email = lambda phone=None, email=None: (searched.append(email or phone),
                                                                       real_find(phone=phone, email=email))[1]
r = one(first_name="Janat", last_name="Lewis", email="fam@t.com", phone="14165550222", time="09:00")
check("the contact that has the email, found while booking, is used: GHL isn't searched again for it",
      searched.count("fam@t.com") == 1)
ghl.find_contact_by_phone_or_email = real_find
check("booked; their own contact without that email (as before)", r.status_code == 200 and ghl.contacts[-1][3] == "")
check("one email, to the contact that has that email (through GHL)", len(ghl.sent) == 1 and ghl.sent[0][0] == "OLDA")
cid_, subject, html = ghl.sent[0] if ghl.sent else ("", "", "")
check("it says what was booked: who, the service, when; the clinic (Dec 12, Patrice: no address or phone)",
      "Janat Lewis" in html and "Wednesday" in html and "9:00 AM" in html and "Demo Dental" in html
      and "(416) 555-0100" not in html and subject == "We received your Appointment - Demo Dental")
ghl.sent.clear()
r = one(first_name="Allan", last_name="Lewis", email="fam@t.com", time="10:00")
check("the person who has the email: no email from us (GHL's own reaches them)", r.status_code == 200 and not ghl.sent)
ghl.switch["CAL1"] = ghl.switch["CAL2"] = False
r = one(first_name="Janat", last_name="Lewis", email="fam@t.com", phone="14165550222", time="11:00")
check("the calendar's 'Email the patient' off in GHL: no email", r.status_code == 200 and not ghl.sent)
ghl.switch["CAL1"] = ghl.switch["CAL2"] = True
ghl.owners = {}

print("--- the booking lands on a contact that already has that email (Dec 4: two emails for one booking)")
ghl.owners = {"fam@t.com": ("OLDA", "Allan", "Lewis")}
real_upsert = ghl.upsert_contact
ghl.upsert_contact = lambda first, last, phone, email, tags=None, extra=None: {"contact": {"id": "OLDJ"}}
ghl.extra_emails = {"OLDJ": "fam@t.com"}      # the same person's contact, found by phone, has the email
r = one(first_name="Janat", last_name="Lewis", email="fam@t.com", phone="14165550222", time="15:00")
check("GHL's own confirmation reaches that contact: NO second email from us", r.status_code == 200 and not ghl.sent)
ghl.extra_emails = {"OLDJ": ""}
r = one(first_name="Janat", last_name="Lewis", email="fam@t.com", phone="14165550222", time="16:00")
check("... and when that contact has no email: ours goes, as before", r.status_code == 200 and len(ghl.sent) == 1)
ghl.upsert_contact, ghl.extra_emails, ghl.sent = real_upsert, {}, []
real_get = ghl.get_contact
ghl.get_contact = lambda cid: (_ for _ in ()).throw(RuntimeError("GHL down"))
r = one(first_name="Janat", last_name="Lewis", email="fam@t.com", phone="14165550222", time="12:00")
check("the patient's contact can't be read: nothing sent (never risk a second email)", r.status_code == 200
      and not ghl.sent)
ghl.get_contact, ghl.owners = real_get, {}

print("--- several patients in one visit, the same email")
nc = len(ghl.contacts)
r = many({"time": "10:00", "first_name": "Mia"}, {"time": "10:00", "first_name": "Leo", "birth_date": "2015-02-03"},
         {"time": "11:00", "first_name": "Zoe", "birth_date": "2016-03-04"})
mia_id = f"C{nc + 1}"
check("booked", r.status_code == 200 and all(a["ok"] for a in r.get_json()["appointments"]))
check("ONE email for the visit, to Mia's contact (the one with the email), listing Leo and Zoe (not Mia: GHL's own "
      "email reaches her)", len(ghl.sent) == 1 and ghl.sent[0][0] == mia_id and "Leo Tester" in ghl.sent[0][2]
      and "Zoe Tester" in ghl.sent[0][2] and "Mia Tester" not in ghl.sent[0][2])
ghl.sent.clear()

print("--- in one visit, the same phone but their own email")
nc = len(ghl.contacts)
r = many({"time": "12:00", "first_name": "Mia"}, {"time": "12:00", "first_name": "Leo", "email": "leo@t.com"})
leo = ghl.contacts[nc + 1] if len(ghl.contacts) > nc + 1 else None
check("Leo keeps his own email (only the shared phone is left out), so GHL's own email reaches him; none from us",
      r.status_code == 200 and leo is not None and leo[3] == "leo@t.com" and leo[2] == "" and not ghl.sent)
ghl.owners = {"leo@t.com": ("OLDL", "Leonard", "Other")}   # his email belongs to someone else in GHL: left out too
nc = len(ghl.contacts)
r = many({"time": "13:00", "first_name": "Mia"}, {"time": "13:00", "first_name": "Leo", "email": "leo@t.com"})
leo = ghl.contacts[nc + 1] if len(ghl.contacts) > nc + 1 else None
check("... unless that email is another contact's: left out, and the email goes to that contact",
      leo is not None and leo[3] == "" and len(ghl.sent) == 1 and ghl.sent[0][0] == "OLDL")
ghl.owners, ghl.sent = {}, []

print("--- it never breaks a booking")
ghl.owners = {"fam@t.com": ("OLDA", "Allan", "Lewis")}
ghl.refuse_send = RuntimeError("401 The token is not authorized for this scope.")
r = one(first_name="Janat", last_name="Lewis", email="fam@t.com", phone="14165550222", time="13:00")
check("GHL refuses to send (the clinic must connect GHL again): still booked", r.status_code == 200)
ghl.refuse_send = None
ghl.switch_error = RuntimeError("GHL down")
r = one(first_name="Janat", last_name="Lewis", email="fam@t.com", phone="14165550222", time="14:00")
check("the switch can't be read: still booked, no email", r.status_code == 200 and not ghl.sent)
ghl.switch_error = None
ghl.owners = {"a@t.com": ("OLDA", "Ann", "One"), "b@t.com": ("OLDB", "Bob", "Two")}
ghl.refuse_send = {"OLDA": RuntimeError("GHL refused this one")}
r = many({"time": "15:00", "first_name": "Xia", "email": "a@t.com", "phone": "14165550301"},
         {"time": "15:00", "first_name": "Yan", "email": "b@t.com", "phone": "14165550302"})
check("two addresses in one visit, GHL refuses the first: the second still gets its email", r.status_code == 200
      and [x[0] for x in ghl.sent] == ["OLDB"])
ghl.refuse_send, ghl.owners, ghl.sent = None, {}, []

print("--- the two GHL calls")
import ghl_client  # noqa: E402

calls = []


class R:
    def __init__(self, data):
        self.status_code, self._d, self.content, self.text = 200, data, b"x", ""

    def json(self):
        return self._d

    def raise_for_status(self):
        pass


real_request = requests.request
NOTES = [{"receiverType": "contact", "channel": "email", "notificationType": "confirmation", "isActive": True}]
requests.request = lambda method, url, headers=None, timeout=None, **kw: (
    calls.append((method, url, headers.get("Version"), kw.get("json"))) or R(list(NOTES)))
try:
    gc = ghl_client.GHLClient.__new__(ghl_client.GHLClient)
    gc.base_url, gc.headers = "https://ghl.test", {"Authorization": "Bearer T"}
    check("'Email the patient' read from the calendar's notifications (on)", gc.patient_email_on("CAL9") is True
          and calls[-1][:3] == ("GET", "https://ghl.test/calendars/CAL9/notifications", "2021-04-15"))
    for change in ({"isActive": False}, {"deleted": True}, {"channel": "sms"}, {"notificationType": "booked"},
                   {"receiverType": "assignedUser"}):
        NOTES[:] = [dict({"receiverType": "contact", "channel": "email", "notificationType": "confirmation",
                          "isActive": True}, **change)]
        if gc.patient_email_on("CAL9"):
            check(f"... off when {change}", False)
    check("... off when switched off, deleted, by SMS, unconfirmed or to someone else", True)
    gc.send_email("OLDA", "Appointment confirmed", "<p>x</p>")
    check("the email: GHL's send-a-message, type Email, to that contact", calls[-1] == (
        "POST", "https://ghl.test/conversations/messages", "2021-04-15",
        {"type": "Email", "contactId": "OLDA", "subject": "Appointment confirmed", "html": "<p>x</p>"}))
finally:
    requests.request = real_request

if failed:
    print(f"{failed} failed")
    raise SystemExit(1)
print("\nALL PART 33 TESTS PASSED")

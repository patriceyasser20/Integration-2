"""Phone number check on the booking form, by a code texted through GHL (Dec 15, Patrice):  python test_phone_verify.py
The patient types their cell number and presses Verify: our server makes a 6-digit code and texts it from the
clinic's GHL number (GHL texts a contact, so the contact with that number is used, or made). The patient types the
code: the number is verified and the booking's note says so. No tags anywhere (Patrice, 1:16 PM). If GHL
can't send the text, the patient can still book; the booking says "Phone not verified". The server never says
verified without the right code.
Dec 23 (Patrice): off for every clinic for now (before: only Demo Dental's forms); CFG_PHONE_VERIFY true on a clinic
turns it on. Off: no Verify, no texts, no note line: the form as before."""
import json
import os
import time
import sys
import tempfile
from datetime import date, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from flask import Flask  # noqa: E402

import config  # noqa: E402
import phone_verify as pv  # noqa: E402
import scheduler  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


print("--- the codes (phone_verify)")
P = "+14165550123"
code = pv.new_code(P, now=1000)
check("a 6-digit code", len(code) == 6 and code.isdigit())
check("right code: ok", pv.check(P, code, now=1010) == "ok")
check("...only once (a used code can't verify again)", pv.check(P, code, now=1011) != "ok")
code = pv.new_code(P, now=1100)
check("wrong code: wrong", pv.check(P, "000000" if code != "000000" else "111111", now=1110) == "wrong")
check("the right one still works after a wrong try", pv.check(P, code, now=1111) == "ok")
code = pv.new_code(P, now=2000)
check("after 10 minutes: expired", pv.check(P, code, now=2000 + 601) == "expired")
code = pv.new_code(P, now=3000)
for _ in range(5):
    pv.check(P, "999999" if code != "999999" else "888888", now=3001)
check("5 wrong codes: no more tries, even with the right one", pv.check(P, code, now=3002) == "tries")
try:
    pv.new_code(P, now=3010)
    soon = False
except pv.TooSoon as e:
    soon = 1 <= e.wait <= 30
check("a new code within 30 s of the last: wait", soon)
Q = "+14165550999"
for i in range(5):
    pv.new_code(Q, now=5000 + i * 40)
try:
    pv.new_code(Q, now=5000 + 5 * 40)
    many = False
except pv.TooMany:
    many = True
check("6 codes for one number within an hour: refused", many)
check("...an hour later: fine again", len(pv.new_code(Q, now=5000 + 3700)) == 6)
check("another number has its own codes", pv.check("+14165550111", "123456", now=10) == "none")
t = pv.token(P, True, now=100)
check("the proof of a verified number reads back as verified, for that number only",
      pv.read(t, P, now=200) is True and pv.read(t, Q, now=200) is None)
check("the proof that the text couldn't be sent reads back as not verified", pv.read(pv.token(P, False, now=1), P, now=2) is False)
check("a changed proof is worthless", pv.read(t.replace(t[-1], "0" if t[-1] != "0" else "1"), P, now=200) is None
      and pv.read("1." + t.split(".", 1)[1], P, now=200) in (None, True) and pv.read("junk", P, now=200) is None
      and pv.read(None, P, now=200) is None)
check("a verified-number proof can't be made from a not-verified one",
      pv.read("1" + pv.token(P, False, now=1)[1:], P, now=2) is None)
check("a proof lasts 4 hours", pv.read(pv.token(P, True, now=0), P, now=4 * 3600 - 1) is True
      and pv.read(pv.token(P, True, now=0), P, now=4 * 3600 + 1) is None)

print("--- the server")
os.chdir(tempfile.mkdtemp())
config.PMS = "ghl_only"
config.PHONE_VERIFY = "true"          # off everywhere by default since Dec 23
config.GHL_TIMEZONE = "America/Chicago"
config.SCHEDULER_TYPES = [{"id": "consult", "name": "Consultation", "minutes": 30, "icon": "clipboard"}]
config.SCHEDULER_HOURS = {1: [("13:00", "17:00")]}
config.SCHEDULER_STEP_MINUTES = 60
config.SCHEDULER_CLOSED_DATES = []
config.SCHEDULER_GAP_MINUTES = 0
config.SCHEDULER_MIN_NOTICE_HOURS = 0
config.SCHEDULER_WINDOW_DAYS = 400
config.SCHEDULER_CLINIC = {"name": "Trio Dental"}
config.SCHEDULER_FORMS = [{"id": "main", "name": "Main", "title": "Book", "types": ["consult"],
                           "calendar": {"ghl_calendar_id": "CAL", "name": "Op 1", "ghl_user_id": "U"}, "hours": None}]
config.CALENDAR_MAP = [{"op": "*", "name": "Op 1", "ghl_calendar_id": "CAL", "ghl_user_id": "U"}]
d = date.today() + timedelta(days=10)
while d.weekday() != 1:
    d += timedelta(days=1)


class GHL:
    def __init__(self):
        self.contacts = {"+14165550500": {"id": "MUM", "firstName": "Sara", "lastName": "Lewis"}}
        self.sms, self.made, self.notes, self.tags, self.fail_sms, self.renamed = [], [], [], [], False, []

    def get_calendar_events(self, *a, **k):
        return []

    def find_contact_by_phone_or_email(self, phone=None, email=None):
        c = self.contacts.get(phone)
        return {"contact": c} if c else None

    def upsert_contact(self, first, last, phone, email, tags=None, extra=None):
        c = self.contacts.get(phone) or {"id": f"NEW{len(self.made) + 1}", "firstName": first, "lastName": last}
        if phone not in self.contacts:
            self.made.append((first, last, phone, email, tuple(tags or ())))
            if phone:
                self.contacts[phone] = c
        return {"contact": c}

    def send_sms(self, contact_id, text):
        if self.fail_sms:
            raise RuntimeError("400 no phone number on this sub-account")
        self.sms.append((contact_id, text))

    def update_contact_name(self, cid, first, last):
        self.renamed.append((cid, first, last))
        for c in self.contacts.values():
            if c["id"] == cid:
                c["firstName"], c["lastName"] = first, last

    def add_contact_tags(self, cid, tags):
        self.tags.append((cid, tuple(tags)))

    def create_calendar_appointment(self, *a, **k):
        return "EV1"

    def add_contact_note(self, c, text):
        self.notes.append((c, text))

    def __getattr__(self, name):   # anything else the booking does: quietly fine
        return lambda *a, **k: None


ghl = GHL()
import ghl_auth  # noqa: E402
os.environ["CLINIC_ID"] = "bk514768"   # Demo Dental: on
scheduler._clients = lambda: (None, ghl)
scheduler._workflow_clinic = lambda: False
app = Flask(__name__)
scheduler.init(app, lambda k, v: None)
c = app.test_client()


def code_of(text):
    import re
    m = re.search(r"\b(\d{6})\b", text)
    return m and m.group(1)


r = c.post("/scheduler/verify/send", json={"form": "main", "phone": "+1 (416) 555-0777", "first_name": "Ann", "last_name": "Lee"})
check("Verify: answered ok, sent", r.status_code == 200 and r.get_json().get("sent") is True)
check("a new number: a contact made with the name typed, no email, no tag",
      ghl.made and ghl.made[-1] == ("Ann", "Lee", "+14165550777", None, ()))
check("the text goes to that contact, from the clinic, with the code and how long it lasts",
      ghl.sms and ghl.sms[-1][0] == "NEW1" and "Trio Dental" in ghl.sms[-1][1] and code_of(ghl.sms[-1][1])
      and "10 minutes" in ghl.sms[-1][1])
check("the code never comes back to the browser", code_of(ghl.sms[-1][1]) not in r.get_data(as_text=True))
sent = code_of(ghl.sms[-1][1])
r = c.post("/scheduler/verify/check", json={"phone": "14165550777", "code": "000000" if sent != "000000" else "111111"})
check("a wrong code: refused, with a plain message", r.status_code == 400 and "code" in r.get_json()["error"].lower()
      and not r.get_json().get("token"))
r = c.post("/scheduler/verify/check", json={"phone": "14165550777", "code": sent})
tok = r.get_json().get("token")
check("the right code: ok, with a proof", r.status_code == 200 and tok and pv.read(tok, "+14165550777") is True)
check("no tag added to anyone", ghl.tags == [])
r = c.post("/scheduler/verify/send", json={"phone": "14165550500", "first_name": "Adam", "last_name": "Lewis"})
check("a number another contact has (mum's): texted to that contact, no new contact",
      ghl.sms[-1][0] == "MUM" and len(ghl.made) == 1)
r = c.post("/scheduler/verify/send", json={"phone": "14165550500"})
check("asking again at once: wait (429, seconds to wait)", r.status_code == 429 and r.get_json().get("wait"))
r = c.post("/scheduler/verify/send", json={"phone": "416555"})
check("not 11 digits: refused before any text", r.status_code == 400 and len(ghl.sms) == 2)
ghl.fail_sms = True
r = c.post("/scheduler/verify/send", json={"phone": "14165550888", "first_name": "Bo", "last_name": "Ng"})
j = r.get_json()
check("GHL can't send the text: says so, and hands a not-verified proof so the patient can still book",
      r.status_code == 200 and j.get("sent") is False and pv.read(j.get("token"), "+14165550888") is False
      and "still book" in j.get("error", ""))
ghl.fail_sms = False

print("--- the booking says whether the number was verified")
BODY = {"first_name": "Ann", "last_name": "Lee", "birth_date": "1990-04-02", "email": "ann@test.com",
        "gender": "Female", "notes": "", "type": "consult", "date": d.isoformat(), "time": "14:00"}
r = c.post("/scheduler/book_many", json={"form": "main", "appointments": [dict(BODY, phone="+14165550777", phone_token=tok)]})
check("verified: booked, the note says the cell was verified by text",
      r.status_code == 200 and "Cell phone verified by text: Yes." in ghl.notes[-1][1])
r = c.post("/scheduler/book_many", json={"form": "main", "appointments": [dict(BODY, phone="+14165550888", time="15:00",
                                                                                phone_token=j["token"])]})
check("the text couldn't be sent: booked, the note says not verified",
      r.status_code == 200 and "Cell phone verified by text: No (the text couldn't be sent)." in ghl.notes[-1][1])
r = c.post("/scheduler/book_many", json={"form": "main", "appointments": [dict(BODY, phone="+14165550999", time="16:00",
                                                                                phone_token=tok)]})
check("another number's proof: not verified", r.status_code == 200 and "Cell phone verified by text: No." in ghl.notes[-1][1])
r = c.post("/scheduler/book_many", json={"form": "main", "appointments": [dict(BODY, phone="+14165550999", time="13:00")]})
check("no proof (a page opened before the change): booked, not verified (nobody stuck)",
      r.status_code == 200 and "Cell phone verified by text: No." in ghl.notes[-1][1])

check("...and no tags anywhere after the bookings either", ghl.tags == [])

print("--- (Dec 15, 2:32 PM) the name changed after verifying: still ONE contact")
r = c.post("/scheduler/verify/send", json={"phone": "12267714476", "first_name": "Pawlo", "last_name": "Jeffrey"})
code = code_of(ghl.sms[-1][1])
made = len(ghl.made)
check("verify as 'Pawlo Jeffrey': a contact made for the text", made and ghl.made[-1][:3] == ("Pawlo", "Jeffrey", "+12267714476"))
pid = ghl.contacts["+12267714476"]["id"]
tk = c.post("/scheduler/verify/check", json={"phone": "12267714476", "code": code}).get_json()["token"]
r = c.post("/scheduler/book_many", json={"form": "main", "appointments": [dict(BODY, first_name="Verify", last_name="Phonenumber",
           phone="+12267714476", phone_token=tk, time="13:00", date=(d + timedelta(days=14)).isoformat())]})
check("booked as 'Verify Phonenumber': no second contact", r.status_code == 200 and len(ghl.made) == made)
check("...the contact made for the text is renamed to the booking's name and used",
      (pid, "Verify", "Phonenumber") in ghl.renamed and ghl.notes[-1][0] == pid)
check("...not flagged as someone else's number", "PLEASE CHECK" not in ghl.notes[-1][1]
      and "Cell phone verified by text: Yes." in ghl.notes[-1][1])
print("--- ...even if GHL still shows the old name for a moment (its save says: duplicate of that contact)")
import requests as _rq  # noqa: E402
class Stale(GHL):
    def upsert_contact(self, first, last, phone, email, tags=None, extra=None):
        c = self.contacts.get(phone)
        if c and phone and (c.get("_old") or (c["firstName"], c["lastName"]) != (first, last)):
            resp = _rq.Response(); resp.status_code = 400
            resp._content = json.dumps({"message": "This location does not allow duplicated contacts.",
                                        "meta": {"contactName": "Kim Old", "contactId": c["id"], "matchingField": "phone"}}).encode()
            raise _rq.HTTPError("400 duplicate", response=resp)
        return GHL.upsert_contact(self, first, last, phone, email, tags, extra)

    def update_contact_name(self, cid, first, last):
        self.renamed.append((cid, first, last))   # renamed, but GHL's lookups still say "Kim Old" for a moment
        for c in self.contacts.values():
            if c["id"] == cid:
                c["_old"] = True
stale = Stale()
scheduler._clients = lambda: (None, stale)
r = c.post("/scheduler/verify/send", json={"phone": "12267714000", "first_name": "Kim", "last_name": "Old"})
sc = code_of(stale.sms[-1][1])
st = c.post("/scheduler/verify/check", json={"phone": "12267714000", "code": sc}).get_json()["token"]
kid = stale.contacts["+12267714000"]["id"]
r = c.post("/scheduler/book_many", json={"form": "main", "appointments": [dict(BODY, first_name="Kim", last_name="New",
           phone="+12267714000", phone_token=st, time="16:00", date=(d + timedelta(days=14)).isoformat())]})
check("still one contact: the booking uses the contact taken over, not flagged",
      r.status_code == 200 and len(stale.made) == 1 and stale.notes and stale.notes[-1][0] == kid
      and "PLEASE CHECK" not in stale.notes[-1][1])
scheduler._clients = lambda: (None, ghl)
before = list(ghl.renamed)
r = c.post("/scheduler/book_many", json={"form": "main", "appointments": [dict(BODY, first_name="Other", last_name="Person",
           phone="+12267714476", time="14:00", date=(d + timedelta(days=14)).isoformat())]})
check("only once: a later booking by someone else on that number doesn't rename it again",
      ghl.renamed == before and "PLEASE CHECK" in ghl.notes[-1][1])
pv._codes.pop("+14165550500", None)   # (asked for a code earlier in this test: no 30 s wait here)
r = c.post("/scheduler/verify/send", json={"phone": "14165550500", "first_name": "Zed", "last_name": "Zee"})
mum_code = code_of(ghl.sms[-1][1])
mt = c.post("/scheduler/verify/check", json={"phone": "14165550500", "code": mum_code}).get_json()["token"]
r = c.post("/scheduler/book_many", json={"form": "main", "appointments": [dict(BODY, first_name="Adam", last_name="Lewis",
           phone="+14165550500", phone_token=mt, time="15:00", date=(d + timedelta(days=14)).isoformat())]})
check("a contact that existed before the code (mum's) is never renamed",
      not any(x[0] == "MUM" for x in ghl.renamed) and ghl.contacts["+14165550500"]["firstName"] == "Sara")
pv.remember("C-RESTART", "+14165550321")
saved = json.load(open(pv.MADE_FILE))
check("the contacts made for codes are kept on disk: only the contact id, the number and the time",
      set(saved["C-RESTART"]) == {"phone", "at"} and saved["C-RESTART"]["phone"] == "+14165550321")
pv._made.clear()
check("...so a restart still knows them (and only for that number)",
      pv.claim("C-RESTART", "+14165550999") is False and pv.claim("C-RESTART", "+14165550321") is True
      and pv.claim("C-RESTART", "+14165550321") is False)
pv.remember("C-OLD", "+14165550322", now=time.time() - 2 * 86400)
check("...for a day only", pv.claim("C-OLD", "+14165550322") is False)

print("--- (Dec 15, 2:45 PM) a family books together on one phone, verified under a name none of them books with")
scheduler._hits.clear()
fam = GHL()
scheduler._clients = lambda: (None, fam)
c.post("/scheduler/verify/send", json={"phone": "12267714111", "first_name": "Typed", "last_name": "First"})
ft = c.post("/scheduler/verify/check", json={"phone": "12267714111", "code": code_of(fam.sms[-1][1])}).get_json()["token"]
fid = fam.contacts["+12267714111"]["id"]
day = (d + timedelta(days=21)).isoformat()
r = c.post("/scheduler/book_many", json={"form": "main", "appointments": [
    dict(BODY, first_name="Maria", last_name="Gomez", email="maria@test.com", phone="+12267714111", phone_token=ft, time="14:00", date=day),
    dict(BODY, first_name="Leo", last_name="Gomez", email="maria@test.com", phone="+12267714111", phone_token=ft, time="15:00", date=day)]})
mine = [n for n in fam.notes if n[0] == fid]
leo = [m for m in fam.made if m[0] == "Leo"]
check("the first patient (Maria) takes over the contact made for the code: renamed, one contact for the phone",
      r.status_code == 200 and (fid, "Maria", "Gomez") in fam.renamed and mine and "PLEASE CHECK" not in mine[-1][1])
check("...the second (Leo) gets his own contact without the shared phone and email, as any family booking",
      len(leo) == 1 and leo[0][2] == "" and leo[0][3] in ("", None) and "Shared contact details" in leo[0][4])
check("...his note says he shares Maria's details (not 'someone else's number'), and he isn't the renamed one",
      any("Booked in the same visit as Maria Gomez" in n[1] and "PLEASE CHECK" not in n[1] for n in fam.notes if n[0] != fid)
      and len(fam.renamed) == 1)
check("...both bookings say the cell was verified", sum("verified by text: Yes" in n[1] for n in fam.notes) == 2)

print("--- (Dec 22) the code's contact is booked under the SAME name; then someone else books with that phone")
two = GHL()
scheduler._clients = lambda: (None, two)
scheduler._hits.clear()
c.post("/scheduler/verify/send", json={"phone": "12267741474", "first_name": "Api", "last_name": "Free"})
t2 = c.post("/scheduler/verify/check", json={"phone": "12267741474", "code": code_of(two.sms[-1][1])}).get_json()["token"]
first_id = two.contacts["+12267741474"]["id"]
for f_, l_, hour in (("Api", "Free", "14:00"), ("Apifree", "Profound", "15:00")):
    r = c.post("/scheduler/book_many", json={"form": "main", "appointments": [
        dict(BODY, first_name=f_, last_name=l_, email=f"{f_}@test.com".lower(), phone="+12267741474", phone_token=t2, time=hour,
             date=(d + timedelta(days=28)).isoformat())]})
    check(f"{f_} {l_} is booked", r.status_code == 200)
other = [m for m in two.made if m[0] == "Apifree"]
check("the first patient keeps their contact: the second name doesn't take it over", two.renamed == []
      and two.contacts["+12267741474"]["firstName"] == "Api")
check("...the second gets a contact of their own, without the phone, tagged as sharing it",
      len(other) == 1 and other[0][2] == "" and "Shared contact details" in other[0][4])
check("...and the note is used up", pv.claim(first_id, "+12267741474") is False)
scheduler._clients = lambda: (None, ghl)
scheduler._hits.clear()   # (many test bookings from one address: the per-hour limit isn't what's tested here)
print("--- off for now, for every clinic (Patrice, Dec 23: 'remove the verify option for now')")
del config.PHONE_VERIFY
for cid_ in ("bk514768", "od230196"):
    os.environ["CLINIC_ID"] = cid_
    check(f"Demo Dental ({cid_}): off, no Verify button", c.get("/scheduler/config?form=main").get_json().get("phone_verify") is False)
os.environ["CLINIC_ID"] = "aroma"
check("any other clinic: off", c.get("/scheduler/config?form=main").get_json().get("phone_verify") is False)
n, m = len(ghl.sms), len(ghl.made)
r = c.post("/scheduler/verify/send", json={"phone": "14165550444", "first_name": "Al", "last_name": "Ko"})
check("off: no text sent, no contact made", r.status_code == 404 and len(ghl.sms) == n and len(ghl.made) == m)
check("off: no code can be checked", c.post("/scheduler/verify/check", json={"phone": "14165550444", "code": "123456"}).status_code == 404)
r = c.post("/scheduler/book_many", json={"form": "main", "appointments": [dict(BODY, phone="+14165550444", time="14:00",
                                                                                date=(d + timedelta(days=7)).isoformat())]})
check("off: booked as before, the note has no 'verified' line", r.status_code == 200 and "verified" not in ghl.notes[-1][1])
config.PHONE_VERIFY = "true"
check("CFG_PHONE_VERIFY true turns it on for another clinic", c.get("/scheduler/config?form=main").get_json().get("phone_verify") is True)
os.environ["CLINIC_ID"] = "bk514768"
config.PHONE_VERIFY = "false"
check("...and false turns it off again", c.get("/scheduler/config?form=main").get_json().get("phone_verify") is False)
del config.PHONE_VERIFY

print("\n" + ("all passed" if not failed else f"{failed} FAILED"))
sys.exit(1 if failed else 0)

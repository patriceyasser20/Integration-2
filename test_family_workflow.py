"""(Dec 11) A family booked with one phone and email, in a clinic whose GHL workflow sends the booking emails.
Patrice: "let the trigger send email for Sara and the server send for the kids", and no email twice to the clinic or
the patient.
  * Each booked patient's form goes to GHL's tracker with only the phone / email THEIR OWN contact has, so GHL can
    never file a kid's booking on Sara's contact (that ran Sara's workflow again: emails twice, with Sara's details).
  * A patient whose own contact has neither (a kid sharing both): no form to GHL (the workflow doesn't run for them);
    the server sends the clinic's email for that booking (To the calendar's team member, CC, BCC + Profound team), and
    the one confirmation listing the kids goes to the shared address (even with GHL's calendar email switched off).
  * Everyone else: the workflow only; the server's notes are dropped, the old alert email (SCHEDULER_ALERT_EMAILS)
    isn't sent.
  * The workflow's To: a custom value "Booking To - <calendar>" with the calendar's team member's email (Patrice:
    the team member set in the dashboard), used with To User Type "Custom Email".

    python test_family_workflow.py
"""
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
src = open(os.path.join(HERE, "test_scheduler.py"), encoding="utf-8").read()
exec(src.split('print("--- 1. config')[0])   # fake Open Dental / GHL, the scheduler app (c), book(), BODY, DAY
import scheduler  # noqa: E402
import booking_bcc  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


ghl.sent, ghl.switch = [], {"CAL1": False, "CAL2": False}   # the workflow clinic: GHL's calendar emails are off
ghl.patient_email_on = lambda cal: ghl.switch.get(cal, False)
ghl.send_email = lambda contact_id, subject, html: ghl.sent.append((contact_id, subject, html))


def get_contact(cid):
    for i, x in enumerate(ghl.contacts, 1):
        if f"C{i}" == cid:
            return {"contact": {"id": cid, "email": x[3]}}
    for e, o in ghl.owners.items():
        if o[0] == cid:
            return {"contact": {"id": cid, "email": e}}
    return {"contact": {"id": cid, "email": ""}}


ghl.get_contact = get_contact
descs = []
_real_create = type(ghl).create_calendar_appointment


def _create(cal, contact, s_, e_, title, user_id=None, notify=True, description=None):
    descs.append(description)
    return _real_create(ghl, cal, contact, s_, e_, title, user_id=user_id, notify=notify)


ghl.create_calendar_appointment = _create
fields = []
ghl.set_contact_fields = lambda cid, v: fields.append((cid, dict(v)))
scheduler._family_in_background = scheduler._send_family_emails   # inline here (a thread on the server)
WF = {"on": True}
scheduler._workflow_clinic = lambda: WF["on"]
notes = []
real_queue = booking_bcc.queue
booking_bcc.queue = lambda entry, folder=None: notes.append(dict(entry))
alerts = []
import clinic_notify  # noqa: E402
real_email = clinic_notify._email
clinic_notify._email = lambda subject, text: alerts.append(subject)
config.SCHEDULER_ALERT_EMAILS = ["front@clinic.test"]
real_bg = clinic_notify.send_in_background
clinic_notify.send_in_background = clinic_notify.send   # inline
D2 = (d + timedelta(days=9)).isoformat()


def many(*people):
    scheduler._hits.clear()
    return c.post("/scheduler/book_many", json={"appointments": [dict(BODY, date=D2, **p) for p in people]})


print("--- Sara and her two kids: one phone, one email")
ghl.owners = {}
nc = len(ghl.contacts)
r = many({"time": "10:00", "first_name": "Sara", "last_name": "Lewis", "email": "sara@t.com", "phone": "14165550400",
          "existing": "yes", "notes": ""},
         {"time": "10:00", "first_name": "Adam", "last_name": "Lewis", "email": "sara@t.com", "phone": "14165550400",
          "birth_date": "2015-02-03", "existing": "no", "notes": "Loose tooth"},
         {"time": "11:00", "first_name": "Lina", "last_name": "Lewis", "email": "sara@t.com", "phone": "14165550400",
          "birth_date": "2016-03-04", "existing": "no", "notes": ""})
rows = (r.get_json() or {}).get("appointments") or []
check("all three booked", r.status_code == 200 and len(rows) == 3 and all(x["ok"] for x in rows))
g = [x.get("ghl") for x in rows]
check("Sara's form to GHL: her phone and email (her own contact has them): the workflow runs once, for her",
      g[0] == {"email": "sara@t.com", "phone": "+14165550400"})
check("(Dec 12) Sara's appointment description: her own details, nothing added", descs[-3] ==
      "Phone: +14165550400<br>\nEmail: sara@t.com")
sara = [v for c_, v in fields if c_ == f"C{nc + 1}" and v.get("Booking Email")]
check("(Dec 12) Sara's own email and phone as typed (hers: no \"belongs to\")", sara
      and sara[-1]["Booking Email"] == "sara@t.com" and sara[-1]["Booking Phone"] == "(416) 555-0400")
check("Adam's and Lina's: no form (their contacts have neither): the workflow doesn't run for them",
      g[1] == {"email": "", "phone": ""} and g[2] == {"email": "", "phone": ""})
check("(Dec 12) Sara's form also names the rest of the family (\"Also booked\" in her GHL submission)",
      rows[0].get("also") == ["Adam Lewis", "Lina Lewis"] and not rows[1].get("also") and not rows[2].get("also"))
sara_id = f"C{nc + 1}"
mine = [x[1] for x in fields if x[0] == sara_id]
fam = mine[-1] if mine else {}
check("Sara's contact, last written: the whole family's appointments (the one email)",
      "Sara Lewis" in fam.get("Booking Treatment", "") and "Adam Lewis" in fam.get("Booking Treatment", "")
      and "Lina Lewis" in fam.get("Booking Treatment", "") and "11:00 AM" in fam.get("Booking Date and Time", ""))
check("... New Patient for each, and only the messages written", fam.get("Booking New Patient") ==
      "Sara Lewis: No; Adam Lewis: Yes; Lina Lewis: Yes" and fam.get("Booking Message") == "Adam Lewis: Loose tooth")
bl = fam.get("Booking Appointments", "").split("<br><br>")
check("(Dec 12) Booking Appointments: each patient one under the other", len(bl) == 3
      and bl[0].startswith("<b>Sara Lewis</b> (existing patient)<br>") and bl[0].endswith(" at 10:00 AM")
      and bl[1].startswith("<b>Adam Lewis</b> (new patient)<br>") and bl[1].endswith("<br>Message: Loose tooth")
      and bl[2].startswith("<b>Lina Lewis</b> (new patient)<br>") and bl[2].endswith(" at 11:00 AM"))
check("no confirmation from the server (the family's workflow email reaches sara@t.com)", ghl.sent == [])
check("no clinic email from the server (the workflow's one email has all three)",
      not [n for n in notes if n.get("server") == "1"] and len(notes) == 3)
check("the old alert email (SCHEDULER_ALERT_EMAILS): not sent (the workflow emails the clinic)", alerts == [])
fields.clear(); notes.clear()

print("--- the dad, with his own email, in the same visit: his own email")
nc = len(ghl.contacts)
r = many({"time": "15:00", "first_name": "Sara", "last_name": "Lewis", "email": "sara@t.com", "phone": "14165550400"},
         {"time": "15:00", "first_name": "Omar", "last_name": "Lewis", "email": "omar@t.com", "phone": "14165550400"},
         {"time": "16:00", "first_name": "Adam", "last_name": "Lewis", "email": "sara@t.com", "phone": "14165550400",
          "birth_date": "2015-02-03"})
g = [x.get("ghl") for x in (r.get_json() or {}).get("appointments") or []]
rr = (r.get_json() or {}).get("appointments") or []
check("Sara's form names Adam only (Omar has his own form)", rr and rr[0].get("also") == ["Adam Lewis"]
      and not rr[1].get("also"))
check("Omar's form: his own email (not the shared phone); Adam: none", g[1:] ==
      [{"email": "omar@t.com", "phone": ""}, {"email": "", "phone": ""}])
fam = [x[1] for x in fields if x[0] == f"C{nc + 1}"][-1:] or [{}]
check("Adam is in Sara's email (whose details he shares), Omar isn't", "Adam Lewis" in fam[0].get("Booking Treatment", "")
      and "Omar" not in fam[0].get("Booking Treatment", ""))
check("nothing from the server", ghl.sent == [] and not [n for n in notes if n.get("server") == "1"])
fields.clear(); notes.clear()

print("--- nobody to share with: the server emails")
real_contact = scheduler._contact
scheduler._contact = lambda ghl_, f, shares=None, info=None: (info.update(email_kept=False, phone_kept=False,
                                                                         email_owner="OLDX"), "CX")[1]
r = many({"time": "09:00", "first_name": "Kim", "last_name": "Nobody", "email": "x@t.com", "phone": "14165550700"})
scheduler._contact = real_contact
check("no form; the server's clinic email; the confirmation to the address's contact",
      (r.get_json() or {}).get("appointments", [{}])[0].get("ghl") == {"email": "", "phone": ""}
      and [n["name"] for n in notes if n.get("server") == "1"] == ["Kim Nobody"]
      and [x[0] for x in ghl.sent] == ["OLDX"])
ghl.sent.clear(); notes.clear(); fields.clear()

print("--- the email belongs to someone else, the phone is the patient's own")
ghl.owners = {"jade@t.com": ("OLDJ", "Jade", "Franklin")}
r = many({"time": "12:00", "first_name": "Ay", "last_name": "Test", "email": "jade@t.com", "phone": "14165550500"})
rows = (r.get_json() or {}).get("appointments") or []
check("the form to GHL: the phone only (GHL finds this patient's contact by it, never Jade's)",
      rows and rows[0].get("ghl") == {"email": "", "phone": "+14165550500"})
check("the workflow emails the clinic: no server email for it", not [n for n in notes if n.get("server") == "1"])
check("the patient's confirmation: from the server to that address (the workflow can't: no email on the contact)",
      len(ghl.sent) == 1 and ghl.sent[0][0] == "OLDJ")
check("(Dec 12) her form says whose the email is", rows and rows[0].get("belongs") == "Email belongs to: Jade Franklin"
      and not rows[0].get("name_only"))
mine = {}
for cid_, v in fields:
    if v.get("Booking Email"):
        mine = v
check("(Dec 12) the appointment's description says whose the email is", bool(descs) and descs[-1] ==
      "Phone: +14165550500<br>\nEmail: jade@t.com (belongs to Jade Franklin)")
check("(Dec 12) the workflow's clinic email can show the email she typed: Booking Email / Booking Phone on her contact",
      mine.get("Booking Email") == "jade@t.com (belongs to Jade Franklin)"
      and mine.get("Booking Phone") == "(416) 555-0500")
ghl.sent.clear(); notes.clear(); fields.clear(); ghl.owners = {}

print("--- (Dec 12) the email AND the phone belong to someone else (Nicolas Shawn's test)")
ghl.owners = {"janat@t.com": ("OLDN", "Jana", "Tadros"), "+14165550800": ("OLDN", "Jana", "Tadros")}
scheduler._hits.clear()
r = c.post("/scheduler/book_many", json={"appointments": [dict(BODY, date=(d + timedelta(days=16)).isoformat(), **{"time": "12:30", "first_name": "nicolas", "last_name": "shawn", "email": "janat@t.com",
          "phone": "14165550800", "existing": "no", "notes": "Broken crown"})]})
rows = (r.get_json() or {}).get("appointments") or []
check("no form to GHL at all (the phone went before: GHL ran the workflow on Jana's contact, without the details)",
      rows and rows[0].get("ok") and rows[0].get("ghl") == {"email": "", "phone": ""})
check("Nicolas's own contact: neither Jana's email nor her phone", ghl.contacts[-1][2:4] == ("", ""))
check("(Dec 12) no name-only form (D) unless the clinic is switched to test it", not rows[0].get("name_only"))
mine = [n for n in notes if n.get("server") == "1"]
check("the server's clinic email for it, with every detail", len(mine) == 1 and mine[0]["new"] == "Yes"
      and mine[0]["message"] == "Broken crown" and mine[0]["email"] == "janat@t.com"
      and mine[0]["phone"] == "+14165550800" and " at 12:30 PM" in mine[0]["when"] and mine[0]["name"] == "Nicolas Shawn")
subj, text = booking_bcc.clinic_message(mine[0] if mine else {}, "Demo Dental")
check("... worded like the workflow's clinic email", subj ==
      "New Website Appointment Form Opportunity in CRM - Immediate Attention Required"
      and text.startswith("Hi Demo Dental Team,\nThere is a new Appointment Form\n\nNew Patient? Yes\n")
      and "Patient Name: Nicolas Shawn" in text and f"Patient Treatment: {mine[0]['type'] if mine else '?'}" in text
      and "Message: Broken crown" in text)
check("(Dec 12) ... and says whose the details are", mine and mine[0].get("belongs") ==
      "Phone and email belong to: Jana Tadros" and "Phone and email belong to: Jana Tadros" in text)
sent = ghl.sent[0][2] if ghl.sent else ""
check("the patient's confirmation: worded like the workflow's, no address or phone", len(ghl.sent) == 1
      and ghl.sent[0][0] == "OLDN" and sent.startswith("<p>Hi Nicolas,</p>")
      and "Here are the details of your appointment:" in sent and "<b>Nicolas Shawn</b> (new patient)" in sent
      and "Message: Broken crown" in sent and "change or cancel" not in sent
      and "Questions or changes" not in sent)
check("(Dec 12) its subject: \"We received your Appointment - <clinic>\"",
      bool(ghl.sent) and ghl.sent[0][1].startswith("We received your Appointment - "))
ghl.sent.clear(); notes.clear(); fields.clear(); ghl.owners = {}

print("--- (Dec 12) the name-only form (D) is gone: the Demo Dental test made an empty second contact and a second,")
print("    empty clinic email (the form started the workflow on it)")
import clinic_registry  # noqa: E402
real_get = clinic_registry.get
clinic_registry.get = lambda cid: {"settings": {"CFG_GHL_NAME_ONLY_FORM": "1"}}   # even a clinic left switched on
ghl.owners = {"janat@t.com": ("OLDN", "Jana", "Tadros"), "+14165550800": ("OLDN", "Jana", "Tadros")}
scheduler._hits.clear()
r = c.post("/scheduler/book_many", json={"appointments": [dict(BODY, date=(d + timedelta(days=16)).isoformat(),
           time="15:00", first_name="kim", last_name="other", email="janat@t.com", phone="14165550800")]})
rows = (r.get_json() or {}).get("appointments") or []
clinic_registry.get = real_get
check("no name-only form, whatever the clinic's old setting", rows and rows[0].get("ok")
      and rows[0].get("ghl") == {"email": "", "phone": ""} and "name_only" not in rows[0]
      and not hasattr(scheduler, "_name_only_forms"))
ghl.sent.clear(); notes.clear(); fields.clear(); ghl.owners = {}

print("--- one booking (/scheduler/book)")
scheduler._hits.clear()
r = c.post("/scheduler/book", json=dict(BODY, date=D2, time="14:00", email="solo@t.com", phone="14165550600"))
check("the answer says what goes to GHL", r.status_code == 200
      and (r.get_json() or {}).get("ghl") == {"email": "solo@t.com", "phone": "+14165550600"})
check("no server email, no confirmation from us (the workflow sends both)",
      not ghl.sent and not [n for n in notes if n.get("server") == "1"])
notes.clear()

print("--- a clinic without the workflow (CFG_GHL_WORKFLOW_EMAIL \"0\"): as before")
WF["on"] = False
nc = len(ghl.contacts)
r = many({"time": "13:00", "first_name": "Sara", "last_name": "Lewis", "email": "sara@t.com", "phone": "14165550400"},
         {"time": "13:00", "first_name": "Adam", "last_name": "Lewis", "email": "sara@t.com", "phone": "14165550400",
          "birth_date": "2015-02-03"})
check("GHL's calendar email off: no confirmation from us (as before)", r.status_code == 200 and not ghl.sent)
check("no note marked for the server", not [n for n in notes if n.get("server") == "1"])
check("the old alert email still goes", len(alerts) == 1)
WF["on"] = True
booking_bcc.queue, clinic_notify._email, clinic_notify.send_in_background = real_queue, real_email, real_bg
config.SCHEDULER_ALERT_EMAILS = []

print("--- the front door: a workflow clinic's notes")
root = tempfile.mkdtemp()
for name, server in (("Sara Lewis", ""), ("Adam Lewis", "1")):
    booking_bcc.queue({"cal": "CAL-EM", "cal_name": "Emergencies", "name": name, "type": "Exam", "when": "Mon",
                       "phone": "+1416", "email": "sara@t.com", "server": server}, folder=os.path.join(root, "bk1"))
mails = []
n = booking_bcc.send_pending(["bk1"], root, workflow_for=lambda cid: True, lists_for=lambda cid: {"CAL-EM": ["b@x.t"]},
                             name_of=lambda cid: "Demo Dental", everyone=lambda: ["fadi@p.t"],
                             cc_for=lambda cid: {"CAL-EM": ["cc@x.t"]}, to_for=lambda cid: {},
                             wf_to_for=lambda cid: {"CAL-EM": "front@x.t"},
                             send_mail=lambda to, cc, bcc, s, t: mails.append((to, cc, bcc, s, t)) or True)
check("one email: Adam's, To the team member, CC, BCC + the Profound team", n == 1 and len(mails) == 1
      and mails[0][0] == ["front@x.t"] and mails[0][1] == ["cc@x.t"] and mails[0][2] == ["b@x.t", "fadi@p.t"]
      and "Patient Name: Adam Lewis" in mails[0][4])
check("both notes gone (Sara's dropped: the workflow sent hers)", booking_bcc.pending(os.path.join(root, "bk1")) == [])
booking_bcc.queue({"cal": "CAL-EM", "cal_name": "Emergencies", "name": "Lina Lewis", "type": "Exam", "when": "Mon",
                   "server": "1"}, folder=os.path.join(root, "bk1"))
mails.clear()
booking_bcc.send_pending(["bk1"], root, workflow_for=lambda cid: True, lists_for=lambda cid: {},
                         name_of=lambda cid: "Demo Dental", everyone=lambda: [], cc_for=lambda cid: {},
                         to_for=lambda cid: {}, wf_to_for=lambda cid: {"CAL-EM": "front@x.t"},
                         send_mail=lambda to, cc, bcc, s, t: mails.append((to, cc, bcc, s, t)) or True)
check("nobody but the team member: still sent to them", len(mails) == 1 and mails[0][0] == ["front@x.t"])
check("the note's field is kept", "server" in booking_bcc.FIELDS)

print("--- the workflow's To: \"Booking To - <calendar>\"")
from dashboard import custom_values  # noqa: E402
check("three names per calendar", custom_values.names("Emergencies") ==
      ("Booking CC - Emergencies", "Booking BCC - Emergencies", "Booking To - Emergencies"))


class R:
    def __init__(self, code, data):
        self.status_code, self._d = code, data

    def json(self):
        return self._d


sent = []
real_get, real_post, real_put = requests.get, requests.post, requests.put
requests.get = lambda url, **kw: R(200, {"customValues": []})
requests.post = lambda url, json=None, **kw: (sent.append(json), R(201, {"customValue": {
    "id": "V%d" % len(sent), "fieldKey": "{{ custom_values.x%d }}" % len(sent)}}))[1]
requests.put = lambda url, json=None, **kw: (sent.append(json), R(200, {}))[1]
real_loc, real_tok = custom_values.location_id, custom_values._token
custom_values.location_id = lambda cid: "LOC"
custom_values._token = lambda cid: ("https://api.test", "tok")
try:
    keys = custom_values.save_booking_values("bk1", [{"ghl_calendar_id": "CAL-EM", "name": "Emergencies"}],
                                             {"CAL-EM": ["cc@x.t"]}, {}, [], to={"CAL-EM": "front@x.t"})
    check("the team member's email written as \"Booking To - Emergencies\"",
          {"name": "Booking To - Emergencies", "value": "front@x.t"} in sent and "to" in (keys or {}).get("CAL-EM", {}))
    sent.clear()
    custom_values.save_booking_values("bk1", [{"ghl_calendar_id": "CAL-EM", "name": "Emergencies"}], {}, {}, [], to={})
    check("no team member known: no To value written (an empty one would send nowhere)",
          not [x for x in sent if x["name"].startswith("Booking To")])
finally:
    requests.get, requests.post, requests.put = real_get, real_post, real_put
    custom_values.location_id, custom_values._token = real_loc, real_tok

print("--- the booking form (a browser): GHL gets only the patient's own phone / email")
ns = {"__file__": os.path.join(HERE, "test_ghl_one_submission.py"), "__name__": "ghl_one"}
exec(open(ns["__file__"], encoding="utf-8").read().split("if sync_playwright:")[0], ns)
if ns["sync_playwright"]:
    with ns["sync_playwright"]() as pw:
        try:
            br = pw.chromium.launch()
        except Exception as e:
            print("(no browser here, skipped: " + str(e).splitlines()[0][:100] + ")")
            br = None
        if br:
            row = {"ok": True, "name": "Ann Lee", "type": "Dental Emergency", "when": "Mon, Dec 14 at 9:30 AM"}
            ns["BOOKED"] = {"appointments": [dict(row, ghl={"email": "ann@example.com", "phone": "+14165550123"})]}
            check("her own phone and email: 1 form, with her email", ns["run"](br, lambda pg: None)[1] == ["Ann|ann@example.com"])
            ns["BOOKED"] = {"appointments": [dict(row, ghl={"email": "", "phone": "+14165550123"})]}
            check("the email isn't hers: the form without it", ns["run"](br, lambda pg: None)[1] == ["Ann|"])
            ns["BOOKED"] = {"appointments": [dict(row, ghl={"email": "", "phone": ""})]}
            check("neither is hers (a kid): no form at all", ns["run"](br, lambda pg: None)[1] == [])
            ns["BOOKED"] = {"appointments": [row]}
            check("an older server that doesn't say: as before (what was typed)",
                  ns["run"](br, lambda pg: None)[1] == ["Ann|ann@example.com"])
            ns["PAGE"] = ns["PAGE"].replace("+'|'+(f.querySelector('[name=email]')||{}).value",
                                            "+'|'+(f.querySelector('[name=email]')||{}).value+'|'+"
                                            "((f.querySelector('[name=also_booked]')||{}).value||'')")
            ns["BOOKED"] = {"appointments": [dict(row, ghl={"email": "ann@example.com", "phone": "+1"},
                                                  also=["Adam Lee", "Lina Lee"])]}
            check("(Dec 12) her form carries \"Also booked: Adam Lee, Lina Lee\"",
                  ns["run"](br, lambda pg: None)[1] == ["Ann|ann@example.com|Adam Lee, Lina Lee"])
            ns["BOOKED"] = {"appointments": [dict(row, ghl={"email": "ann@example.com", "phone": "+1"})]}
            check("... and no such field when nobody else is in it",
                  ns["run"](br, lambda pg: None)[1] == ["Ann|ann@example.com|"])
            ns["PAGE"] = ns["PAGE"].replace("((f.querySelector('[name=also_booked]')||{}).value||'')",
                                            "((f.querySelector('[name=also_booked]')||{}).value||'')+'|'+"
                                            "((f.querySelector('[name=shared_details]')||{}).value||'')+'|'+"
                                            "((f.querySelector('[name=phone]')||{}).value||'')")
            ns["BOOKED"] = {"appointments": [dict(row, ghl={"email": "", "phone": "+14165550123"},
                                                  belongs="Email belongs to: Jade Franklin")]}
            check("(Dec 12) her form says whose the email is", ns["run"](br, lambda pg: None)[1] ==
                  ["Ann|||Email belongs to: Jade Franklin|+14165550123"])
            ns["BOOKED"] = {"appointments": [dict(row, ghl={"email": "", "phone": ""}, name_only=True,
                                                  belongs="Phone and email belong to: Jana Tadros")]}
            check("(D removed) neither phone nor email of their own: no form, even if an old server asks",
                  ns["run"](br, lambda pg: None)[1] == [])
            br.close()
else:
    print("(Playwright isn't installed here: skipped)")

print(f"\n{'ALL PASSED' if not failed else str(failed) + ' FAILED'}")
sys.exit(1 if failed else 0)

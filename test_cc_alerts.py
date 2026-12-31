"""Booking alerts as one email with a real CC (Dec 7, option a): the Profound server sends each online booking as one
email, To the calendar's team member, CC the others (everyone sees who else got it), BCC the clinic's hidden copies
and the Profound team, with the same details as GHL's own email (patient, phone, email, service, time). GHL's own
email to the team member and to the CC list is then switched off, so nobody gets it twice; the patient's email is
left as it is. Only when the team member's email is known and the Profound server can send emails: otherwise GHL
keeps sending, as before.  python test_cc_alerts.py"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_part21.py"), encoding="utf-8").read()
exec(src.split('print("--- the Booking alerts card")')[0])   # bk100001: a form on CAL-EM, admin (a), fake GHL
import booking_bcc  # noqa: E402
import email_sender  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


print("--- the booking form leaves a note with the details GHL's email has")
folder = os.path.join(ROOT, "bk100001")
booking_bcc.queue({"cal": "CAL-EM", "cal_name": "Emergencies", "name": "Molly Bell", "type": "Dental Emergency",
                   "when": "Wednesday, December 9, 2026 at 3:30 PM", "phone": "+12267561548", "email": "molly@gmail.com"},
                  folder)
note = booking_bcc.pending(folder)[0][1]
check("the note keeps the phone and email (for the one email; deleted once sent)",
      note["phone"] == "+12267561548" and note["email"] == "molly@gmail.com")
src_s = open(os.path.join(HERE, "scheduler.py"), encoding="utf-8").read()
check("the booking form passes them (one patient and several; several: after Oryx's answer, Dec 31)",
      len(re.findall(r"_bcc_note\(cal, [^\n]*phone=f\[.phone.\], email=f\[.email.\]", src_s)) == 1
      and len(re.findall(r"bcc\.append\(\(i, \(\(cal, [^\n]*\n\s*phone=f\[.phone.\], email=f\[.email.\]", src_s)) == 1 and "_bcc_note(*args_, **more_)" in src_s)

print("--- the one email")
mails, copies = [], []
n = booking_bcc.send_pending(
    ["bk100001"], ROOT, lists_for=lambda cid: {"CAL-EM": ["hidden@clinic.com"]}, name_of=lambda cid: "Trio Dentistry",
    send=lambda to, s, t: copies.append(to) or True, everyone=lambda: ["lina@profound.test", "fadi@profound.test"],
    to_for=lambda cid: {"CAL-EM": "dr.amal@clinic.com"}, cc_for=lambda cid: {"CAL-EM": ["front@clinic.com", "dr.lee@clinic.com"]},
    send_mail=lambda to, cc, bcc, s, t: mails.append((to, cc, bcc, s, t)) or True)
m = mails[0] if mails else ((), (), (), "", "")
check("one email: To the team member, CC the others, BCC the hidden copies and the Profound team",
      len(mails) == 1 and m[0] == ["dr.amal@clinic.com"] and m[1] == ["front@clinic.com", "dr.lee@clinic.com"]
      and m[2] == ["hidden@clinic.com", "lina@profound.test", "fadi@profound.test"] and copies == [])
check("with GHL's details: patient, service, date and time, phone, email, the clinic",
      all(x in m[4] for x in ("Molly Bell", "Dental Emergency", "Wednesday, December 9, 2026 at 3:30 PM", "+12267561548",
                              "molly@gmail.com", "Trio Dentistry")) and "Molly Bell" in m[3])
check("sent, so the note (with the phone and email) is gone", booking_bcc.pending(folder) == [] and n == 1)
booking_bcc.queue({"cal": "CAL-EM", "name": "Bo", "phone": "1", "email": "b@x.co"}, folder)
booking_bcc.send_pending(["bk100001"], ROOT, lists_for=lambda cid: {}, name_of=lambda cid: "T", send=lambda *a: True,
                         everyone=lambda: [], to_for=lambda cid: {"CAL-EM": "dr@x.co"}, cc_for=lambda cid: {},
                         send_mail=lambda *a: False)
check("not taken: the note is kept and tried again", len(booking_bcc.pending(folder)) == 1)
booking_bcc.send_pending(["bk100001"], ROOT, lists_for=lambda cid: {"CAL-EM": ["h@x.co"]}, name_of=lambda cid: "T",
                         send=lambda to, s, t: copies.append((to, t)) or True, everyone=lambda: [], to_for=lambda cid: {},
                         cc_for=lambda cid: {}, send_mail=lambda *a: mails.append("no") or True)
check("a calendar GHL still emails (no team member saved): only the hidden copies, without the phone or email",
      [c[0] for c in copies] == ["h@x.co"] and "b@x.co" not in copies[0][1] and "Phone" not in copies[0][1] and mails[-1] != "no")

print("--- GHL's own email to the team member and the CC list off, the patient's left alone")
calls.clear()
existing[:] = [{"_id": f"{r}-{k}", "receiverType": r, "channel": "email", "notificationType": k, "isActive": True}
               for r in ("assignedUser", "emails") for k in ("booked", "confirmation")]
import importlib.util  # noqa: E402
spec = importlib.util.spec_from_file_location("calendars_fresh", os.path.join(HERE, "dashboard", "calendars.py"))
fresh = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fresh)          # the real one (this test's GHL stand-in replaced the dashboard's)
fresh._token = lambda cid: ("https://ghl.test", "TOK")
requests.get, requests.post, requests.put = fake("get"), fake("post"), fake("put")
fresh.set_booking_alerts("bk100001", "CAL-EM", ["front@clinic.com"], patient=True, profound_sends=True)
puts = {c[1].rsplit("/", 1)[1]: c[2] for c in calls if c[0] == "put"}
check("the team member's and the CC list's GHL emails switched off (both kinds)",
      all(puts.get(f"{r}-{k}", {}).get("isActive") is False for r in ("assignedUser", "emails") for k in ("booked", "confirmation")))
check("the patient's 'Appointment confirmed' email as chosen (on)",
      any(any({"receiverType": "contact", "channel": "email", "notificationType": "confirmation", "isActive": True}.items()
              <= x.items() for x in (c[2] or [])) for c in calls if c[0] == "post"))

print("--- saving the card")
calendars._token = lambda cid: ("https://ghl.test", "TOK")
calendars.team_member_email = lambda cid, cal, user=None: {"CAL-EM": "dr.amal@clinic.com"}.get(cal, "")
got = []
calendars.set_booking_alerts = lambda cid, cal, emails, patient=None, profound_sends=False: got.append((cal, emails, profound_sends))
email_sender.configured = lambda: False
r = a.post(base, data=dict(BASE_FORM, csrf=csrf_of(a.get(base)), to="alerts", **{"alerts_CAL-EM": "front@clinic.com", "patient_CAL-EM": "1"}))
st = clinic_registry.get("bk100001")["settings"]
check("the server can't send emails yet: GHL keeps sending (nothing switched off, no 'To' kept)",
      got == [("CAL-EM", ["front@clinic.com"], False)] and "CFG_GHL_BOOKING_TO" not in st)
email_sender.configured = lambda: True
got.clear()
r = a.post(base, data=dict(BASE_FORM, csrf=csrf_of(a.get(base)), to="alerts", **{"alerts_CAL-EM": "front@clinic.com", "patient_CAL-EM": "1"}))
st = clinic_registry.get("bk100001")["settings"]
check("it can: the one email from Profound, GHL's switched off, the team member kept as 'To'",
      got == [("CAL-EM", ["front@clinic.com"], True)] and json.loads(st["CFG_GHL_BOOKING_TO"]) == {"CAL-EM": "dr.amal@clinic.com"})
check("the front door reads them: To and CC for each calendar",
      booking_bcc.to_lists("bk100001") == {"CAL-EM": "dr.amal@clinic.com"}
      and booking_bcc.cc_lists("bk100001").get("CAL-EM") == ["front@clinic.com"])
pg = a.get(base).get_data(as_text=True)
check("(Dec 17) the Setup card points to each form, where a real CC is explained",
      "set on each form" in pg and "sees who else got it" in open(os.path.join(HERE, "dashboard", "templates",
                                                                         "booking_form.html"), encoding="utf-8").read())
calendars.team_member_email = lambda cid, cal, user=None: ""
got.clear()
r = a.post(base, data=dict(BASE_FORM, csrf=csrf_of(a.get(base)), to="alerts", **{"alerts_CAL-EM": "front@clinic.com", "patient_CAL-EM": "1"}))
st = clinic_registry.get("bk100001")["settings"]
check("the team member's email can't be read: GHL sends again, nothing is lost",
      got == [("CAL-EM", ["front@clinic.com"], False)] and json.loads(st["CFG_GHL_BOOKING_TO"]) == {})

print("\nall passed" if not failed else f"\n{failed} FAILED")
sys.exit(1 if failed else 0)

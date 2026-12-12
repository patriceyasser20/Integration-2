"""BCC on booking alerts (Dec 4, part 35):  python test_part35.py
GHL's own booking alert can't BCC, so each calendar's BCC addresses get a hidden copy of every online booking from
the server, sent with the alert Gmail (ALERT_SMTP_*, only in the front door's process). The clinic's booking form
leaves a note per booking in its folder (booking_bcc/); the front door's watchdog sends them within a minute, one
email per address (nobody sees the others), and deletes the note. No BCC for that calendar: deleted, nothing sent;
Gmail not answering: tried again (for a day). It never holds up or breaks a booking."""
import json
import os
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import booking_bcc  # noqa: E402
import server_alerts  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


root = tempfile.mkdtemp()
os.makedirs(os.path.join(root, "bk1"))
os.makedirs(os.path.join(root, "od1"))
B1 = os.path.join(root, "bk1")
ENTRY = {"cal": "CAL-A", "cal_name": "New Patient", "name": "Leo Tester", "type": "New Patient Exam",
         "when": "Saturday, December 5, 2026 at 11:00 AM"}

print("--- the clinic's booking form leaves a note")
booking_bcc.queue(dict(ENTRY, phone="+14165550199", email="pat@x.com", dob="1990-04-02"), folder=B1)
notes = booking_bcc.pending(B1)
check("one note per booking, in the clinic's folder", len(notes) == 1 and notes[0][1]["name"] == "Leo Tester"
      and notes[0][0].startswith(os.path.join(B1, "booking_bcc")))
check("... with the phone and email for the one email (Dec 7, option a: deleted once sent), never the birth date",
      set(notes[0][1]) <= {"at", "cal", "cal_name", "name", "type", "when", "phone", "email", "server", "new", "message", "belongs"} and "dob" not in notes[0][1]
      and notes[0][1]["phone"] == "+14165550199")

for f in [p for p, _n in booking_bcc.pending(B1)]:
    os.remove(f)
os.environ.pop("CLINIC_CHILD", None)
here = os.getcwd()
os.chdir(root)
booking_bcc.queue(ENTRY)
check("not a clinic started by the front door (a test, a script): no note anywhere", not os.path.exists(
    os.path.join(root, "booking_bcc")) and booking_bcc.pending(B1) == [])
os.environ.update(CLINIC_CHILD="1", DATA_DIR=B1)
booking_bcc.queue(ENTRY)
check("a clinic process: the note in its own folder (DATA_DIR)", len(booking_bcc.pending(B1)) == 1)
os.environ.pop("CLINIC_CHILD")
os.environ.pop("DATA_DIR")
os.chdir(here)
print("--- the front door sends them")   # (Dec 11: the Profound team list, its own test, set empty here; these clinics don't use a GHL workflow)
sent = []
LISTS = {"bk1": {"CAL-A": ["lina@profound.test", "fadi@profound.test"]}, "od1": {}}
NAMES = {"bk1": "Demo Dental", "od1": "Welland"}
fake_send = lambda to, subject, text: sent.append((to, subject, text)) or True
n = booking_bcc.send_pending(["bk1", "od1"], root, lists_for=LISTS.get, name_of=NAMES.get, send=fake_send, everyone=lambda: [], workflow_for=lambda cid: False)
check("one email per BCC address (each sees only itself: hidden from the others)", n == 2
      and [x[0] for x in sent] == ["lina@profound.test", "fadi@profound.test"])
subject, text = sent[0][1], sent[0][2]
check("it says who booked, what, when, the calendar and the clinic", "Leo Tester" in subject and "Demo Dental" in subject
      and all(x in text for x in ("Leo Tester", "New Patient Exam", "Saturday, December 5, 2026 at 11:00 AM",
                                  "New Patient", "Demo Dental")))
check("no line about the dashboard at the end (Dec 4: removed)", "hidden copy" not in text and "dashboard" not in text
      and text.rstrip().endswith("Demo Dental"))
check("the note is gone once sent", booking_bcc.pending(B1) == [])
sent.clear()
booking_bcc.queue(dict(ENTRY, cal="CAL-B"), folder=B1)
booking_bcc.send_pending(["bk1"], root, lists_for=LISTS.get, name_of=NAMES.get, send=fake_send, everyone=lambda: [], workflow_for=lambda cid: False)
check("a calendar without BCC: nothing sent, the note deleted", sent == [] and booking_bcc.pending(B1) == [])
booking_bcc.queue(ENTRY, folder=B1)
booking_bcc.send_pending(["bk1"], root, lists_for=LISTS.get, name_of=NAMES.get, send=lambda *a: False, everyone=lambda: [], workflow_for=lambda cid: False)
check("Gmail doesn't take it: the note is kept, to try again", len(booking_bcc.pending(B1)) == 1)
booking_bcc.send_pending(["bk1"], root, lists_for=LISTS.get, name_of=NAMES.get, send=fake_send, everyone=lambda: [], workflow_for=lambda cid: False)
check("... and sent at the next look", len(sent) == 2 and booking_bcc.pending(B1) == [])
sent.clear()
booking_bcc.queue(ENTRY, folder=B1)
path = booking_bcc.pending(B1)[0][0]
old = time.time() - 25 * 3600
os.utime(path, (old, old))
booking_bcc.send_pending(["bk1"], root, lists_for=LISTS.get, name_of=NAMES.get, send=lambda *a: False, everyone=lambda: [], workflow_for=lambda cid: False)
check("a note over a day old that still can't be sent: dropped (never piles up)", booking_bcc.pending(B1) == [])
booking_bcc.queue(ENTRY, folder=B1)
booking_bcc.send_pending(["bk1"], root, lists_for=lambda cid: (_ for _ in ()).throw(RuntimeError("db down")),
                         name_of=NAMES.get, send=fake_send, workflow_for=lambda cid: False)
check("the BCC lists can't be read: kept for the next look, nothing sent", sent == [] and len(booking_bcc.pending(B1)) == 1)
booking_bcc.send_pending(["bk1"], root, lists_for=LISTS.get, name_of=NAMES.get, send=fake_send, everyone=lambda: [], workflow_for=lambda cid: False)
sent.clear()

print("--- the watchdog's look")
looked = []
real = booking_bcc.send_pending
booking_bcc.send_pending = lambda clinics, data_root, **k: looked.append((list(clinics), data_root)) or 0
server_alerts._started[0] = time.time()          # just started: the problem alerts wait 5 minutes...
server_alerts.look(["bk1"], root)
check("... the BCC copies don't (sent at every look)", looked == [(["bk1"], root)])
booking_bcc.send_pending = real

print("--- one email, by the booking mailbox (Dec 5: never the alert Gmail)")
smtp = []


class FakeSMTP:
    def __init__(self, host, port, timeout=None):
        smtp.append(("open", host, port))

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def starttls(self):
        smtp.append(("tls",))

    def login(self, user, password):
        smtp.append(("login", user, password))

    def send_message(self, msg):
        smtp.append(("send", msg["To"], msg["From"], msg["Subject"], msg.get("Bcc")))


import smtplib  # noqa: E402
real_smtp = smtplib.SMTP
smtplib.SMTP = FakeSMTP
ALERT = {"ALERT_EMAIL_TO": "owner@x.com", "ALERT_SMTP_USER": "patrice@gmail.test", "ALERT_SMTP_PASSWORD": "abcd efgh"}
try:
    check("only the alert Gmail set: NO copy sent (it's for server problems only)",
          booking_bcc.send_one("lina@profound.test", "s", "t", environ=ALERT) is False and not smtp)
    env = dict(ALERT, BOOKING_SMTP_USER="bookings@profound.test", BOOKING_SMTP_PASSWORD="wxyz 1234",
               BOOKING_SMTP_FROM_NAME="Profound Connector")
    ok = booking_bcc.send_one("lina@profound.test", "New online booking", "text", environ=env)
    check("the booking mailbox set: sent from it (its own sign-in, never the alert Gmail's), to that address only",
          ok and ("login", "bookings@profound.test", "wxyz1234") in smtp and smtp[-1][:4] == (
              "send", "lina@profound.test", "Profound Connector <bookings@profound.test>", "New online booking")
          and smtp[-1][4] is None and not any("patrice@gmail.test" in str(x) for x in smtp))
    smtp.clear()
    booking_bcc.send_one("x@y.com", "s", "t", environ={"BOOKING_SMTP_USER": "b@p.test", "BOOKING_SMTP_PASSWORD": "pw",
                                                       "BOOKING_SMTP_HOST": "smtp.office365.com"})
    check("no sender name: just the address; another mail server can be set", smtp[0] == ("open", "smtp.office365.com", 587)
          and smtp[-1][2] == "b@p.test")
finally:
    smtplib.SMTP = real_smtp
smtplib.SMTP = FakeSMTP
try:
    smtp.clear()
    ok = booking_bcc.send_one("lina@profound.test", "New online booking", "t", environ={
        "BOOKING_SMTP_HOST": "smtp.resend.com", "BOOKING_SMTP_USER": "resend", "BOOKING_SMTP_PASSWORD": "re_key",
        "BOOKING_SMTP_FROM": "notification@profoundconnector.com", "BOOKING_SMTP_FROM_NAME": "Profound Connector"})
    check("a sending service (Dec 5): signs in with its own user name, sends FROM notification@profoundconnector.com",
          ok and ("login", "resend", "re_key") in smtp and smtp[-1][2] == "Profound Connector <notification@profoundconnector.com>")
finally:
    smtplib.SMTP = real_smtp
import launcher  # noqa: E402
child = launcher.child_environment("bk1", ["bk1"], {"BOOKING_SMTP_USER": "b@p.test", "BOOKING_SMTP_PASSWORD": "pw",
                                                     "BOOKING_SMTP_FROM": "n@p.test"},
                                   9000, root)
check("the booking mailbox is kept out of the clinics' processes (front door only)",
      "BOOKING_SMTP_USER" not in child and "BOOKING_SMTP_PASSWORD" not in child and "BOOKING_SMTP_FROM" not in child)

if failed:
    print(f"{failed} failed")
    sys.exit(1)
print("\nALL PART 35 TESTS PASSED")

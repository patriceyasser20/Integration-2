"""Email sending through Resend, set on the dashboard (Dec 5, part 45):  python test_part45.py
Admin > Email sending (Profound admins only): the Resend API key (kept encrypted in the vault, never shown again),
the From address (notification@profoundconnector.com) and name; Save, Send a test email to me, Remove the key.
The bookings' BCC copies then go through Resend (booking_bcc.py); without a key: the mail settings on Render, else
nothing (never the alert Gmail)."""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_part19.py"), encoding="utf-8").read()
exec(src.split('print("--- Profound sees everything")')[0])   # Profound admin a, clinic access open
import requests  # noqa: E402
import booking_bcc  # noqa: E402
import email_sender  # noqa: E402

posts = []


class R:
    def __init__(self, code, data):
        self.status_code, self._d, self.text = code, data, json.dumps(data)

    def json(self):
        return self._d


answer = {"r": R(200, {"id": "em_1"})}
real_post = requests.post
requests.post = lambda url, json=None, headers=None, timeout=None, **k: posts.append((url, json, headers)) or answer["r"]
PAGE = "/dashboard/email-sending"
KEY = "re_SECRET_abc123"

print("--- the page")
pg = a.get(PAGE).get_data(as_text=True)
check("Profound admins: the page works (by its address), but hidden from the menu (Dec 6)", "Email sending" in pg
      and 'name="resend_key"' in pg and f'href="{PAGE}"' not in pg
      and f'href="{PAGE}"' not in a.get("/dashboard/users").get_data(as_text=True))
check("... the From address and name filled in by default", 'value="notification@profoundconnector.com"' in pg
      and 'value="Profound Connector"' in pg)
check("the key box is a password box, empty", re.search(r'<input type="password"[^>]*name="resend_key"[^>]*value=""', pg)
      is not None or re.search(r'<input type="password"[^>]*name="resend_key"(?![^>]*value=)', pg) is not None)
ca = login("admin@clinic.com")
check("a clinic account: not there", ca.get(PAGE).status_code in (403, 404) and "Email sending" not in
      ca.get("/dashboard/ghl_only/bk100001/booking").get_data(as_text=True))

print("--- saving the key")
tok = csrf_of(a.get(PAGE))
r = a.post(PAGE, data={"csrf": tok, "action": "save", "resend_key": f"  {KEY} ", "from_email": "notification@profoundconnector.com",
                       "from_name": "Profound Connector"})
s = email_sender.settings()
check("saved, encrypted in the vault (not a setting file)", r.status_code in (200, 302) and s.get("key") == KEY
      and not any(KEY in open(os.path.join(dp, f), errors="ignore").read()
                  for dp, _d, fs in os.walk(os.environ["DATA_ROOT"]) for f in fs if not f.endswith(".db")))
pg = a.get(PAGE).get_data(as_text=True)
check("never shown again: only that it's saved, when and by whom", KEY not in pg and "abc123" not in pg
      and "A key is saved" in pg and "by boss@profoundmarketing.com" in pg)
r = a.post(PAGE, data={"csrf": csrf_of(a.get(PAGE)), "action": "save", "resend_key": "",
                       "from_email": "hello@profoundconnector.com", "from_name": "Profound"})
s = email_sender.settings()
check("saving with the key box empty keeps the key (changes the From only)", s.get("key") == KEY
      and s.get("from") == "hello@profoundconnector.com" and s.get("name") == "Profound")
r = a.post(PAGE, data={"csrf": csrf_of(a.get(PAGE)), "action": "save", "resend_key": "",
                       "from_email": "not-an-email", "from_name": "X"})
check("a From that isn't an email: refused, nothing changed", "From" in r.get_data(as_text=True)
      and email_sender.settings().get("from") == "hello@profoundconnector.com")

print("--- the test email")
posts.clear()
r = a.post(PAGE, data={"csrf": csrf_of(a.get(PAGE)), "action": "test"})
url, body, headers = posts[-1] if posts else ("", {}, {})
check("sent through Resend's API, with the key, from the From, to the admin who asked",
      url == "https://api.resend.com/emails" and headers.get("Authorization") == f"Bearer {KEY}"
      and body.get("from") == "Profound <hello@profoundconnector.com>" and body.get("to") == ["boss@profoundmarketing.com"]
      and "sent" in r.get_data(as_text=True).lower())
answer["r"] = R(403, {"message": "The profoundconnector.com domain is not verified."})
r = a.post(PAGE, data={"csrf": csrf_of(a.get(PAGE)), "action": "test"})
check("Resend refuses: its reason on the page", "not verified" in r.get_data(as_text=True))
answer["r"] = R(200, {"id": "em_2"})

print("--- the BCC copies use it")
posts.clear()
ok = booking_bcc.send_one("lina@profound.test", "New online booking: X - Demo", "text", environ={
    "BOOKING_SMTP_USER": "smtp@x.test", "BOOKING_SMTP_PASSWORD": "pw"})
check("a key saved: the copy goes through Resend (not the mail settings), to that one address",
      ok and posts and posts[-1][1]["to"] == ["lina@profound.test"] and posts[-1][1]["subject"].startswith("New online"))
answer["r"] = R(500, {"message": "down"})
check("Resend failing: not sent (the note waits for the next look)", booking_bcc.send_one("x@y.test", "s", "t", environ={}) is False)
answer["r"] = R(200, {"id": "em_3"})

print("--- removing it")
r = a.post(PAGE, data={"csrf": csrf_of(a.get(PAGE)), "action": "remove"})
check("removed: no key any more", email_sender.settings().get("key") in (None, ""))
posts.clear()
check("... the copies stop (nothing configured)", booking_bcc.send_one("x@y.test", "s", "t", environ={}) is False and not posts)
log = [e for e in store.read_audit(500) if "email sending" in str(e).lower()]
check("each change is in the activity log, never the key", len(log) >= 4 and not any(KEY in str(e) for e in log))
requests.post = real_post

if failed:
    print(f"{failed} failed")
    sys.exit(1)
print("\nALL PART 45 TESTS PASSED")

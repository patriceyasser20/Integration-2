"""Booking alerts from the GHL calendar itself, set from the dashboard (Dec 3, part 21):  python test_part21.py
Instead of a GHL workflow, each booking calendar's own notification tells the clinic about a new booking: by email to
the calendar's team member (the assigned user), and to any extra emails. A calendar made with "Create new calendar in
GHL" gets it straight away (its extra emails typed there); the Online booking tab's "Booking alerts" card sets it on
every calendar the forms use."""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_part19.py"), encoding="utf-8").read()
exec(src.split('print("--- Profound sees everything")')[0])   # bk100001: form "emergency" on CAL-EM, clinic access open
import requests  # noqa: E402

print("--- the emails")
check("emails: commas, spaces or lines; trimmed, lower-case, each once",
      calendars.parse_emails(" Front@Clinic.com, b@x.co\n\nfront@clinic.com ") == (["front@clinic.com", "b@x.co"], None))
check("none: an empty list", calendars.parse_emails("  ") == ([], None))
_e, err = calendars.parse_emails("front@clinic.com, not-an-email")
check("refused: one that isn't an email (named)", err is not None and "not-an-email" in err)
_e, err = calendars.parse_emails(", ".join(f"u{i}@x.com" for i in range(11)))
check("refused: more than 10", err is not None and "10" in err)

print("--- GHL: the calendar's booking alert")
calls, existing, codes = [], [], {"get": 200, "post": 200, "put": 200}


class Resp:
    def __init__(self, code, data):
        self.status_code, self._d = code, data

    def json(self):
        return self._d


def fake(method):
    def go(url, json=None, headers=None, params=None, timeout=None, **kw):
        calls.append((method, url, json, (headers or {}).get("Version")))
        if method == "get":
            return Resp(codes["get"], list(existing))
        return Resp(codes[method], [] if method == "post" else {"message": "ok"} if codes[method] < 400 else
                    {"message": "no access"})
    return go


real = (requests.get, requests.post, requests.put)
requests.get, requests.post, requests.put = fake("get"), fake("post"), fake("put")
real_token = calendars._token
calendars._token = lambda cid: ("https://ghl.test", "TOK")
try:
    calendars.set_booking_alerts("bk100001", "CAL-1", ["front@clinic.com"])
    posts = [c for c in calls if c[0] == "post"]
    check("none there yet: created, by email when booked, to the team member and to the extra emails",
          [c[0] for c in calls] == ["get", "post"] and posts[0][1] == "https://ghl.test/calendars/CAL-1/notifications"
          and posts[0][3] == "2021-04-15" and posts[0][2] == [
              {"receiverType": "assignedUser", "channel": "email", "notificationType": k, "isActive": True}
              if r == "a" else {"receiverType": "emails", "channel": "email", "notificationType": k, "isActive": True,
                                "additionalEmailIds": ["front@clinic.com"]}
              for k in ("booked", "confirmation") for r in ("a", "e")])
    check("... both of GHL's 'Appointment booked': unconfirmed ('booked') AND confirmed ('confirmation', what the "
          "form books)", {x["notificationType"] for x in posts[0][2]} == {"booked", "confirmation"})
    calls.clear()
    existing[:] = [{"_id": "N1", "receiverType": "assignedUser", "channel": "email", "notificationType": "booked",
                    "isActive": False},
                   {"_id": "N2", "receiverType": "emails", "channel": "email", "notificationType": "booked",
                    "isActive": True, "additionalEmailIds": ["old@clinic.com"]},
                   {"_id": "N3", "receiverType": "contact", "channel": "email", "notificationType": "booked",
                    "isActive": True}]
    calendars.set_booking_alerts("bk100001", "CAL-1", ["a@clinic.com", "b@clinic.com"])
    puts = {c[1].rsplit("/", 1)[1]: c[2] for c in calls if c[0] == "put"}
    check("already there: updated (switched on, the new emails); the confirmed ones made; the patient's own left alone",
          [c[0] for c in calls] == ["get", "put", "put", "post"] and puts["N1"]["isActive"] is True
          and puts["N2"]["additionalEmailIds"] == ["a@clinic.com", "b@clinic.com"] and puts["N2"]["isActive"] is True
          and "N3" not in puts)
    calls.clear()
    calendars.set_booking_alerts("bk100001", "CAL-1", [])
    puts = {c[1].rsplit("/", 1)[1]: c[2] for c in calls if c[0] == "put"}
    check("no extra emails: the team member's stays on, the extra emails' is switched off",
          puts["N1"]["isActive"] is True and puts["N2"]["isActive"] is False)
    codes["put"] = 403
    try:
        calendars.set_booking_alerts("bk100001", "CAL-1", ["a@clinic.com"])
        ok = False
    except RuntimeError as ex:
        ok = "403" in str(ex)
    check("GHL refuses: an error with its reason", ok)
    codes["put"], existing[:] = 200, []
    calls.clear()
    existing[:] = [{"_id": "N9", "receiverType": "emails", "channel": "email", "notificationType": "booked",
                    "isActive": True, "additionalEmailIds": ["x@y.com"], "deleted": True}]
    calendars.set_booking_alerts("bk100001", "CAL-1", ["a@clinic.com"])
    check("a deleted one doesn't count: made again", [c[0] for c in calls] == ["get", "post"]
          and len([x for x in calls[1][2] if x["receiverType"] == "emails"]) == 2)
finally:
    requests.get, requests.post, requests.put = real
    calendars._token = real_token
    existing[:] = []

applied = []
calendars.set_booking_alerts = lambda cid, cal, emails, patient=None: applied.append((cal, emails))


def alerts():
    return json.loads(st().get("CFG_GHL_BOOKING_ALERTS") or "{}")


print("--- Create new calendar in GHL: its booking alert")
path = base + "/forms/new"
ed = a.get(path).get_data(as_text=True)
nc = re.search(r'<details class="newcal"[^>]*>(.*?)</details>', ed, re.S).group(1)
check("the panel: 'Also send booking alerts to' (optional emails)", 'name="new_cal_alerts"' in nc
      and "Booking alerts go to the team member" in nc)
made.clear()
r = save(path, action="new_calendar", new_cal_name="Hygiene", new_cal_user="U-2", title="X",
         new_cal_alerts="front@clinic.com; dr@clinic.com")
check("made, with its alert: the team member and the extra emails; the emails kept for the Booking alerts card",
      made == [("Hygiene", "U-2")] and applied == [("CAL-NEW", ["front@clinic.com", "dr@clinic.com"])]
      and alerts() == {"CAL-NEW": ["front@clinic.com", "dr@clinic.com"]})
applied.clear()
made.clear()
r = save(path, action="new_calendar", new_cal_name="Hygiene 2", new_cal_user="U-2", title="X", new_cal_alerts="nope")
check("refused before anything is made: an email that isn't one", not made and not applied
      and "nope" in r.get_data(as_text=True) and '<details class="newcal" open>' in r.get_data(as_text=True))


def failing(cid, cal, emails, patient=None):
    raise RuntimeError("HTTP 403: no access")


calendars.set_booking_alerts = failing
made.clear()
r = save(path, action="new_calendar", new_cal_name="Hygiene 3", new_cal_user="U-2", title="X")
h = r.get_data(as_text=True).replace("&#34;", '"')
check("GHL refuses the alert: the calendar is still made, and the page says the alert wasn't set",
      made == [("Hygiene 3", "U-2")] and 'Calendar "Hygiene 3" made in GHL' in h and "booking alert" in h
      and "HTTP 403" in h)
calendars.set_booking_alerts = lambda cid, cal, emails, patient=None: applied.append((cal, emails))

print("--- the Booking alerts card")
pg = a.get(base).get_data(as_text=True)
card = pg[pg.index('id="alerts"'):] if 'id="alerts"' in pg else ""
card = card[:card.index("</section>")] if "</section>" in card else card
fp = a.get(base + "/forms/emergency").get_data(as_text=True)   # (Dec 17) each form's page has its calendars' emails
check("(Dec 17) on the form's page: each calendar it books into, its team member, and the emails",
      "Booking emails" in fp and "Emergencies" in fp and 'name="fcc_CAL-EM"' in fp and "team member" in fp
      and 'name="alerts_CAL-EM"' not in card and "set on each form" in card)
ca = login("admin@clinic.com")
check("not for a clinic account", 'id="alerts"' not in ca.get(base).get_data(as_text=True))
SAVE = "/dashboard/ghl_only/bk100001/booking/alerts"
check("no Save button of its own (Dec 7: the page's one Save, at the end, saves it with everything else)",
      all('type="button"' in b for b in re.findall(r"<button[^>]*>", card))
      and pg.rfind(">Save</button>") > pg.find('id="alerts"'))
applied.clear()
r = a.post(SAVE, data=dict(BASE_FORM, csrf=csrf_of(a.get(base)), **{"alerts_CAL-EM": "Front@Clinic.com\nb@clinic.com"}))
check("saved: set on GHL, kept, back on the card", r.status_code == 302 and r.headers["Location"].endswith("#alerts")
      and applied == [("CAL-EM", ["front@clinic.com", "b@clinic.com"])]
      and alerts().get("CAL-EM") == ["front@clinic.com", "b@clinic.com"])
pg = a.get(base + "/forms/emergency").get_data(as_text=True)
check("(Dec 17) the form's page shows them (one per box; the calendar's, until the form has its own)", re.findall(
    r'name="fcc_CAL-EM"[^>]*value="([^"]*)"', pg) == ["front@clinic.com", "b@clinic.com"])
applied.clear()
before = alerts()
r = a.post(SAVE, data=dict(BASE_FORM, csrf=csrf_of(a.get(base)), **{"alerts_CAL-EM": "front@clinic, x"}))
check("a wrong email: refused on the page, nothing set", r.status_code == 200 and not applied and alerts() == before
      and "front@clinic" in r.get_data(as_text=True))
calendars.set_booking_alerts = failing
r = a.post(SAVE, data=dict(BASE_FORM, csrf=csrf_of(a.get(base)), **{"alerts_CAL-EM": "z@clinic.com"}))
check("GHL refuses: the calendar named with GHL's reason", r.status_code == 200
      and "Emergencies" in r.get_data(as_text=True) and "HTTP 403" in r.get_data(as_text=True))
r = ca.post(SAVE, data=dict(csrf=csrf_of(ca.get(base)), **{"alerts_CAL-EM": "z@clinic.com"}))
check("a clinic account can't save them (403)", r.status_code == 403)

if failed:
    print(f"{failed} failed")
    sys.exit(1)
print("\nALL PART 21 TESTS PASSED")

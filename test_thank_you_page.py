"""(Dec 10) A thank-you page for each booking form: a field on the form's editor; after booking, the confirmation
says "You'll be redirected in 5 seconds" with a countdown, then the patient goes to that page. No network.

    python test_thank_you_page.py
"""
import datetime
import json
import os
import re
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from flask import Flask  # noqa: E402

import config  # noqa: E402
import scheduler  # noqa: E402
from dashboard import booking_forms as bf  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


print("--- the form's editor saves it (booking-only clinic: GHL calendars)")
CAT = [{"id": "emergency", "name": "Dental Emergency", "minutes": 60, "icon": "alert"}]
CALS = {"CAL-1": {"name": "Emergencies", "user": "U1"}}


def cal_form(**extra):
    f = {"title": "Emergencies", "type_emergency": "1", "svc_cal_emergency": "CAL-1", "hours_mode": "clinic"}
    f.update(extra)
    return bf.parse(f, CAT, CALS, None, set())


rec, _, err = cal_form(thank_you_url="  https://www.trio.ca/thank-you  ")
check("a thank-you page is saved with the form (spaces trimmed)", not err and rec.get("thank_you_url") == "https://www.trio.ca/thank-you")
rec, _, err = cal_form()
check("left empty: no thank-you page (patients stay on the confirmation)", not err and rec.get("thank_you_url") == "")
for bad in ("javascript:alert(1)", "www.trio.ca/thanks", "ftp://trio.ca/x", "https://", "https://trio .ca/x",
            "https://" + "a" * 500 + ".ca"):
    rec, _, err = cal_form(thank_you_url=bad)
    check(f"refused, with a plain reason: {bad[:30]}", rec is None and err and "thank-you page" in err.lower())
rec, _, err = cal_form(thank_you_url="http://trio.ca/thanks")
check("an http:// page is accepted too (some clinic sites)", not err and rec["thank_you_url"] == "http://trio.ca/thanks")

print("--- the same on an Open Dental / Oryx clinic's form (chairs)")
OCAT = [{"id": "np", "name": "New Patient Exam", "minutes": 60, "icon": "user-plus", "op": 3}]
form = {"title": "New patients", "type_np": "1", "hours_mode": "clinic", "thank_you_url": "https://welland.ca/thanks"}
rec, _, err = bf.parse(form, OCAT, {}, None, set(), mode="chairs", bookable=["3"])
check("saved with a chairs form", not err and rec.get("thank_you_url") == "https://welland.ca/thanks")
form["thank_you_url"] = "javascript:void(0)"
rec, _, err = bf.parse(form, OCAT, {}, None, set(), mode="chairs", bookable=["3"])
check("... and refused when it isn't a web address", rec is None and "thank-you page" in (err or "").lower())

print("--- the editor page")
tpl = open(os.path.join(HERE, "dashboard", "templates", "booking_form.html"), encoding="utf-8").read()
check("the form's editor has a Thank-you page field", 'name="thank_you_url"' in tpl and "Thank-you page" in tpl)
field = tpl.split('name="thank_you_url"')[1][:400]
check("... a web-address box, optional, shown with what's saved",
      'type="url"' in tpl.split('name="thank_you_url"')[0][-200:] + field and "thank_you_url" in field
      and "required" not in field.split(">")[0])
check("... with a plain explanation of the 5 seconds", "5 seconds" in tpl.split("Thank-you page")[1][:600])

print("--- the booking form gets it")
os.chdir(tempfile.mkdtemp())
config.PMS = "ghl_only"
config.SCHEDULER_TYPES = CAT
config.SCHEDULER_COLORS = {"main": "#1f3a68"}
config.SCHEDULER_THANK_YOU_URL = "https://clinic-wide.ca/thanks"
config.SCHEDULER_FORMS = [
    {"id": "em", "name": "Em", "title": "Em", "types": ["emergency"], "thank_you_url": "https://trio.ca/em-thanks",
     "calendar": {"ghl_calendar_id": "CAL-1", "name": "E", "ghl_user_id": "U1"}, "hours": None},
    {"id": "plain", "name": "Plain", "title": "Plain", "types": ["emergency"],
     "calendar": {"ghl_calendar_id": "CAL-1", "name": "E", "ghl_user_id": "U1"}, "hours": None}]
config.CALENDAR_MAP = [{"op": "*", "name": "E", "ghl_calendar_id": "CAL-1", "ghl_user_id": "U1"}]
app = Flask(__name__)
scheduler.init(app, lambda k, v: None)
c = app.test_client()
j = c.get("/scheduler/config?form=em").get_json() or {}
check("config: the form's own thank-you page", j.get("thank_you_url") == "https://trio.ca/em-thanks")
j = c.get("/scheduler/config?form=plain").get_json() or {}
check("config: a form without one -> the clinic's (as before)", j.get("thank_you_url") == "https://clinic-wide.ca/thanks")
config.SCHEDULER_FORMS[0]["thank_you_url"] = "javascript:alert(1)"
j = c.get("/scheduler/config?form=em").get_json() or {}
check("config: never anything but a web address, even if one got saved", j.get("thank_you_url") in ("", "https://clinic-wide.ca/thanks"))

print("--- the confirmation (scheduler_widget.js)")
w = open(os.path.join(HERE, "scheduler_widget.js"), encoding="utf-8").read()
check("'You'll be redirected in N seconds', counting down from 5",
      "REDIRECT_SECONDS = 5" in w and "redirected in" in w and 'class="rdl"' in w)
check("only when every appointment was booked (red ones stay on screen to read)", "all && S.redirect" in w or "S.redirect && all" in w)
check("only a web address is followed", re.search(r"/\^https\?:\\/\\//i\.test\(", w) is not None)
check("no 'Go now' link: just the countdown (Fadi, Dec 10)", "Go now" not in w and "Tap the link" not in w and "stuck" not in w)
check("the whole page goes there, also from inside an iframe (falls back to the frame)", "window.top.location" in w)
check("the old silent 9-second jump is gone", "9000" not in w)

# A real browser, when there is one here: book, see the countdown, land on the thank-you page
try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None
got = {}
if sync_playwright:
    t = datetime.date.today()
    av = {"version": 1, "days": {(t + datetime.timedelta(days=d)).isoformat(): ["09:30", "10:00"] for d in range(1, 9)}}
    cfg = {"clinic": {"name": "Trio Dentistry"}, "title": "Emergency", "colors": {"main": "#1f3a68"},
           "types": [{"id": "e", "name": "Dental Emergency", "minutes": 60, "icon": "tooth"}],
           "thank_you_url": "http://t.test/thanks"}
    page = ("<html><head><meta charset='utf-8'></head><body style='margin:0'><div id='od-scheduler' data-standalone></div>"
            "<script src='http://t.test/scheduler/widget.js'></script></body></html>")
    with sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:
            print("(no browser here, the browser check is skipped: " + str(e).splitlines()[0][:100] + ")")
            b = None
        if b:
            pg = b.new_page(viewport={"width": 1000, "height": 900})
            pg.route("http://t.test/", lambda r: r.fulfill(body=page, content_type="text/html"))
            pg.route("http://t.test/thanks", lambda r: r.fulfill(body="<h1>Thanks page</h1>", content_type="text/html"))
            pg.route("http://t.test/scheduler/widget.js", lambda r: r.fulfill(body=w, content_type="application/javascript"))
            pg.route("http://t.test/scheduler/config*", lambda r: r.fulfill(body=json.dumps(cfg), content_type="application/json"))
            pg.route("http://t.test/scheduler/availability*", lambda r: r.fulfill(body=json.dumps(av), content_type="application/json"))
            pg.route("http://t.test/scheduler/version*", lambda r: r.fulfill(body='{"version": 1}', content_type="application/json"))
            pg.route("http://t.test/scheduler/book_many", lambda r: r.fulfill(body=json.dumps({"appointments": [
                {"ok": True, "name": "Ann Lee", "type": "Dental Emergency", "when": "Fri, Dec 11 at 9:30 AM"}]}),
                content_type="application/json"))
            pg.goto("http://t.test/")
            pg.wait_for_timeout(600)
            sh = "(document.querySelector('#od-scheduler').shadowRoot || document.querySelector('#od-scheduler'))"
            # through the form, as a patient: a time, the details, Reserve
            pg.locator(".tm").first.click()
            pg.locator("[data-act=next0]").click()
            pg.fill("#first_name", "Ann"); pg.fill("#last_name", "Lee"); pg.fill("#birth_date", "1990-01-01")
            pg.fill("#phone", "14165550123"); pg.fill("#email", "ann@example.com")
            pg.locator("input[name=gender][value=Female]").check()
            pg.locator(".seg label").first.click()   # (Dec 11) "Are you an existing patient?": Yes
            pg.locator("button[type=submit].btn").click()
            pg.locator("[data-act=book]").click()
            pg.wait_for_timeout(400)
            got["first"] = pg.evaluate(f"{sh}.textContent")
            pg.wait_for_timeout(2000)
            got["later"] = pg.evaluate(f"(e => e && e.textContent)({sh}.querySelector('.rdl'))")
            pg.wait_for_timeout(3600)
            got["url"] = pg.url
            b.close()
if got:
    if True:
        check("browser: 'You're booked!' with 'You'll be redirected in 5 seconds'",
              "You're booked!" in got["first"] and "redirected in 5 seconds" in got["first"])
        check("browser: the number counts down (2 seconds later: 3)", (got.get("later") or "").strip() == "3")
        check("browser: then the patient is on the thank-you page", got.get("url") == "http://t.test/thanks")
elif not sync_playwright:
    print("(Playwright isn't installed here: the browser check is skipped)")

print("\nall passed" if not failed else f"\n{failed} FAILED")
sys.exit(1 if failed else 0)

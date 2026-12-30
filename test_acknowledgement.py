"""(Dec 30, Fadi) Aroma's booking form, New Patient Exam and Cleaning only: a step of its own between "Patient info" and
"Review" shows the clinic's text and a box to tick; Continue only works once it's ticked. The clinic sees it in the contact's
note. Every other service and every other clinic is as before.

    python test_acknowledgement.py
"""
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from flask import Flask  # noqa: E402
import config  # noqa: E402
import ghl_auth  # noqa: E402
import scheduler  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


CAT = [{"id": "np-adult", "name": "New Patient Exam and Cleaning (Adult)", "minutes": 60, "icon": "tooth", "op": 3},
       {"id": "np-child", "name": "New  patient exam and cleaning (Child)", "minutes": 60, "icon": "tooth", "op": 3},
       {"id": "np-exam", "name": "New Patient Exam Only", "minutes": 60, "icon": "tooth", "op": 3},
       {"id": "cleaning", "name": "Routine Cleaning", "minutes": 60, "icon": "tooth", "op": 3},
       {"id": "emergency", "name": "Emergency Exam", "minutes": 60, "icon": "alert", "op": 2}]
WANT = {"text": "We will do our best to include your cleaning in this visit, but the type of cleaning depends on your exam. If you need more "
                "treatment or there isn't enough time, it may be scheduled for a separate visit.",
        "check": "I understand that a same-day cleaning is not guaranteed.", "types": ["np-adult", "np-child"]}
TICK = WANT["check"]

print("--- the server")
config.SCHEDULER_TYPES = CAT
config.CALENDAR_MAP = [{"op": 3, "ghl_calendar_id": "C3"}, {"op": 2, "ghl_calendar_id": "C2"}]
config.SCHEDULER_FORMS = [{"id": "main", "name": "Form 1", "title": "", "types": "*", "ops": []},
                          {"id": "em", "name": "Em", "title": "Em", "types": ["emergency"], "ops": []}]
app = Flask("t"); app.register_blueprint(scheduler.bp); c = app.test_client()
who = ["aroma"]
ghl_auth.clinic = lambda: who[0]
check("Aroma: the clinic's exact words, for New Patient Exam and Cleaning only (adult and child)", c.get("/scheduler/config").get_json().get("ack") == WANT)
check("a form of Aroma without that service: nothing to confirm", c.get("/scheduler/config?form=em").get_json().get("ack") is None)
for other in ("welland", "mississauga", "od813875", ""):
    who[0] = other
    check(f"{other or 'no clinic'}: as before", c.get("/scheduler/config").get_json().get("ack") is None)
with app.test_request_context():
    scheduler._use_form(None)
    check("...nothing in its notes either", scheduler._ack_line(CAT[0], {"ack": True}) == "")
    who[0] = "aroma"
    check("the clinic's note: ticked", scheduler._ack_line(CAT[0], {"ack": True}) == f'\nConfirmed on the form: "{TICK}"')
    check("...a form page opened before it was added: says it wasn't shown",
          scheduler._ack_line(CAT[0], {}) == f'\nNOT confirmed on the form (the page was opened before this was added): "{TICK}"')
    check("...another service: nothing", scheduler._ack_line(CAT[2], {"ack": True}) == "" == scheduler._ack_line(CAT[4], {}))
src = open(os.path.join(HERE, "scheduler.py"), encoding="utf-8").read()
check("both booking paths write it into the note", src.count('+ f.get("ack_line", "")') == 2 and src.count('f["ack_line"] = _ack_line(t, ') == 2)

print("--- in a browser")
try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None
t = datetime.date.today()
AV = {"version": 1, "days": {(t + datetime.timedelta(days=d)).isoformat(): ["09:30", "10:00", "11:00"] for d in range(1, 9)}}
CFG = {"clinic": {"name": "Aroma Dental"}, "colors": {"main": "#7a4b3a"}, "ack": dict(WANT, text=WANT["text"] + "\n\n<b>x</b>"),
       "types": [{"id": x["id"], "name": x["name"], "minutes": 60, "icon": x["icon"]} for x in CAT]}
PAGE = "<html><body style='margin:0'><div id='od-scheduler' data-standalone></div><script src='http://t.test/scheduler/widget.js'></script></body></html>"
w = open(os.path.join(HERE, "scheduler_widget.js"), encoding="utf-8").read()
SHOT = os.environ.get("ACK_SHOTS")


def details(pg, first, last="Lee"):
    pg.locator("label.n").click()
    for k, v in (("first_name", first), ("last_name", last), ("birth_date", "1990-01-01"), ("phone", "14165550123"), ("email", "a@b.com")):
        pg.fill(f"[name={k}]", v)
    pg.locator("input[name=gender][value=Female]").check()
    pg.locator("form[data-form] button[type=submit]").click()


def pick(pg, service, n=0):
    pg.locator(f"[data-type={service}]").click()
    pg.locator("[data-time]").nth(n).click()
    pg.locator("[data-act=next0]").click()


names = lambda pg: [x.strip() for x in pg.locator(".st").all_inner_texts()]
if sync_playwright:
    with sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:
            b = None
            print("(no browser here, skipped: " + str(e).splitlines()[0][:100] + ")")
        for size in ((1000, 900), (375, 740), (320, 640)) if b else ():
            print(f"    {size[0]} px wide")
            pg = b.new_page(viewport={"width": size[0], "height": size[1]})
            sent, errs = [], []
            pg.on("pageerror", lambda e: errs.append(str(e)))
            pg.route("http://t.test/", lambda r: r.fulfill(body=PAGE, content_type="text/html"))
            pg.route("**/scheduler/widget.js*", lambda r: r.fulfill(body=w, content_type="application/javascript"))
            pg.route("**/scheduler/config*", lambda r: r.fulfill(json=CFG))
            pg.route("**/scheduler/availability*", lambda r: r.fulfill(json=AV))
            pg.route("**/scheduler/version*", lambda r: r.fulfill(json={"v": 1}))

            def many(r):
                body = json.loads(r.request.post_data); sent.append(body)
                r.fulfill(json={"ok": True, "appointments": [{"ok": True, "name": a["first_name"], "type": "x", "when": "Monday at 9:30 AM"} for a in body["appointments"]]})
            pg.route("**/scheduler/book_many", many)
            pg.goto("http://t.test/")
            pick(pg, "np-adult")
            check("the steps say so once the service is picked", names(pg) == ["Appointment", "Patient info", "Acknowledgement", "Review"])
            details(pg, "Ann")
            box, go = pg.locator("input[name=ack]"), pg.locator("[data-act=nextack]")
            check("after the patient info: the text (its paragraphs, never as code) and the box, not the review",
                  pg.locator(".ackt p").all_inner_texts() == WANT["text"].split("\n\n") + ["<b>x</b>"] and TICK in pg.locator(".ackc").inner_text()
                  and pg.locator("[data-act=book]").count() == 0 and pg.locator(".st.on").inner_text().strip() == "Acknowledgement")
            check("Continue doesn't work before it's ticked", go.is_disabled() and not box.is_checked())
            fits = pg.evaluate("() => { const r = document.querySelector('#od-scheduler').shadowRoot || document; const s=[...r.querySelectorAll('.st')].map(e => e.getBoundingClientRect()); return document.documentElement.scrollWidth <= innerWidth && s.every((a, i) => !i || a.left >= s[i-1].right - 1) }")
            check("nothing sticks out", fits)
            check("every step's name fits in its own place, also the long word", pg.evaluate("() => { const r = document.querySelector('#od-scheduler').shadowRoot || document; return [...r.querySelectorAll('.st')].every(e => e.scrollWidth <= e.clientWidth) }"))
            gap = pg.evaluate("() => { const r = document.querySelector('#od-scheduler').shadowRoot || document; const t = [...r.querySelectorAll('.st')].map(e => { const g = document.createRange(); g.selectNodeContents(e.lastChild); return g.getBoundingClientRect() }); return Math.min(...t.slice(1).map((x, i) => x.left - t[i].right)) }")
            check("... and the names don't touch each other", gap >= 5)
            if SHOT:
                pg.screenshot(path=f"{SHOT}/ack-{size[0]}-open.png", full_page=True)
            pg.locator(".ackc").click()
            check("a click anywhere on its line ticks it: Continue works", box.is_checked() and go.is_enabled())
            if SHOT:
                pg.screenshot(path=f"{SHOT}/ack-{size[0]}-ticked.png", full_page=True)
            pg.locator(".ackc").click()
            check("unticked again: Continue stops working", go.is_disabled())
            box.focus(); pg.keyboard.press("Space")
            check("with the keyboard too", box.is_checked() and go.is_enabled())
            pg.locator("[data-act=backack]").click()
            check("Previous: back to the patient info, filled in", pg.input_value("[name=first_name]") == "Ann")
            pg.locator("form[data-form] button[type=submit]").click()
            check("...and it's still ticked", box.is_checked())
            go.click()
            check("then the review", pg.locator("[data-act=book]").count() == 1 and pg.locator(".st.on").inner_text().strip() == "Review")
            for x in ("back2", "backack", "back1", "chg"):
                pg.locator(f"[data-act={x}]").click()
            pick(pg, "np-child", 0); pg.locator("form[data-form] button[type=submit]").click()
            check("the service changed afterwards: asked again", not box.is_checked() and go.is_disabled())
            pg.locator(".ackc").click(); go.click()
            pg.locator("[data-act=back2]").click()
            check("Previous on the review: back to the box", box.count() == 1 and box.is_checked())
            go.click()
            pg.locator("[data-act=addp]").click(); pick(pg, "emergency", 1)
            check("another patient, another service: the three steps as before", names(pg) == ["Appointment", "Patient info", "Review"])
            details(pg, "Bob")
            check("...straight to the review", pg.locator("[data-act=book]").count() == 1)
            pg.locator("[data-act=addp]").click(); pick(pg, "np-adult", 2); details(pg, "Cid")
            check("a third one with it: asked again, not ticked for them", box.count() == 1 and not box.is_checked() and go.is_disabled())
            pg.locator(".ackc").click(); go.click()
            pg.locator("[data-act=book]").click(); pg.wait_for_selector(".okb")
            check("sent with each patient's booking", [a.get("ack") for a in sent[0]["appointments"]] == [True, None, True])
            check("no error on the page", not errs)
            pg.close()
        if b:
            pg = b.new_page()
            pg.route("http://t.test/", lambda r: r.fulfill(body=PAGE, content_type="text/html"))
            pg.route("**/scheduler/widget.js*", lambda r: r.fulfill(body=w, content_type="application/javascript"))
            pg.route("**/scheduler/config*", lambda r: r.fulfill(json=dict(CFG, ack=None)))
            pg.route("**/scheduler/availability*", lambda r: r.fulfill(json=AV))
            pg.goto("http://t.test/"); pick(pg, "np-adult"); details(pg, "Ann")
            check("a form without it: as before", names(pg) == ["Appointment", "Patient info", "Review"] and pg.locator("[data-act=book]").count() == 1)
            b.close()

print("\n" + ("ALL PASSED" if not failed else f"{failed} FAILED"))
sys.exit(1 if failed else 0)

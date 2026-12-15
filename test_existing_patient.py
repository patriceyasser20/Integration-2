"""(Dec 11, Patrice) "Are you an existing patient?" on every clinic's booking form: Yes / No, I'm new, a two-option
switch whose highlight slides to the answer (no motion for people who ask for less). Required in the form; the
answer goes with the booking and into the note the clinic sees on the contact ("Existing patient: Yes" / "No, a new
patient"). The server takes a booking without it (a form opened before this change), it just isn't in the note.

    python test_existing_patient.py
"""
import datetime
import json
import re
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


w = open(os.path.join(HERE, "scheduler_widget.js"), encoding="utf-8").read()
print("--- the form (static)")
check("a radio group 'existing' (yes / no) on the details step", 'name="existing" value="\' + v' in w
      and 'opt("yes", "y", "Yes")' in w and 'opt("no", "n", "No, I&#39;m new")' in w and "Are you an existing patient?" in w)
check("kept per patient (a second patient starts without an answer)", w.count('existing: ""') >= 2)
check("required in the form", "Please tell us whether you're an existing patient." in w)
check("no motion for a visitor who asks for less", "prefers-reduced-motion" in w and ".seg label,.seg .ck{transition:none}" in w)
check("(Dec 15) Yes and No, I'm new are two separate buttons (no sliding highlight, no dividing line)",
      ".seg{display:grid;grid-template-columns:1fr 1fr;gap:12px" in w and ".seg .thumb" not in w and "seg::before" not in w)

print("--- the server")
import scheduler  # noqa: E402
BASE = {"first_name": "Ann", "last_name": "Lee", "email": "ann@example.com", "phone": "+14165550123",
        "gender": "female", "birth_date": "1990-01-01"}
f, err = scheduler._validate(dict(BASE, existing="yes"))
check("yes: an existing patient", not err and f["existing"] == "yes")
f, err = scheduler._validate(dict(BASE, existing="no"))
check("no: a new patient", not err and f["existing"] == "no")
f, err = scheduler._validate(dict(BASE))
check("not sent (a form opened before): still booked, no answer", not err and f["existing"] == "")
f, err = scheduler._validate(dict(BASE, existing="maybe"))
check("anything else: no answer", not err and f["existing"] == "")
check("the note's line", scheduler._existing_line("yes") == "\nExisting patient: Yes."
      and scheduler._existing_line("no") == "\nExisting patient: No, a new patient."
      and scheduler._existing_line("") == "")
src = open(os.path.join(HERE, "scheduler.py"), encoding="utf-8").read()
check("both booking paths (one patient, several) add it to the clinic's note",
      src.count("note += _existing_line(f[\"existing\"])") == 2)

print("--- in a browser")
try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None
t = datetime.date.today()
AV = {"version": 1, "days": {(t + datetime.timedelta(days=d)).isoformat(): ["09:30", "10:00"] for d in range(1, 9)}}
CFG = {"clinic": {"name": "Trio"}, "title": "Emergency", "colors": {"main": "#1f3a68"},
       "types": [{"id": "e", "name": "Dental Emergency", "minutes": 60, "icon": "tooth"}]}
PAGE = ("<html><body><div id='od-scheduler' data-standalone></div>"
        "<script src='http://t.test/scheduler/widget.js'></script></body></html>")
if sync_playwright:
    with sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:
            b = None
            print("(no browser here, skipped: " + str(e).splitlines()[0][:100] + ")")
        if b:
            pg = b.new_page()
            sent = []
            pg.route("http://t.test/", lambda r: r.fulfill(body=PAGE, content_type="text/html"))
            pg.route("http://t.test/scheduler/widget.js", lambda r: r.fulfill(body=w, content_type="application/javascript"))
            pg.route("http://t.test/scheduler/config*", lambda r: r.fulfill(body=json.dumps(CFG), content_type="application/json"))
            pg.route("http://t.test/scheduler/availability*", lambda r: r.fulfill(body=json.dumps(AV), content_type="application/json"))
            pg.route("http://t.test/scheduler/version*", lambda r: r.fulfill(body='{"version": 1}', content_type="application/json"))

            def book(r):
                sent.append(json.loads(r.request.post_data))
                r.fulfill(body=json.dumps({"appointments": [{"ok": True, "name": "Ann Lee", "type": "Dental Emergency",
                                                             "when": "x"}]}), content_type="application/json")
            pg.route("http://t.test/scheduler/book_many", book)
            pg.goto("http://t.test/")
            pg.wait_for_timeout(600)
            pg.locator(".tm").first.click()
            pg.locator("[data-act=next0]").click()
            pg.fill("#first_name", "Ann"); pg.fill("#last_name", "Lee"); pg.fill("#birth_date", "1990-01-01")
            pg.fill("#phone", "14165550123"); pg.fill("#email", "ann@example.com")
            pg.locator("input[name=gender][value=Female]").check()
            pg.locator("button[type=submit].btn").click()
            pg.wait_for_timeout(200)
            check("Continue without an answer: asked for it", "existing patient" in pg.locator(".err").inner_text())
            pg.screenshot(path="/tmp/existing_none.png", clip=pg.locator(".seg").bounding_box())
            pg.locator(".seg label").nth(1).click()
            pg.wait_for_timeout(600)
            seg = pg.locator(".seg")
            filled = pg.evaluate("() => { const r = document.querySelector('#od-scheduler').shadowRoot || document;"
                                 " return [...r.querySelectorAll('.seg label')].map(l => getComputedStyle(l).backgroundColor); }")
            check("answered: the message asking for it goes away", pg.locator(".err").count() == 0)
            check("'No, I'm new' picked: that button fills with the form's colour", "on-no" in seg.get_attribute("class")
                  and filled[1] == "rgb(31, 58, 104)" and filled[0] == "rgb(255, 255, 255)")
            pg.screenshot(path="/tmp/existing_no.png", full_page=True)
            pg.locator(".seg label").nth(0).click()
            pg.wait_for_timeout(600)
            check("then 'Yes': Yes is the picked one", "on-yes" in seg.get_attribute("class"))
            pg.screenshot(path="/tmp/existing_yes.png", full_page=True)
            pg.locator("button[type=submit].btn").click()
            pg.wait_for_timeout(300)
            pg.locator("[data-act=book]").click()
            pg.wait_for_timeout(600)
            check("the answer goes with the booking", sent and sent[0]["appointments"][0].get("existing") == "yes")
            b.close()
else:
    print("(Playwright isn't installed here: skipped)")

print("\nall passed" if not failed else f"\n{failed} FAILED")
sys.exit(1 if failed else 0)

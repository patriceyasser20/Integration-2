"""Booking form updates (Dec 15, Patrice):  python test_form_logo_errors.py
1. The logo a little smaller (104px, was 120px) and its size set by the clinic (Setup > Clinic details, 64-140px;
   80% of it on a phone).
2. A field typed wrong or left empty: the message shows under THAT field, the field is marked, and the form scrolls
   to it and puts the cursor there. The message goes once the visitor changes that field.
3. "Are you an existing patient?": Yes and No, I'm new are two separate buttons with space between them."""
import datetime
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


w = open(os.path.join(HERE, "scheduler_widget.js"), encoding="utf-8").read()
print("--- the logo (static)")
check("the circle's size comes from --lg, and the space above the name follows it",
      ".logo{margin-top:24px;width:var(--lg);height:var(--lg);" in w and ".head{text-align:center;padding:calc(var(--lg) + 34px) 28px 16px;" in w)
check("on a phone: 80% of it", ".logo{width:calc(var(--lg) * .8);height:calc(var(--lg) * .8);margin-top:20px}" in w
      and ".head{padding:calc(var(--lg) * .8 + 30px) 16px 14px}" in w)
check("default 104px (a little smaller than 120); the clinic's own size between 64 and 140",
      "var LOGO_DEFAULT = 104, LOGO_MIN = 64, LOGO_MAX = 140;" in w and "function logoSize(cl)" in w)
print("--- Yes / No, I'm new (static)")
check("two separate buttons: a gap, no sliding highlight, no dividing line",
      ".seg{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-top:6px}" in w and ".seg .thumb" not in w
      and "seg::before" not in w and 'class="thumb"' not in w)

print("--- in a browser")
try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None
t = datetime.date.today()
AV = {"version": 1, "days": {(t + datetime.timedelta(days=d)).isoformat(): ["09:30", "10:00"] for d in range(1, 9)}}
PAGE = ("<html><head><meta charset='utf-8'></head><body style='margin:0'><div style='height:900px'>the clinic's page</div>"
        "<div id='od-scheduler'></div><script src='http://t.test/scheduler/widget.js'></script>"
        "<div style='height:1200px'></div></body></html>")
SH = "(document.querySelector('#od-scheduler').shadowRoot || document)"


def cfg(**clinic):
    return {"clinic": dict({"name": "Trio"}, **clinic), "title": "Emergency", "colors": {"main": "#1f3a68"},
            "types": [{"id": "e", "name": "Dental Emergency", "minutes": 60, "icon": "tooth"}]}


def open_form(b, c, width=1100):
    pg = b.new_page(viewport={"width": width, "height": 640})
    pg.route("http://t.test/", lambda r: r.fulfill(body=PAGE, content_type="text/html"))
    pg.route("http://t.test/scheduler/widget.js", lambda r: r.fulfill(body=w, content_type="application/javascript"))
    pg.route("http://t.test/scheduler/config*", lambda r: r.fulfill(body=json.dumps(c), content_type="application/json"))
    pg.route("http://t.test/scheduler/availability*", lambda r: r.fulfill(body=json.dumps(AV), content_type="application/json"))
    pg.route("http://t.test/scheduler/version*", lambda r: r.fulfill(body='{"version": 1}', content_type="application/json"))
    pg.goto("http://t.test/")
    pg.wait_for_timeout(600)
    return pg


def logo_w(pg):
    return pg.evaluate(f"() => {SH}.querySelector('.logo').getBoundingClientRect().width")


def details(pg, **skip):
    pg.locator(".tm").first.click()
    pg.locator("[data-act=next0]").click()
    pg.wait_for_timeout(300)
    vals = {"#first_name": "Ann", "#last_name": "Lee", "#birth_date": "1990-01-01", "#phone": "14165550123",
            "#email": "ann@example.com"}
    for sel, v in vals.items():
        if sel.strip("#") not in skip:
            pg.fill(sel, skip.get("bad_" + sel.strip("#"), v))
    if "gender" not in skip:
        pg.locator("input[name=gender][value=Female]").check()
    if "existing" not in skip:
        pg.locator(".seg label").nth(0).click()


def submit(pg):
    pg.locator("button[type=submit].btn").scroll_into_view_if_needed()
    pg.locator("button[type=submit].btn").click()
    pg.wait_for_timeout(900)   # the smooth scroll


def where(pg, sel):
    """[message under that field?, field marked?, in view?, focused?]"""
    return pg.evaluate("""(sel) => { const r = """ + SH + """, el = r.querySelector(sel), fld = el.closest('.fld');
        const b = el.getBoundingClientRect(), host = document.querySelector('#od-scheduler').getBoundingClientRect();
        const msg = fld.querySelector('.err');
        return [msg ? msg.textContent : '', fld.classList.contains('bad'), b.top >= 0 && b.bottom <= innerHeight,
                r.activeElement === el || (r.activeElement && fld.contains(r.activeElement))]; }""", sel)


if sync_playwright:
    with sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:
            b = None
            print("(no browser here, skipped: " + str(e).splitlines()[0][:100] + ")")
        if b:
            pg = open_form(b, cfg())
            check("no size set: the circle is 104px", abs(logo_w(pg) - 104) < 1)
            pg.close()
            pg = open_form(b, cfg(logo_size=88))
            check("the clinic's 88px: the circle is 88px", abs(logo_w(pg) - 88) < 1)
            name_top = pg.evaluate(f"() => {SH}.querySelector('.head h1, .head .fname').getBoundingClientRect().top")
            bottom = pg.evaluate(f"() => {SH}.querySelector('.logo').getBoundingClientRect().bottom")
            check("...and the name sits just under it (no overlap, no big gap)", 0 <= name_top - bottom <= 20)
            pg.close()
            pg = open_form(b, cfg(logo_size=500))
            check("a size out of range: kept within 140px", abs(logo_w(pg) - 140) < 1)
            pg.close()
            pg = open_form(b, cfg(logo_size=100), width=390)
            check("on a phone: 80% (80px)", abs(logo_w(pg) - 80) < 1)
            pg.close()

            print("--- a field to fix: the form goes to it")
            pg = open_form(b, cfg())
            details(pg, existing=1)
            submit(pg)
            r = where(pg, ".seg")
            check("existing patient not answered: the message is under the question, marked, scrolled to",
                  "existing patient" in r[0] and r[1] and r[2])
            check("...only one message on the page", pg.locator(".err").count() == 1)
            pg.screenshot(path="/tmp/err_existing.png")
            pg.locator(".seg label").nth(1).click()
            check("answered: the message goes", pg.locator(".err").count() == 0 and not where(pg, ".seg")[1])
            pg.close()

            pg = open_form(b, cfg())
            details(pg, birth_date=1)
            submit(pg)
            r = where(pg, "#birth_date")
            check("no birth date: under that field, marked, scrolled to, the cursor in it",
                  "birth date" in r[0] and r[1] and r[2] and r[3])
            check("the field says it's wrong (aria-invalid)", pg.evaluate(f"() => {SH}.querySelector('#birth_date').getAttribute('aria-invalid')") == "true")
            pg.screenshot(path="/tmp/err_birth.png")
            pg.fill("#birth_date", "1990-01-01")
            check("fixed: the message goes", pg.locator(".err").count() == 0 and not where(pg, "#birth_date")[1])
            pg.close()

            pg = open_form(b, cfg())
            details(pg, bad_email="ann@")
            submit(pg)
            r = where(pg, "#email")
            check("a wrong email: under the email field, scrolled to, the cursor in it", "email" in r[0] and r[1] and r[2] and r[3])
            pg.locator("#email").press_sequentially("x")
            check("typing in it: the message goes", pg.locator(".err").count() == 0 and not where(pg, "#email")[1])
            pg.close()

            pg = open_form(b, cfg())
            details(pg, last_name=1)
            submit(pg)
            r = where(pg, "#last_name")
            check("no last name: the last name field (not the first)", "name" in r[0] and r[1] and r[3]
                  and not where(pg, "#first_name")[1])
            pg.close()

            pg = open_form(b, cfg())
            details(pg, gender=1)
            submit(pg)
            r = where(pg, "input[name=gender]")
            check("no gender: under the gender question, scrolled to", "gender" in r[0] and r[1] and r[2])
            pg.close()

            pg = open_form(b, cfg())
            details(pg)
            submit(pg)
            check("everything right: on to the review, no message", pg.locator("[data-act=book]").count() == 1
                  and pg.locator(".err").count() == 0)
            pg.close()

            print("--- Yes / No, I'm new: two buttons")
            pg = open_form(b, cfg())
            details(pg, existing=1)
            box = pg.evaluate(f"""() => {{ const l = {SH}.querySelectorAll('.seg label'), a = l[0].getBoundingClientRect(),
                c = l[1].getBoundingClientRect(), s = getComputedStyle(l[0]);
                return [c.left - a.right, s.borderTopWidth, s.borderTopStyle]; }}""")
            check("a 12px gap between them, each with its own border", abs(box[0] - 12) < 1 and box[1] == "1px" and box[2] == "solid")
            pg.locator(".seg").scroll_into_view_if_needed()
            pg.screenshot(path="/tmp/split_none.png", clip=pg.locator(".seg").bounding_box())
            pg.locator(".seg label").nth(1).click()
            pg.wait_for_timeout(400)
            bg = pg.evaluate(f"() => [...{SH}.querySelectorAll('.seg label')].map(l => getComputedStyle(l).backgroundColor)")
            check("'No, I'm new' picked: it fills with the form's colour, Yes stays white",
                  bg[1] == "rgb(31, 58, 104)" and bg[0] == "rgb(255, 255, 255)")
            pg.screenshot(path="/tmp/split_no.png", clip=pg.locator(".seg").bounding_box())
            b.close()
else:
    print("(Playwright isn't installed here: skipped)")

print("\n" + ("all passed" if not failed else f"{failed} FAILED"))
sys.exit(1 if failed else 0)

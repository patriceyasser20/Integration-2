"""(Dec 10) One booking = one form submission in GHL (Sites > Forms > Submissions > External forms).
Fadi saw 2 submissions for one appointment: the details went to GHL's tracker when the patient pressed Continue,
so Previous then Continue again sent them twice. Now they go only when the patient presses Reserve appointment,
once per patient (the same details never twice).
No network: GHL's tracker is a stand-in that counts the forms it sees submitted.

    python test_ghl_one_submission.py
"""
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


w = open(os.path.join(HERE, "scheduler_widget.js"), encoding="utf-8").read()
try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

t = datetime.date.today()
AV = {"version": 1, "days": {(t + datetime.timedelta(days=d)).isoformat(): ["09:30", "10:00"] for d in range(1, 9)}}
CFG = {"clinic": {"name": "Trio", "tracking_id": "tk_abcdefgh12345"}, "title": "Emergency", "colors": {"main": "#1f3a68"},
       "types": [{"id": "e", "name": "Dental Emergency", "minutes": 60, "icon": "tooth"}]}
BOOKED = {"appointments": [{"ok": True, "name": "Ann Lee", "type": "Dental Emergency", "when": "Mon, Dec 14 at 9:30 AM"}]}
TRACKER = ("window._lcTracking={tracker:{}};window.SUBS=[];document.addEventListener('submit',function(e){"
           "var f=e.target;SUBS.push((f.querySelector('[name=first_name]')||{}).value+'|'+(f.querySelector('[name=email]')||{}).value)},true);")
PAGE = ("<html><body><script>" + TRACKER + "</script><div id='od-scheduler' data-standalone></div>"
        "<script src='http://t.test/scheduler/widget.js'></script></body></html>")


def run(b, steps, fail_first=False):
    pg = b.new_page()
    calls = []

    def book(r):   # fail_first: the booking service errors once, the patient presses Reserve again
        calls.append(1)
        if fail_first and len(calls) == 1:
            return r.fulfill(status=500, body='{"error": "Try again"}', content_type="application/json")
        r.fulfill(body=json.dumps(BOOKED), content_type="application/json")
    pg.route("http://t.test/", lambda r: r.fulfill(body=PAGE, content_type="text/html"))
    pg.route("http://t.test/scheduler/widget.js", lambda r: r.fulfill(body=w, content_type="application/javascript"))
    pg.route("http://t.test/scheduler/config*", lambda r: r.fulfill(body=json.dumps(CFG), content_type="application/json"))
    pg.route("http://t.test/scheduler/availability*", lambda r: r.fulfill(body=json.dumps(AV), content_type="application/json"))
    pg.route("http://t.test/scheduler/version*", lambda r: r.fulfill(body='{"version": 1}', content_type="application/json"))
    pg.route("http://t.test/scheduler/book_many", book)
    pg.route("https://link.msgsndr.com/**", lambda r: r.fulfill(body="", content_type="application/javascript"))
    pg.goto("http://t.test/")
    pg.wait_for_timeout(600)
    pg.locator(".tm").first.click()
    pg.locator("[data-act=next0]").click()
    pg.fill("#first_name", "Ann"); pg.fill("#last_name", "Lee"); pg.fill("#birth_date", "1990-01-01")
    pg.fill("#phone", "14165550123"); pg.fill("#email", "ann@example.com")
    pg.locator("input[name=gender][value=Female]").check()
    pg.locator(".seg label").first.click()   # (Dec 11) "Are you an existing patient?": Yes
    pg.locator("button[type=submit].btn").click()
    pg.wait_for_timeout(300)
    at_review = pg.evaluate("SUBS.slice()")
    steps(pg)
    pg.locator("[data-act=book]").click()
    pg.wait_for_timeout(400)
    if fail_first:
        pg.locator("[data-act=book]").click()
        pg.wait_for_timeout(400)
    subs = pg.evaluate("SUBS")
    pg.close()
    return at_review, subs


def back_continue(pg):   # Previous, then Continue with the same details
    pg.locator("[data-act=back2]").click(); pg.wait_for_timeout(200)
    pg.locator("button[type=submit].btn").click(); pg.wait_for_timeout(200)


def back_fix_email(pg):   # Previous, correct the email, Continue
    pg.locator("[data-act=back2]").click(); pg.wait_for_timeout(200)
    pg.fill("#email", "ann.lee@example.com")
    pg.locator("button[type=submit].btn").click(); pg.wait_for_timeout(200)


if sync_playwright:
    with sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:
            print("(no browser here, skipped: " + str(e).splitlines()[0][:100] + ")")
            b = None
        if b:
            before, s = run(b, lambda pg: None)
            check("Continue sends nothing to GHL (the patient may still leave)", before == [])
            check("Reserve appointment: 1 submission in GHL", s == ["Ann|ann@example.com"])
            before, s = run(b, back_continue)
            check("Previous, then Continue again, then Reserve: still 1 submission", before == [] and s == ["Ann|ann@example.com"])
            before, s = run(b, back_fix_email)
            check("Previous to correct the email, then Reserve: only the corrected details are sent",
                  s == ["Ann|ann.lee@example.com"])
            before, s = run(b, lambda pg: None, fail_first=True)
            check("Reserve pressed again after an error: still 1 submission", s == ["Ann|ann@example.com"])
            b.close()
else:
    print("(Playwright isn't installed here: skipped)")

print("\nall passed" if not failed else f"\n{failed} FAILED")
sys.exit(1 if failed else 0)

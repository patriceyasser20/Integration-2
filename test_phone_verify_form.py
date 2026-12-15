"""The cell number check on the booking form itself (Dec 15, Patrice):  python test_phone_verify_form.py
A Verify button under Cell once the number has 11 digits; pressing it texts a code (our server, through GHL) and
shows a box for the 6 digits with Confirm and Resend code (after 30 s). The right code: "Verified". Continue only
works once the number is verified, or once our server said the text couldn't be sent (then the patient may book).
Changing the number after that asks again. The proof goes with the booking.
Only when the server says it's on for this clinic (Demo Dental's forms, Dec 15 1:49 PM); off: the form as before."""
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
CFG = {"clinic": {"name": "Trio"}, "title": "Emergency", "colors": {"main": "#1f3a68"}, "phone_verify": True,
       "types": [{"id": "e", "name": "Dental Emergency", "minutes": 60, "icon": "tooth"}]}
CFG_OFF = dict(CFG, phone_verify=False)
PAGE = ("<html><head><meta charset='utf-8'></head><body style='margin:0'><div id='od-scheduler'></div>"
        "<script src='http://t.test/scheduler/widget.js'></script></body></html>")
SH = "(document.querySelector('#od-scheduler').shadowRoot || document)"


def open_form(b, send_answer=None, width=1100, cfg=None):
    calls = {"send": [], "check": [], "book": []}
    pg = b.new_page(viewport={"width": width, "height": 900})

    def send(route, _req=None):
        calls["send"].append(json.loads(route.request.post_data))
        ans = send_answer or {"ok": True, "sent": True, "wait": 30}
        route.fulfill(status=200, body=json.dumps(ans), content_type="application/json")

    def chk(route, _req=None):
        body = json.loads(route.request.post_data)
        calls["check"].append(body)
        if body.get("code") == "123456":
            route.fulfill(status=200, body=json.dumps({"ok": True, "token": "1.999.SIG"}), content_type="application/json")
        else:
            route.fulfill(status=400, body=json.dumps({"error": "That code isn't right. Please check the text and try again."}),
                          content_type="application/json")

    def book(route, _req=None):
        calls["book"].append(json.loads(route.request.post_data))
        route.fulfill(status=200, body=json.dumps({"ok": True, "appointments": [{"ok": True, "name": "Ann Lee", "type": "x", "when": "y"}]}),
                      content_type="application/json")
    pg.route("http://t.test/", lambda r, _q=None: r.fulfill(body=PAGE, content_type="text/html"))
    pg.route("http://t.test/scheduler/widget.js", lambda r, _q=None: r.fulfill(body=w, content_type="application/javascript"))
    pg.route("http://t.test/scheduler/config*", lambda r, _q=None: r.fulfill(body=json.dumps(cfg or CFG), content_type="application/json"))
    pg.route("http://t.test/scheduler/availability*", lambda r, _q=None: r.fulfill(body=json.dumps(AV), content_type="application/json"))
    pg.route("http://t.test/scheduler/version*", lambda r, _q=None: r.fulfill(body='{"version": 1}', content_type="application/json"))
    pg.route("http://t.test/scheduler/verify/send", send)
    pg.route("http://t.test/scheduler/verify/check", chk)
    pg.route("http://t.test/scheduler/book_many", book)
    pg.goto("http://t.test/")
    pg.wait_for_timeout(600)
    pg.locator(".tm").first.click()
    pg.locator("[data-act=next0]").click()
    pg.wait_for_timeout(300)
    pg.locator(".seg label").nth(1).click()
    for sel, v in {"#first_name": "Ann", "#last_name": "Lee", "#birth_date": "1990-01-01", "#email": "ann@example.com"}.items():
        pg.fill(sel, v)
    pg.locator("input[name=gender][value=Female]").check()
    return pg, calls


def vis(pg, sel):
    return pg.locator(sel).count() > 0 and pg.locator(sel).first.is_visible()


def cont(pg):
    pg.locator("button[type=submit].btn").click()
    pg.wait_for_timeout(500)


if sync_playwright:
    with sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:
            b = None
            print("(no browser here, skipped: " + str(e).splitlines()[0][:100] + ")")
        if b:
            pg, calls = open_form(b)
            pg.fill("#phone", "1416555")
            check("fewer than 11 digits: no Verify button yet", not vis(pg, "[data-pv=send]"))
            pg.fill("#phone", "1 (416) 555-0123")
            check("11 digits: a Verify button under Cell, with why", vis(pg, "[data-pv=send]")
                  and "text you a code" in pg.locator(".pv").inner_text())
            pg.screenshot(path="/tmp/pv_1_button.png", clip=pg.locator("#phone").locator("xpath=..").bounding_box())
            cont(pg)
            check("Continue before verifying: asked to verify, under Cell", pg.locator("[data-act=book]").count() == 0
                  and "verify" in pg.locator(".fld.bad .err").inner_text().lower()
                  and pg.locator(".fld.bad #phone").count() == 1)
            pg.locator("[data-pv=send]").click()
            pg.wait_for_timeout(400)
            check("Verify: the number and the name go to our server", calls["send"] and calls["send"][-1].get("phone") == "+14165550123"
                  and calls["send"][-1].get("first_name") == "Ann" and calls["send"][-1].get("last_name") == "Lee")
            check("...a box for the code, says where it was texted, the cursor in it",
                  vis(pg, "#pv_code") and "1 (416) 555-0123" in pg.locator(".pv").inner_text()
                  and pg.evaluate(f"() => {SH}.activeElement && {SH}.activeElement.id") == "pv_code")
            check("...the code box suits a texted code (numbers, one-time-code)",
                  pg.get_attribute("#pv_code", "inputmode") == "numeric" and pg.get_attribute("#pv_code", "autocomplete") == "one-time-code")
            rs = pg.locator("[data-pv=resend]").inner_text()
            check("...Resend code waits 30 s", pg.locator("[data-pv=resend]").is_disabled() and ("30 s" in rs or "29 s" in rs))
            check("the message under Cell went away", pg.locator(".fld.bad").count() == 0)
            pg.screenshot(path="/tmp/pv_2_code.png", clip=pg.locator("#phone").locator("xpath=..").bounding_box())
            pg.fill("#pv_code", "111111")
            pg.locator("[data-pv=confirm]").click()
            pg.wait_for_timeout(300)
            check("a wrong code: the server's message, still not verified",
                  "isn't right" in pg.locator(".pv").inner_text() and not vis(pg, ".pv-ok"))
            pg.fill("#pv_code", "123456")
            pg.keyboard.press("Enter")
            pg.wait_for_timeout(300)
            check("the right code (Enter works): Verified, the code box gone",
                  vis(pg, ".pv-ok") and "Verified" in pg.locator(".pv-ok").inner_text() and not vis(pg, "#pv_code")
                  and calls["check"][-1] == {"phone": "+14165550123", "code": "123456"})
            check("...Enter in the code box didn't press Continue", pg.locator("[data-act=book]").count() == 0)
            pg.screenshot(path="/tmp/pv_3_ok.png", clip=pg.locator("#phone").locator("xpath=..").bounding_box())
            pg.fill("#phone", "1 (416) 555-0124")
            check("the number changed: not verified any more, Verify again", not vis(pg, ".pv-ok") and vis(pg, "[data-pv=send]"))
            pg.fill("#phone", "1 (416) 555-0123")
            check("back to the verified number: Verified again (no new code)", vis(pg, ".pv-ok") and len(calls["send"]) == 1)
            cont(pg)
            check("verified: Continue goes on to the review", pg.locator("[data-act=book]").count() == 1)
            pg.locator("[data-act=book]").click()
            pg.wait_for_timeout(500)
            check("the proof goes with the booking", calls["book"] and calls["book"][-1]["appointments"][0].get("phone_token") == "1.999.SIG")
            pg.close()

            pg, calls = open_form(b, send_answer={"ok": True, "sent": False, "token": "0.999.SIG",
                                                  "error": "We couldn't text this number just now. You can still book; the clinic will confirm your number."})
            pg.fill("#phone", "14165550123")
            pg.locator("[data-pv=send]").click()
            pg.wait_for_timeout(400)
            check("the text couldn't be sent: says so, no code box", "still book" in pg.locator(".pv").inner_text() and not vis(pg, "#pv_code"))
            cont(pg)
            check("...Continue works; the not-verified proof goes with the booking", pg.locator("[data-act=book]").count() == 1)
            pg.locator("[data-act=book]").click()
            pg.wait_for_timeout(500)
            check("...booked with it", calls["book"][-1]["appointments"][0].get("phone_token") == "0.999.SIG")
            pg.close()

            pg, calls = open_form(b, width=390)
            pg.fill("#phone", "14165550123")
            pg.locator("[data-pv=send]").click()
            pg.wait_for_timeout(400)
            box = pg.locator(".pv").bounding_box()
            fld = pg.locator("#phone").bounding_box()
            check("on a phone: the code box and its buttons fit under Cell", box["x"] >= fld["x"] - 1
                  and box["x"] + box["width"] <= fld["x"] + fld["width"] + 1)
            pg.screenshot(path="/tmp/pv_phone.png", clip=pg.locator("#phone").locator("xpath=..").bounding_box())
            pg.close()

            print("--- a clinic where it's off: the form as before")
            pg, calls = open_form(b, cfg=CFG_OFF)
            pg.fill("#phone", "14165550123")
            check("no Verify button, nothing under Cell", not vis(pg, "[data-pv=send]") and pg.locator(".pv").count() == 0)
            cont(pg)
            check("Continue goes on to the review without a code", pg.locator("[data-act=book]").count() == 1)
            pg.locator("[data-act=book]").click()
            pg.wait_for_timeout(500)
            check("booked; nothing was texted", calls["book"] and not calls["send"])
            b.close()
else:
    print("(Playwright isn't installed here: skipped)")

print("\n" + ("all passed" if not failed else f"{failed} FAILED"))
sys.exit(1 if failed else 0)

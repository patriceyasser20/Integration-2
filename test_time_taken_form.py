"""The chosen time was booked by someone else meanwhile (Dec 22, Patrice):  python test_time_taken_form.py
The form stays on its last page (Review): the message is there, the taken appointment is marked, and "Choose another
time" takes the patient back to the first page with fresh times, on the same day when it still has some. Everything
typed is kept. (Before: straight to the first page with the message in place of the calendar, so no time to pick.)"""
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
DAY = [(t + datetime.timedelta(days=d)).isoformat() for d in range(1, 9)]
CFG = {"clinic": {"name": "Trio"}, "title": "Book", "colors": {"main": "#1f3a68"},
       "types": [{"id": "e", "name": "Dental Emergency", "minutes": 60, "icon": "tooth"},
                 {"id": "c", "name": "Cosmetic Consultation", "minutes": 20, "icon": "tooth"}]}
PAGE = ("<html><head><meta charset='utf-8'></head><body style='margin:0'><div id='od-scheduler'></div>"
        "<script src='http://t.test/scheduler/widget.js'></script></body></html>")
MSG = "Sorry, that time was just booked. Please pick another one."
DONE = {"ok": True, "appointments": [{"ok": True, "name": "Ann Lee", "type": "x", "when": "y"}]}


def open_form(b, answers, days, width=1100):
    """answers: what the server says to each Reserve, in order; days: the free times, changed by the test."""
    booked = []
    pg = b.new_page(viewport={"width": width, "height": 900})

    def give(body, kind="application/json", status=200):
        return lambda r, _q=None: r.fulfill(status=status, body=body, content_type=kind)

    def book(route, _req=None):
        booked.append(json.loads(route.request.post_data))
        ans = answers.pop(0)
        route.fulfill(status=200 if ans.get("ok") else 409, body=json.dumps(ans), content_type="application/json")
    pg.route("http://t.test/", give(PAGE, "text/html"))
    pg.route("http://t.test/scheduler/widget.js", give(w, "application/javascript"))
    pg.route("http://t.test/scheduler/config*", give(json.dumps(CFG)))
    pg.route("http://t.test/scheduler/availability*", lambda r, _q=None: r.fulfill(
        body=json.dumps({"version": 1, "days": days}), content_type="application/json"))
    pg.route("http://t.test/scheduler/version*", give('{"version": 1}'))
    pg.route("http://t.test/scheduler/book_many", book)
    pg.goto("http://t.test/")
    pg.wait_for_timeout(500)
    return pg, booked


def person(pg, first, day, time, kind="c"):
    pg.locator(f"[data-type={kind}]").click()
    pg.wait_for_timeout(300)
    pg.locator(f"[data-day='{day}']").click()
    pg.locator(f"[data-time='{time}']").click()
    pg.locator("[data-act=next0]").click()
    pg.wait_for_timeout(200)
    pg.locator(".seg label").nth(1).click()
    for sel, v in {"#first_name": first, "#last_name": "Lee", "#birth_date": "1990-01-01", "#email": "ann@example.com",
                   "#phone": "1 (416) 555-0123"}.items():
        pg.fill(sel, v)
    pg.locator("input[name=gender][value=Female]").check()
    pg.locator("button[type=submit].btn").click()
    pg.wait_for_timeout(300)


def on(pg):
    return pg.locator(".st.on").inner_text().strip()


def week_day():
    """Two days of the same week as shown first, so no arrow is needed."""
    a = datetime.date.fromisoformat(DAY[0])
    return (DAY[0], DAY[1]) if a.weekday() != 5 else (DAY[1], DAY[2])


if sync_playwright:
    with sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:
            b = None
            print("(no browser here, skipped: " + str(e).splitlines()[0][:100] + ")")
        if b:
            d0, d1 = week_day()
            print("--- one patient")
            days = {d: ["09:30", "10:00"] for d in DAY if d >= d0}
            pg, booked = open_form(b, [{"error": MSG, "taken": True, "index": 0}, DONE], days)
            person(pg, "Ann", d1, "09:30")
            days[d1] = ["10:00"]                                   # someone else has 9:30 now
            pg.locator("[data-act=book]").click()
            pg.wait_for_timeout(500)
            check("the form stays on the last page", on(pg) == "Review")
            check("...with the message there", MSG in pg.locator(".err").inner_text() and pg.locator(".err").count() == 1)
            check("...the taken appointment marked", pg.locator(".ap.bad").count() == 1 and "Ann Lee" in pg.locator(".ap.bad").inner_text())
            check("...one main button, 'Choose another time' (no Reserve for a time that's gone)",
                  pg.locator("[data-act=repick]").inner_text().strip() == "Choose another time" and pg.locator("[data-act=book]").count() == 0)
            pg.screenshot(path="/tmp/taken_1.png", full_page=True)
            pg.locator("[data-act=back2]").click()
            pg.wait_for_timeout(200)
            pg.locator("button[type=submit].btn").click()
            pg.wait_for_timeout(200)
            check("Previous and Continue: the message is still there", on(pg) == "Review" and pg.locator("[data-act=repick]").count() == 1)
            pg.locator("[data-act=repick]").click()
            pg.wait_for_timeout(500)
            check("the button goes back to the first page, same visit type, no message in the way", on(pg) == "Appointment"
                  and "Cosmetic Consultation" in pg.locator(".svh").inner_text() and pg.locator(".err").count() == 0)
            check("...with the calendar, on the same day, and without the taken time",
                  pg.locator(f"[data-day='{d1}'].on").count() == 1 and pg.locator("[data-time='10:00']").count() == 1
                  and pg.locator("[data-time='09:30']").count() == 0)
            check("...Continue waits for a new time", pg.locator("[data-act=next0]").is_disabled())
            pg.screenshot(path="/tmp/taken_2.png", full_page=True)
            pg.locator("[data-time='10:00']").click()
            pg.locator("[data-act=next0]").click()
            pg.wait_for_timeout(200)
            check("everything typed is kept", pg.input_value("#first_name") == "Ann" and pg.input_value("#email") == "ann@example.com"
                  and "555-0123" in pg.input_value("#phone"))
            pg.locator("button[type=submit].btn").click()
            pg.wait_for_timeout(200)
            check("the last page again: nothing marked, Reserve is back", pg.locator(".err").count() == 0
                  and pg.locator(".ap.bad").count() == 0 and pg.locator("[data-act=book]").count() == 1)
            pg.locator("[data-act=book]").click()
            pg.wait_for_timeout(400)
            check("booked with the new time", booked[-1]["appointments"][0]["time"] == "10:00" and pg.locator(".okb").count() == 1)
            pg.close()

            print("--- that day has no times left")
            days = {d: ["09:30"] for d in DAY if d >= d0}
            pg, booked = open_form(b, [{"error": MSG, "taken": True, "index": 0}], days)
            person(pg, "Ann", d1, "09:30")
            days[d1] = []
            pg.locator("[data-act=book]").click()
            pg.wait_for_timeout(400)
            pg.locator("[data-act=repick]").click()
            pg.wait_for_timeout(500)
            check("the first day with times is shown", pg.locator(f"[data-day='{d0}'].on").count() == 1 and pg.locator("[data-time]").count() == 1)
            pg.close()

            print("--- two patients, the FIRST one's time is gone")
            days = {d: ["09:30", "10:00", "11:00"] for d in DAY if d >= d0}
            pg, booked = open_form(b, [{"error": MSG, "taken": True, "index": 0}, DONE], days, width=390)
            person(pg, "Ann", d1, "09:30")
            pg.locator("[data-act=addp]").click()
            pg.wait_for_timeout(200)
            person(pg, "Bob", d1, "10:00")
            days[d1] = ["11:00"]
            pg.locator("[data-act=book]").click()
            pg.wait_for_timeout(400)
            check("only the first patient's is marked", pg.locator(".ap").count() == 2 and pg.locator(".ap.bad").count() == 1
                  and "Ann Lee" in pg.locator(".ap.bad").inner_text())
            bx = pg.locator("[data-act=repick]").bounding_box()
            check("on a phone: the button is on one line and fits", bx["height"] < 60 and bx["x"] + bx["width"] <= 390)
            pg.screenshot(path="/tmp/taken_3.png", full_page=True)
            pg.locator("[data-act=repick]").click()
            pg.wait_for_timeout(400)
            pg.locator("[data-time='11:00']").click()
            pg.locator("[data-act=next0]").click()
            pg.wait_for_timeout(200)
            check("the first patient picks again, not the second", pg.input_value("#first_name") == "Ann")
            pg.locator("button[type=submit].btn").click()
            pg.wait_for_timeout(200)
            pg.locator("[data-act=book]").click()
            pg.wait_for_timeout(300)
            check("both booked, the second's time untouched", sorted((x["first_name"], x["time"]) for x in booked[-1]["appointments"])
                  == [("Ann", "11:00"), ("Bob", "10:00")])
            pg.close()

            print("--- the taken one is removed instead")
            days = {d: ["09:30", "10:00"] for d in DAY if d >= d0}
            pg, booked = open_form(b, [{"error": MSG, "taken": True, "index": 1}], days)
            person(pg, "Ann", d1, "09:30")
            pg.locator("[data-act=addp]").click()
            pg.wait_for_timeout(200)
            person(pg, "Bob", d1, "10:00")
            pg.locator("[data-act=book]").click()
            pg.wait_for_timeout(400)
            pg.locator("[data-rm='1']").click()
            pg.wait_for_timeout(200)
            check("the other patient can be booked: no message, Reserve is back", pg.locator(".err").count() == 0
                  and pg.locator(".ap").count() == 1 and "Ann" in pg.locator(".ap").inner_text() and pg.locator("[data-act=book]").count() == 1)
            b.close()
else:
    print("(Playwright isn't installed here: skipped)")

print("\n" + ("all passed" if not failed else f"{failed} FAILED"))
sys.exit(1 if failed else 0)

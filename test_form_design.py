"""The booking form's combined design (Dec 8): the clinic's name large and centred with its round logo, its address and
phone on one line, the form's name under it; steps as dots on a line (Appointment, Patient info, Review); one box with
the service and "Available appointments", the week with day tiles, Month view and "Next available ->", the day in
full and the times as round buttons by part of the day; the Continue bar at the bottom. No coloured band any more.
On the form's own page (and in the iframe), the round logo glides along when the page scrolls: it stays at the top,
in the centre, the same size, and the form moves under it.   python test_form_design.py"""
import datetime
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
w = open(os.path.join(HERE, "scheduler_widget.js"), encoding="utf-8").read()
css = w[w.index("function css(main)"):w.index("function onlyType()")]
failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


def rule(sel):
    m = re.search(r'(?:^|[}"])' + re.escape(sel) + r"\{([^}]*)\}", css)
    return m.group(1) if m else ""


print("--- the top")
check("no coloured band or badge any more", 'class="band"' not in w and 'class="badge"' not in w and ".band{" not in css)
check("the whole logo shows inside the circle (object-fit:contain, a small gap from the border)", "border-radius:50%" in rule(".logo")
      and "object-fit:contain" in rule(".logo img") and "object-fit:cover" not in rule(".logo img") and "padding:8px" in rule(".logo"))
def px(rule_text, prop):
    m = re.search(r"(?:^|;)" + prop + r":(\d+)px", rule_text)
    return int(m.group(1)) if m else 0


check("the circle is big (Dec 9: 72px looked too small): 120px on a computer, 96px on a phone",
      px(rule(".logo"), "width") == 120 and px(rule(".logo"), "height") == 120
      and "width:96px;height:96px" in css)
check("the space above the clinic's name fits the bigger circle (no overlap)",
      int(re.search(r"padding:(\d+)px", rule(".head")).group(1)) >= px(rule(".logo"), "margin-top") + 120 + 8
      and ".head{padding:126px" in css)
check("the clinic's name large, in its colour, centred", "color:var(--main)" in rule(".head h1")
      and "text-align:center" in rule(".head"))
check("address (map link) and phone (call link) on one line, no 'Call us' boxes", 'class="meta"' in w
      and "encodeURIComponent(cl.address)" in w and "'tel:' + esc(cl.phone.replace(" in w and 'class="ci"' not in w)
check("the form's name under it", '<p class="fname">' in w)

print("--- the steps")
check("dots on a line, labelled Appointment, Patient info, Review", '["Appointment", "Patient info", "Review"]' in w
      and 'class="trk"' in w and "border-radius:50%" in rule(".st em"))

print("--- the appointment step")
check("one box: the service with its length, then 'Available appointments'", 'class="box"' in w
      and "Available appointments" in w and "' mins)</small>'" in w)
check("the week: arrows on each side of the dates", 'class="wkh"' in w and "justify-content:space-between" in rule(".wkh"))
check("'Month view' and 'Next available ->'", "Next available &rarr;" in w and "Month view" in w)
check("the day in full, with the year", "'<div class=\"dl\">' + longDate(S.date) + '</div>'" in w)
check("times as round buttons", "border-radius:999px" in rule(".tm"))

print("--- the glide")
check("the logo glides along: it stays at the top, in the centre (the form's own page / the iframe)",
      "position:sticky" in rule(".stand .lgw") and "justify-content:center" in rule(".lgw") and 'class="lgw"' in w)
check("...the same size: never shrunk, never moved to the side, no second small bar",
      not re.search(r"\.logo[^{]*\{[^}]*(scale|translate)", css) and 'class="mini"' not in w and "var(--p" not in css)
check("motion off for people who ask for less", re.search(r"prefers-reduced-motion:reduce\)\{[^}]*transition:none", css) is not None)

# A real browser, when there is one here (Playwright): the page drawn, then scrolled
try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None
if sync_playwright:
    t = datetime.date.today()
    av = {"version": 1, "days": {(t + datetime.timedelta(days=d)).isoformat(): ["09:30", "10:00", "14:00", "15:30"]
                                  for d in range(1, 9)}}
    cfg = {"clinic": {"name": "Trio Dentistry", "phone": "(905) 555-0123", "address": "320 Niagara St"},
           "title": "Emergency", "colors": {"main": "#1f3a68"},
           "types": [{"id": "e", "name": "Dental Emergency", "minutes": 60, "icon": "tooth"}], "step": 30}
    page_html = ("<html><head><meta charset='utf-8'></head><body style='margin:0'><div id='od-scheduler' data-standalone></div>"
                 "<script src='http://t.test/scheduler/widget.js'></script><div style='height:1500px'></div></body></html>")
    got = {}
    with sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:   # no browser installed here (e.g. the Docker tests): the checks above still ran
            print("(no browser here, the browser check is skipped: " + str(e).splitlines()[0][:100] + ")")
            b = None
        if b:
            pg = b.new_page(viewport={"width": 1100, "height": 700})
            pg.route("http://t.test/", lambda r: r.fulfill(body=page_html, content_type="text/html"))
            pg.route("http://t.test/scheduler/widget.js", lambda r: r.fulfill(body=w, content_type="application/javascript"))
            pg.route("http://t.test/scheduler/config*", lambda r: r.fulfill(body=json.dumps(cfg), content_type="application/json"))
            pg.route("http://t.test/scheduler/availability*", lambda r: r.fulfill(body=json.dumps(av), content_type="application/json"))
            pg.route("http://t.test/scheduler/version*", lambda r: r.fulfill(body="{\"version\": 1}", content_type="application/json"))
            pg.goto("http://t.test/")
            pg.wait_for_timeout(700)
            sh = "document.querySelector('#od-scheduler').shadowRoot || document.querySelector('#od-scheduler')"
            got["text"] = pg.evaluate(f"(({sh}).textContent)")
            got["before"] = pg.evaluate(f"(r => [r.left, r.width])(({sh}).querySelector('.logo').getBoundingClientRect())")
            pg.mouse.wheel(0, 600)
            pg.wait_for_timeout(700)
            got["scrolled"] = pg.evaluate(f"(({sh}).querySelector('.w').classList.contains('scrolled'))")
            got["after"] = pg.evaluate(f"(r => [r.left, r.width, r.top])(({sh}).querySelector('.logo').getBoundingClientRect())")
            b.close()
    if got:
        txt = got["text"]
        check("browser: the page shows the name, the form, the steps, the box and the times",
              all(x in txt for x in ("Trio Dentistry", "Emergency", "Appointment", "Patient info", "Review",
                                     "Dental Emergency", "Available appointments", "Next available", "9:30 AM")))
        check("browser: scrolled down, the logo is still on screen at the top, same place across, same size",
              got["scrolled"] and 0 <= got["after"][2] <= 20 and abs(got["after"][0] - got["before"][0]) < 1
              and abs(got["after"][1] - got["before"][1]) < 1)
else:
    print("(Playwright isn't installed here: the browser check is skipped)")

print("\nall passed" if not failed else f"\n{failed} FAILED")
sys.exit(1 if failed else 0)

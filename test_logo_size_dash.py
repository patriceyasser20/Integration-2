"""The logo's size on the booking form, set on Setup > Clinic details (Dec 15, Patrice):  python test_logo_size_dash.py
A slider (64-140px, 104px by default) under the logo; the round preview next to it takes that size as it moves, so the
clinic sees the size the form will show. Saved in SCHEDULER_CLINIC as logo_size."""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_booking_forms_od_screen.py"), encoding="utf-8").read()
exec(src.split("before = {k: st()[k]")[0])   # an Open Dental clinic (od100001) on the dashboard


def clinic():
    return json.loads(st().get("CFG_SCHEDULER_CLINIC") or "{}")


page = a.get(base).get_data(as_text=True)
check("Clinic details: a 'Logo size' slider, 64 to 140, 104 by default",
      re.search(r'<input type="range" name="c_logo_size" min="64" max="140" step="2" value="104"', page) is not None
      and "Logo size on the form" in page)
check("...with the size written next to it", 'data-logo-size-out>104 px<' in page)
check("the round preview starts at that size", re.search(r'class="logoprev"[^>]*style="width:104px;height:104px"', page) is not None)
rules = dict(c_name="Welland", open_0="1", from_0="09:00", to_0="17:00", step="30", notice="4", window="60")
r = save(base, c_logo_size="88", **rules)
check("saved: 88", r.status_code == 200 and clinic().get("logo_size") == 88)
page = a.get(base).get_data(as_text=True)
check("shown again at 88", 'name="c_logo_size" min="64" max="140" step="2" value="88"' in page and 'data-logo-size-out>88 px<' in page)
save(base, c_logo_size="500", **rules)
check("a size out of range: kept within 140", clinic().get("logo_size") == 140)
save(base, c_logo_size="abc", **rules)
check("not a number: the size kept as it was", clinic().get("logo_size") == 140)
save(base, **rules)
check("a page without the slider: kept as it was", clinic().get("logo_size") == 140)
save(base, c_name="Welland 2", **{k: v for k, v in rules.items() if k != "c_name"})
check("other clinic details still saved next to it", clinic().get("name") == "Welland 2" and clinic().get("logo_size") == 140)

print("--- in a browser: the preview follows the slider")
try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None
if sync_playwright:
    html = a.get(base).get_data(as_text=True)

    def static(route, _req=None):
        r = a.get("/dashboard" + route.request.url.split("/dashboard", 1)[-1])
        route.fulfill(status=r.status_code, body=r.get_data(), headers={"content-type": r.content_type})
    with sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:
            b = None
            print("(no browser here, skipped: " + str(e).splitlines()[0][:100] + ")")
        if b:
            pg = b.new_page(viewport={"width": 1400, "height": 900})
            pg.route("http://t.test/dashboard/**", static)
            pg.route("http://t.test/setup", lambda r, _q=None: r.fulfill(body=html, content_type="text/html"))
            pg.goto("http://t.test/setup")
            pg.wait_for_timeout(500)
            pg.locator('input[name="c_logo_size"]').fill("76")
            pg.wait_for_timeout(100)
            wd = pg.evaluate("() => document.querySelector('[data-logo-prev]').getBoundingClientRect().width")
            check("moved to 76: the preview is 76px and says 76 px",
                  abs(wd - 76) < 1 and pg.locator("[data-logo-size-out]").inner_text() == "76 px")
            pg.evaluate("() => document.activeElement.blur()")
            pg.locator("#details").screenshot(path="/tmp/logo_size.png")
            b.close()
else:
    print("(Playwright isn't installed here: skipped)")

print("\n" + ("all passed" if not failed else f"{failed} FAILED"))
sys.exit(1 if failed else 0)

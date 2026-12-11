"""(Dec 11, Patrice) The Profound team's BCC can be removed for one clinic (e.g. Demo Dental, a test clinic): each of
the 4 pills on the Booking alerts card has an ×; Save remembers what was removed FOR THAT CLINIC
(CFG_GHL_PROFOUND_SKIP), and "Put back" shows them again. A removed address is left out of that clinic's
"Booking BCC - <calendar>" custom value (its GHL workflow's Bcc) and of the Profound server's own emails for it;
every other clinic keeps the whole list.

    python test_profound_skip.py
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_part21.py"), encoding="utf-8").read()
exec(src.split('print("--- the Booking alerts card")')[0])   # bk100001: a form on CAL-EM ("Emergencies"), admin (a)
import booking_bcc  # noqa: E402
from dashboard import custom_values  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


TEAM = list(booking_bcc.DEFAULT_PROFOUND)
calendars.team_member_email = lambda cid, cal, user=None: ""
calendars.set_booking_alerts = lambda *a, **k: None
written = []
custom_values.save_booking_values = lambda cid, cals, cc, bcc, team, to=None: written.append(list(team)) or {}

pg = a.get(base).get_data(as_text=True)
card = pg[pg.index('id="alerts"'):].split("</section>")[0]
check("each Profound pill has an × to remove it for this clinic",
      len(re.findall(r'<button type="button"[^>]*data-rmprof', card)) == 4
      and all(f'name="profound_keep" value="{x}"' in card for x in TEAM))

keep = TEAM[2:]   # Fadi and Lina removed
r = a.post(base, data=dict(BASE_FORM, csrf=csrf_of(a.get(base)), profound_shown="1", profound_keep=keep,
                           **{"alerts_CAL-EM": "front@clinic.com"}))
st = clinic_registry.get("bk100001")["settings"]
check("Save: the removed ones kept for this clinic", json.loads(st.get("CFG_GHL_PROFOUND_SKIP") or "[]") == TEAM[:2])
check("this clinic's team: without them", booking_bcc.profound_for("bk100001") == keep)
check("another clinic: the whole list", booking_bcc.profound_for("zz-other") == TEAM)
check("its GHL custom value (the workflow's Bcc) leaves them out", written and written[-1] == keep)
pg = a.get(base).get_data(as_text=True)
card = pg[pg.index('id="alerts"'):].split("</section>")[0]
shown = re.findall(r'<span class="to"[^>]*>BCC: ([^<]*)<', card)
check("the card: the removed ones hidden, a 'Put back' to show them again",
      [x for x in shown] == TEAM and card.count("hidden data-profrm") == 2 and "data-putback" in card
      and all(f'name="profound_keep" value="{x}"' in card for x in keep)
      and not any(f'name="profound_keep" value="{x}" ' in card and "disabled" not in card for x in TEAM[:2]))

r = a.post(base, data=dict(BASE_FORM, csrf=csrf_of(a.get(base)), **{"alerts_CAL-EM": "front@clinic.com"}))
check("a Save from a page without the pills leaves it as it is",
      json.loads(clinic_registry.get("bk100001")["settings"].get("CFG_GHL_PROFOUND_SKIP") or "[]") == TEAM[:2])
r = a.post(base, data=dict(BASE_FORM, csrf=csrf_of(a.get(base)), profound_shown="1", profound_keep=TEAM,
                           **{"alerts_CAL-EM": "front@clinic.com"}))
check("put back and saved: the whole list again", booking_bcc.profound_for("bk100001") == TEAM)
r = a.post(base, data=dict(BASE_FORM, csrf=csrf_of(a.get(base)), profound_shown="1",
                           **{"alerts_CAL-EM": "front@clinic.com"}))
check("all four removed: nobody from Profound for this clinic", booking_bcc.profound_for("bk100001") == [])

print("--- in a browser: × and Put back")
r = a.post(base, data=dict(BASE_FORM, csrf=csrf_of(a.get(base)), profound_shown="1", profound_keep=TEAM,
                           **{"alerts_CAL-EM": "front@clinic.com"}))   # all four shown again
try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None
if sync_playwright:
    with sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:
            b = None
            print("(no browser here, skipped)")
        if b:
            pg_ = b.new_page(viewport={"width": 1200, "height": 900})

            def serve(route):
                rr = a.get(route.request.url.replace("http://dash.test", ""))
                route.fulfill(status=rr.status_code, body=rr.get_data(),
                              content_type=rr.headers.get("Content-Type", "text/html"))
            pg_.route("http://dash.test/**", serve)
            pg_.goto("http://dash.test" + base)
            keep_now = lambda: pg_.evaluate("() => [...document.querySelectorAll('input[name=profound_keep]')]"
                                            ".filter(i => !i.disabled).map(i => i.value)")
            check("nothing removed: all four kept, no 'Put back'", keep_now() == TEAM
                  and not pg_.locator("[data-putback]").is_visible())
            pg_.locator("[data-prof]:not([hidden]) [data-rmprof]").first.click()
            check("× on a pill: it's hidden, left out on Save, 'Put back' shows",
                  keep_now() == TEAM[1:] and not pg_.locator("[data-prof]").first.is_visible()
                  and pg_.locator("[data-putback]").is_visible())
            pg_.locator("#alerts").screenshot(path="/tmp/profskip.png")
            pg_.locator("[data-putback]").click()
            check("Put back: all four again", keep_now() == TEAM and not pg_.locator("[data-putback]").is_visible())
            b.close()

r = a.post(base, data=dict(BASE_FORM, csrf=csrf_of(a.get(base)), profound_shown="1",
                           **{"alerts_CAL-EM": "front@clinic.com"}))   # all four removed again
print("--- the front door (the Profound server's own email, for clinics not on the workflow)")
folder = os.path.join(ROOT, "bk100001")
booking_bcc.queue({"cal": "CAL-EM", "name": "Bo"}, folder)
sent = []
booking_bcc.send_pending(["bk100001"], ROOT, lists_for=lambda cid: {}, name_of=lambda cid: "T",
                         send=lambda to, s, t: sent.append(to) or True, everyone=lambda: TEAM,
                         workflow_for=lambda cid: False)
check("a clinic with all four removed: no copy to the Profound team", sent == [])

print("\nall passed" if not failed else f"\n{failed} FAILED")
sys.exit(1 if failed else 0)

"""Online booking inside the Setup page (Dec 7), and one Save that keeps everything typed.

Dec 7: Trio Dentistry's opening hours "went back to default after saving": the page had a second button, "Save
booking alerts", that saved ONLY the alerts, so hours typed before it were thrown away. Now every save button on the
page saves all of it. For Profound (who see the Setup page), the Online booking sections are on Setup, in order,
with a menu to jump to each; the Online booking tab leads there. A clinic's own account keeps its Online booking tab.
    python test_setup_booking.py"""
# pyright: reportUndefinedVariable=false
# (a, base, form, csrf_of, clinic_registry, store, ROOT, app... come from the exec() of test_ghl_only_dashboard.py below)
import html as _html
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_ghl_only_dashboard.py"), encoding="utf-8").read()
exec(src.split('puts.clear()\nr = a.post(base + "/booking", data=form)')[0])   # bk100001, a form on CAL-1, admin (a)
from dashboard import calendars as _cals  # noqa: E402
_cals.set_booking_alerts = lambda *x, **k: None   # (Dec 17) a Setup Save sets the calendars' GHL email once: no GHL here
_cals.team_member_email = lambda *x, **k: ""
failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


SETUP = "/dashboard/clinics/bk100001/setup"

print("--- Profound: Online booking is on the Setup page")
r = a.get(base + "/booking")
check("the Online booking page still opens on its own (old links keep working)", r.status_code == 200 and "Opening hours" in r.get_data(as_text=True))
page = a.get(SETUP).get_data(as_text=True)
check("Setup shows its steps and the booking sections: Clinic details, Opening hours, Booking rules, Forms",
      all(x in page for x in ("1. Practice system", "Clinic details", "Opening hours", "Booking rules", 'id="forms"')))
order = [page.find(f'id="{x}"') for x in ("setup-steps", "details", "forms", "hours", "rules")]
check("in this order: steps, Clinic details, Forms (Dec 17: under Clinic details), Opening hours, Booking rules",
      -1 not in order and order == sorted(order))
bar = page[page.index('<nav class="tabs"'):]
bar = bar[:bar.index("</nav>")]
drop = bar[bar.index('data-tab="setup"'):]
menu = drop[drop.index('class="tabmenu-list'):drop.index("</div>")]
parts = [x for x in ("setup-steps", "details", "hours", "rules", "forms", "alerts") if f'#{x}"' in menu]
check("the Setup tab is a menu, like Overview, that jumps to each part",
      'class="tabdrop on' in bar[:bar.index('data-tab="setup"') + 20] and 'aria-haspopup="true"' in drop
      and parts == ["setup-steps", "details", "hours", "rules", "forms", "alerts"]
      and [m for m in re.findall(r'>([^<]+)</a>', menu)] == ["Setup steps", "Clinic details", "Opening hours",
                                                              "Booking rules", "Forms", "Booking alerts"])
check("no second row of links on the page (the menu replaces it)", 'class="jump"' not in page)
check("a click in the Setup menu glides down to its part (smooth scrolling, like Overview; not with reduced motion)",
      re.search(r"@media \(prefers-reduced-motion: no-preference\)\{html\{scroll-behavior:smooth\}\}", page) is not None)
tpl = open(os.path.join(HERE, "dashboard", "templates", "clinic_setup.html"), encoding="utf-8").read()
check("clinic_setup.html has no <script> tag (the Content-Security-Policy blocks inline scripts)",
      re.search(r"<script", tpl, re.I) is None)
ui = open(os.path.join(HERE, "dashboard", "static", "ui.js"), encoding="utf-8").read()
check("ui.js sends a part the Setup page doesn't have to its nearest one, only on the Setup page",
      'getElementById("setup-steps")' in ui and 'forms: ["types"]' in ui and 'types: ["forms"]' in ui)
other = a.get(base + "/bookings").get_data(as_text=True)
obar = other[other.index('<nav class="tabs"'):]
obar = obar[:obar.index("</nav>")]
odrop = obar[obar.index('data-tab="setup"'):]
omenu = odrop[odrop.index('class="tabmenu-list'):odrop.index("</div>")]
check("from the clinic's other tabs, the Setup menu leads to each part of the Setup page",
      all(f'href="{SETUP}#{x}"' in omenu for x in ("setup-steps", "details", "hours", "rules", "forms")))
check("no separate Online booking tab for Profound (it's on Setup)", ">Online booking<" not in bar and ">Setup " in bar)
form = dict(form, csrf=csrf_of(a.get(SETUP)))
m = re.search(r'<form method="post" class="bk"[^>]*action="([^"]+)"', page)
check("the booking form saves to the booking address, marked as sent from Setup",
      m is not None and m.group(1) == base + "/booking" and '<input type="hidden" name="from" value="setup">' in page)
form["from"] = "setup"

print("--- the hours bug: every save button keeps the hours typed")
check("'Save booking alerts' saves the whole page (no separate address that drops the rest)",
      "Save booking alerts" not in page or 'formaction="' + base + '/booking/alerts"' not in page)
r = a.post(base + "/booking", data=dict(form, to="alerts", from_0="10:00", to_0="14:00"))
st = clinic_registry.get("bk100001")["settings"]
check("Save with the alerts' button: the hours typed are saved", json.loads(st["CFG_SCHEDULER_HOURS"]).get("0") == [["10:00", "14:00"]])
check("...and it comes back to Setup, at the alerts", r.status_code == 302 and SETUP in r.headers["Location"]
      and r.headers["Location"].endswith("#alerts"))
form["csrf"] = csrf_of(a.get(SETUP))
r = a.post(base + "/booking/alerts", data=dict(form, from_0="11:00", to_0="15:00"))   # a page opened before this change
st = clinic_registry.get("bk100001")["settings"]
check("an older page still posting to the alerts' address saves the hours too",
      json.loads(st["CFG_SCHEDULER_HOURS"]).get("0") == [["11:00", "15:00"]] and r.status_code == 302)
form["csrf"] = csrf_of(a.get(SETUP))
r = a.post(base + "/booking", data=dict(form, from_0="12:00", to_0="16:00"))
check("the main Save: back to Setup with 'Saved', at the top of the booking part", r.status_code == 302 and SETUP in r.headers["Location"]
      and "saved=1" in r.headers["Location"] and r.headers["Location"].endswith("#details"))
check("Setup says Saved after it", 'class="saved"' in a.get(r.headers["Location"]).get_data(as_text=True))
form["csrf"] = csrf_of(a.get(SETUP))
r = a.post(base + "/booking", data=dict(form, w1f_0="16:00", w1t_0="09:00", w2f_0="", w2t_0="", ex_from_0="", ex_to_0=""))
saved_page = a.post(base + "/booking", data=dict(form, csrf=csrf_of(a.get(base + "/booking")), **{"from": ""}))
check("saved from the Online booking page itself: stays there (as before)", saved_page.status_code == 200
      and 'class="saved"' in saved_page.get_data(as_text=True) and "1. Practice system" not in saved_page.get_data(as_text=True))
page = r.get_data(as_text=True)
check("a mistake: Setup shows the error and keeps what was typed",
      r.status_code == 200 and "opening must be before closing" in page and 'value="16:00"' in page and "1. Practice system" in page)

print("--- one Save, at the end of the page, saves everything on it (Dec 7)")
page = a.get(SETUP).get_data(as_text=True)
saves = re.findall(r"<button(?![^>]*defsave)[^>]*>\s*(Save[^<]*|Rename)\s*</button>", page)   # (not the hidden one Enter presses)
check("only one Save button on the page (no 'Save booking alerts', no pipeline Save, no Rename)", saves == ["Save"])
end = page.rfind(">Save</button>")
check("...at the end: after the booking alerts and every setup step", end > page.find('id="alerts"') > 0
      and end > page.find("3. Pipeline and columns") and end > page.find('id="forms"'))
check("the clinic's name and the pipeline belong to that one form",
      re.search(r'<input[^>]*name="setup_name"[^>]*form="bkform"', page) is not None
      and re.search(r'<select[^>]*name="pipeline"[^>]*form="bkform"', page) is not None
      and '<form method="post" class="bk" id="bkform"' in page)
form["csrf"] = csrf_of(a.get(SETUP))
r = a.post(base + "/booking", data=dict(form, setup_name="Trio Dentistry", setup_pipeline="1", pipeline="PIPE-B",
                                        GHL_STAGE_ID_NEW_APPOINTMENT="ST-BOOKED", INTEGRATION_START="2026-11-20",
                                        from_0="10:30", to_0="15:00"))
st = clinic_registry.get("bk100001")["settings"]
check("one Save: the name, the pipeline and the booking settings all saved, back to Setup",
      r.status_code == 302 and SETUP in r.headers["Location"] and clinic_registry.get("bk100001")["name"] == "Trio Dentistry"
      and st.get("CFG_INTEGRATION_START") == "2026-11-20" and st.get("CFG_GHL_PIPELINE_ID") == "PIPE-B"
      and json.loads(st["CFG_SCHEDULER_HOURS"]).get("0") == [["10:30", "15:00"]])
form["csrf"] = csrf_of(a.get(SETUP))
r = a.post(base + "/booking", data=dict(form, setup_name="Trio Dentistry", setup_pipeline="1", pipeline="PIPE-X",
                                        GHL_STAGE_ID_NEW_APPOINTMENT="ST-BOOKED", from_0="11:00", to_0="15:00"))
check("a pipeline mistake: explained, and nothing on the page is saved",
      r.status_code == 200 and "pipeline isn't in this clinic's GHL" in _html.unescape(r.get_data(as_text=True))
      and json.loads(clinic_registry.get("bk100001")["settings"]["CFG_SCHEDULER_HOURS"]).get("0") == [["10:30", "15:00"]])

print("--- a clinic's own account keeps its Online booking tab")
os.environ["DASHBOARD_CLINIC_ACCESS"] = "1"                     # clinic accounts may sign in
store.add_user("owner@trio.test", "clinic_admin", clinic="bk100001")
users = json.load(open(os.path.join(ROOT, "dashboard", "users.json")))
users["owner@trio.test"].update(hash=generate_password_hash("pw-123456789"), must_change=False)
json.dump(users, open(os.path.join(ROOT, "dashboard", "users.json"), "w"))
o = app.test_client()
o.post("/dashboard/login", data={"email": "owner@trio.test", "password": "pw-123456789", "csrf": csrf_of(o.get("/dashboard/login"))})
r = o.get(base + "/booking")
page = r.get_data(as_text=True)
check("the clinic's admin: Online booking opens as its own page, with its tab", r.status_code == 200
      and "Opening hours" in page and ">Online booking<" in page and "1. Practice system" not in page)
form["csrf"] = csrf_of(o.get(base + "/booking"))
r = o.post(base + "/booking", data=dict(form, from_0="09:00", to_0="13:00"))
check("the clinic's admin saving: stays on Online booking (no Setup for them)",
      SETUP not in (r.headers.get("Location") or "") and r.status_code in (200, 302))

print("\nall passed" if not failed else f"\n{failed} FAILED")
sys.exit(1 if failed else 0)

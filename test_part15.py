"""Proper error pages; the Appointments table without a scroll bar (Dec 3, part 15):  python test_part15.py"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_nav.py"), encoding="utf-8").read().split("# ── clinic tabs ──")[0]
exec(src)                                   # the sample dashboard of test_nav (boss b: Profound admin)
from dashboard import app as appmod  # noqa: E402

W = "/dashboard/opendental/welland"

# ── 1. the dashboard's error pages ──
r = b.post(W + "/appointments/sources", data={"csrf": "old-token"})            # a form from a page left open
t = r.get_data(as_text=True)
assert r.status_code == 400 and "Bad Request" not in t and 'class="card errcard"' in t
assert "This page had expired" in t and "Reload the page and try again" in t
assert '<nav class="side"' in t                                                  # in the dashboard, signed in
anon = app.test_client()
anon.get("/dashboard/login")
r = anon.post("/dashboard/login", data={"csrf": "old-token", "email": "x@y.ca", "password": "nope"})
assert r.status_code == 302 and r.headers["Location"].endswith("/dashboard/login")   # signed out: just sign in again
t = anon.get("/dashboard/login").get_data(as_text=True)
assert "had expired" in t and "try again" in t
print("ok  an expired form: a proper page (signed in) or back to sign-in with a note (signed out)")

for path in ("/dashboard/nope", "/dashboard/opendental/nobody", "/dashboard/a/b/c/d"):
    r = b.get(path, follow_redirects=True)            # (/dashboard/nope goes to /dashboard/nope/ first)
    t = r.get_data(as_text=True)
    assert r.status_code == 404 and 'class="card errcard"' in t and "Page not found" in t, (path, r.status_code, t[:200])
r = b.get("/dashboard/login", headers={"Accept": "text/html"})
assert r.status_code == 200                                                      # real pages untouched
r = b.put("/dashboard/overview")                                                  # a wrong method: a proper page too
assert r.status_code in (404, 405) and 'class="card errcard"' in r.get_data(as_text=True)
r = b.post("/dashboard/old/removed/address", data={"csrf": csrf(b.get(W).get_data(as_text=True))})
assert r.status_code == 404 and "Page not found" in r.get_data(as_text=True)    # a removed address: not found
app.config["PROPAGATE_EXCEPTIONS"] = False
real = appmod.clinics.overview
appmod.clinics.overview = lambda *a, **k: 1 / 0
r = b.get("/dashboard/overview")
appmod.clinics.overview = real
t = r.get_data(as_text=True)
assert r.status_code == 500 and 'class="card errcard"' in t and "Something went wrong" in t and "ZeroDivision" not in t
r = b.get("/dashboard/opendental/welland/booking/forms/nope")
assert r.status_code == 404 and "Page not found" in r.get_data(as_text=True)    # an abort(404) inside a page
print("ok  page not found, wrong method and a crash: proper dashboard pages (no technical details shown)")

# ── 2. patient-facing links (the front door) ──
import launcher  # noqa: E402
lc = launcher.app.test_client()
r = lc.get("/c/nobody/scheduler", headers={"Accept": "text/html,application/xhtml+xml,*/*;q=0.8"})
t = r.get_data(as_text=True)
assert r.status_code == 404 and r.mimetype == "text/html" and "This page isn't available" in t and "nobody" not in t
r = lc.get("/c/nobody/scheduler/availability", headers={"Accept": "application/json"})
assert r.status_code == 404 and r.is_json                                       # the booking form's own calls: JSON
r = lc.post("/c/nobody/pms", json={"x": 1})
assert r.status_code == 404 and r.is_json                                       # webhooks: JSON, as before
r = lc.post("/c/nobody/pms", data="x", headers={"Accept": "text/html"})
assert r.status_code == 404 and r.is_json                                       # anything but a page view: JSON
import error_page  # noqa: E402
h = error_page.html(503, "Back in a moment", "Please try again in a minute.")
assert h.startswith("<!doctype html>") and "prefers-color-scheme:dark" in h and "<script" not in h
print("ok  patient-facing links: a clean page in a browser; the form's calls and webhooks keep their JSON")

# ── 3. Appointments: no scroll bar ──
tpl = open(os.path.join(HERE, "dashboard", "templates", "appointments.html"), encoding="utf-8").read()
assert 'overflow-x:auto' not in tpl and '<table class="wkt">' in tpl
assert re.search(r"\.wkt\{[^}]*table-layout:fixed", tpl)
wkt = tpl.split('<table class="wkt">')[1].split("</table>")[0]
assert '<th class="n">Total</th>' in wkt and ">Appointments</th>" not in wkt
for k in ("Total", "Came in", "No-shows", "Cancelled"):
    assert f'data-l="{k}"' in tpl, k                                            # labels for the phone cards
assert re.search(r"@media \(max-width:1100px\)\{[^@]*\.wkt tr\{display:grid", tpl)
page = b.get(W).get_data(as_text=True)
apt = page.split('id="appointments"')[1].split("</section>")[0]
assert "overflow-x:auto" not in apt
assert re.search(r'<td class="wk"><b>[A-Z][a-z]{2} \d{1,2}</b>', apt), apt[:2000]   # "Nov 30", not 2026-11-30
print("ok  Appointments: a fixed table that fits (Week as 'Nov 30', 'Total'), cards on narrow screens")
print("\nALL PART 15 TESTS PASSED")

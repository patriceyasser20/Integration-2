"""Add a clinic in the top bar (Dec 2, part 9):  python test_part9.py
A black "Add a clinic" button at the top right, between the light/dark button and the account, with a menu of the
kinds of clinic to add (Open Dental, Oryx, booking only); no longer in the sidebar."""
import re
import sys
import os

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_nav.py"), encoding="utf-8").read().split("# ── clinic tabs ──")[0]
exec(src)                                   # the sample dashboard of test_nav (boss b: Profound admin)

page = b.get("/dashboard/overview").get_data(as_text=True)
top = page.split('<div class="top">')[1].split('<nav class="side"')[0] if '<div class="top">' in page else ""
assert top, "the top bar"
i_theme, i_add, i_acc = top.index("data-theme-toggle"), top.index('class="newclinic kebab"'), top.index('class="account kebab"')
assert i_theme < i_add < i_acc                                       # between light/dark and the account
add = top[i_add:i_acc]
assert re.search(r"<summary[^>]*>.*Add a clinic.*</summary>", add, re.S)
items = re.findall(r'<a class="kitem" href="([^"]+)">([^<]+)</a>', add)
assert items == [("/dashboard/clinics/new?pms=opendental", "Open Dental clinic"),
                 ("/dashboard/clinics/new?pms=oryx", "Oryx clinic"),
                 ("/dashboard/clinics/new?pms=ghl_only", "Booking-only clinic (no practice system)")], items
side = page.split('<nav class="side"')[1].split("<main>")[0]   # (the open clinic's sub-menu is a nav too, Dec 4)
assert "Add a clinic" not in side and "/dashboard/clinics/new" not in side
css = "".join(x.split("</style>")[0] for x in page.split("<style>")[1:])
assert re.search(r"details\.newclinic>summary\{[^}]*background:var\(--btn\)[^}]*color:var\(--btn-ink\)", css)
print("ok  'Add a clinic': a black button in the top bar with the three kinds; gone from the sidebar")

from dashboard import app as appmod  # noqa: E402
appmod._ghl_status = lambda cid: {"ready": True}                          # the GHL app is set up (the form shows)
for pms in ("oryx", "ghl_only", "opendental"):
    p = b.get(f"/dashboard/clinics/new?pms={pms}").get_data(as_text=True)
    assert re.search(r'<option value="' + pms + r'" selected', p), pms         # that kind already picked
p = b.get("/dashboard/clinics/new?pms=<x>").get_data(as_text=True)
assert '<option value="opendental" selected' in p                         # anything else: the default
print("ok  each item opens the Add a clinic page with that kind picked")

d, _ = login("desk@welland.ca")
page = d.get("/dashboard/opendental/welland/problems").get_data(as_text=True)
assert 'class="newclinic' not in page                                     # only for those who may add clinics
print("ok  not shown to clinic accounts")
ui = open(os.path.join(HERE, "dashboard", "static", "ui.js"), encoding="utf-8").read()
hover = ui.split("// The top bar's Add a clinic menu opens on hover")[1] if "// The top bar's Add a clinic menu opens on hover" in ui else ""
assert 'details.newclinic' in hover and '"mouseenter"' in hover and '"mouseleave"' in hover and "(hover: hover)" in hover
assert "clearTimeout" in hover                                            # a short wait before closing: no flicker
assert "e.detail > 0 && d.hasAttribute(\"open\")" in hover                # a mouse click keeps it open; Enter still toggles
print("ok  the menu opens when the mouse is on the button (a click still works, phones too)")
print("\nALL PART 9 TESTS PASSED")

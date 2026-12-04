"""One Overview page (Dec 2, part 7):  python test_part7.py
A clinic's Overview shows Results, Numbers and Appointments on one page, one section after the other; the Overview menu
items jump to their section (Numbers scrolls down to where the Numbers start). The old addresses lead to the section."""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_nav.py"), encoding="utf-8").read().split("# ── clinic tabs ──")[0]
exec(src)                                   # the sample dashboard of test_nav (boss b: Profound admin)

W = "/dashboard/opendental/welland"
page = b.get(W).get_data(as_text=True)
ids = re.findall(r'<section class="ovsec" id="([a-z]+)"', page)
assert ids == ["results", "numbers", "appointments"], ids                     # all three, in that order, one page
for sid, title in (("results", "Results"), ("numbers", "Numbers"), ("appointments", "Appointments")):
    sec = page.split(f'id="{sid}"')[1].split("</section>")[0]
    assert re.search(r"<h2[^>]*>" + title + "</h2>", sec), sid
assert "Treatment value by month" in page or "No new patients from marketing" in page        # Results content
assert 'name="range"' in page.split('id="numbers"')[1] and "Production" in page.split('id="numbers"')[1]
assert "Where the patients came from" in page.split('id="appointments"')[1]
assert page.count("<h1>") == 1 and page.count('class="tabs"') == 1                         # one header, one tab row
tabs = page.split('class="tabs"')[1].split("</nav>")[0]
menu = tabs.split('class="tabmenu-list')[1].split("</div>")[0]   # (the Overview's own items)
assert re.findall(r'href="([^"]+)"[^>]*>([A-Za-z]+)</a>', menu) == [
    (W + "#results", "Results"), (W + "#numbers", "Numbers"), (W + "#appointments", "Appointments")], menu
assert 'class="tabdrop on' in tabs
css = "".join(x.split("</style>")[0] for x in page.split("<style>")[1:])
assert re.search(r"\.ovsec\{[^}]*scroll-margin-top", css)
assert re.search(r"prefers-reduced-motion:\s*no-preference\)\s*\{\s*html\{scroll-behavior:smooth\}", css)
print("ok  one Overview page: Results, Numbers, Appointments; the menu jumps to each section")

# the sections' own filters stay on this page, at their section, and keep the other section's choice
num = page.split('id="numbers"')[1].split("</section>")[0]
assert re.search(r'<form class="card range" method="get" action="' + W + '#numbers"', num)
apt = page.split('id="appointments"')[1].split("</section>")[0]
assert re.search(r'<form method="get" class="srcf" action="' + W + '#appointments"', apt)
page = b.get(W + "?range=custom&from=2026-11-01&to=2026-11-30&by=week&src=Google").get_data(as_text=True)
apt = page.split('id="appointments"')[1].split("</section>")[0]
for k, v in (("range", "custom"), ("from", "2026-11-01"), ("to", "2026-11-30"), ("by", "week")):
    assert f'<input type="hidden" name="{k}" value="{v}">' in apt, k            # the Numbers choice kept
num = page.split('id="numbers"')[1].split("</section>")[0]
assert '<input type="hidden" name="src" value="Google">' in num                # the Appointments choice kept
print("ok  Numbers' dates and Appointments' sources: each stays on the page at its section, the other's choice kept")

# the old addresses: to the section
r = b.get(W + "/numbers?range=last30")
assert r.status_code == 302 and r.headers["Location"].endswith(W + "?range=last30#numbers"), r.headers.get("Location")
r = b.get(W + "/appointments?src=Google&src=Facebook")
assert r.status_code == 302 and r.headers["Location"].endswith(W + "?src=Google&src=Facebook#appointments")
tok = csrf(b.get(W).get_data(as_text=True))
r = b.post(W + "/appointments/sources", data={"csrf": tok})
assert r.status_code == 302 and r.headers["Location"].endswith(W + "#appointments")
print("ok  the old Numbers / Appointments addresses lead to their section")

# a clinic viewer (no Results): the page opens with Numbers and Appointments only
d, _ = login("desk@welland.ca")
r = d.get(W)
assert r.status_code == 200
page = r.get_data(as_text=True)
assert re.findall(r'<section class="ovsec" id="([a-z]+)"', page) == ["numbers", "appointments"]
assert "Treatment value by month" not in page and "Profound team only" not in page
side = page.split('<nav class="side"')[1].split("<main>")[0]   # (the open clinic's sub-menu is a nav too, Dec 4)
assert f'href="{W}"' in side                                                    # their clinic's link opens it
menu = page.split('class="tabmenu-list')[1].split("</div>")[0]   # (the Overview's own items)
assert re.findall(r">([A-Za-z]+)</a>", menu) == ["Numbers", "Appointments"]
print("ok  a clinic viewer sees Numbers and Appointments on the page (Results stays Profound-only)")

ui = open(os.path.join(HERE, "dashboard", "static", "ui.js"), encoding="utf-8").read()
assert ".tabmenu-list a" in ui                                                  # a tap on an item closes the menu
print("\nALL PART 7 TESTS PASSED")

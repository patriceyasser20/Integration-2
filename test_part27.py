"""A clinic's tabs as sub-sections of the side menu, under the clinic's name, in clinic accounts only (Dec 4, part 27):
python test_part27.py
In a clinic's account (and Profound viewing as a clinic) the clinic opens in the side menu: Overview (with its sections
under it), Online booking, Problems... and the row of tabs above the page is gone; it stays open on every page when
the account has one clinic. Profound's own accounts keep the row of tabs above the page, as before."""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_nav.py"), encoding="utf-8").read().split("# ── clinic tabs ──")[0]
exec(src)                                   # sample dashboard: welland and aroma; boss b (Profound admin)
os.environ["DASHBOARD_CLINIC_ACCESS"] = "1"
W = "/dashboard/opendental/welland"
failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


def parts(page):
    side = page[page.index('<nav class="side"'):page.index("<main>")]
    return side, page[page.index("<main>"):]


print("--- Profound's own account: the row of tabs above the page, as before")
page = b.get(W).get_data(as_text=True)
side, main = parts(page)
check("Profound: one set of tabs, above the page (with its ▾ menu); none in the side menu",
      page.count('class="tabs"') == 1 and 'class="tabs"' in main and 'class="tabs"' not in side and "▾" in main)
check("Profound: the clinic's name is marked, not opened", f'<a class="on" href="{W}">' in side and " open" not in side)
check("Profound: Problems too", 'class="tabs"' not in parts(b.get(W + "/problems").get_data(as_text=True))[0])

print("--- Profound viewing as the clinic: exactly the clinic's account")
with b.session_transaction() as sess:
    sess["view_as"] = {"role": "clinic_admin", "clinic": "welland"}
page = b.get(W).get_data(as_text=True)
side, main = parts(page)
check("one set of clinic tabs, in the side menu; no tab row above the page",
      page.count('class="tabs"') == 1 and 'class="tabs"' in side and 'class="tabs"' not in main)
between = side.split(f'href="{W}"')[1].split('class="tabs"')[0]
check("... right under the clinic's name", "<a " not in between and "Welland" in between)
check("the clinic's name shows it's open (and is still its link)", f'<a class="on open" href="{W}">' in side)
sub = side.split('class="tabs"')[1].split("</nav>")[0]
tabs = re.findall(r'data-tab="([a-z]+)"', sub)
check("its sections, in the tabs' order: Overview first, then Online booking / Problems (what the clinic may see)",
      tabs[:1] == ["overview"] and tabs == [t for t in ("overview", "booking", "setup", "problems") if t in tabs]
      and "setup" not in tabs)
check("Overview's own sections under it: Numbers, Appointments (no Results: Profound only)",
      re.findall(r'href="([^"]+)">([A-Za-z]+)</a>', sub.split('class="tabmenu-list')[1].split("</div>")[0]) == [
          (W + "#numbers", "Numbers"), (W + "#appointments", "Appointments")])
check("... always shown there: no ▾, no pop-up menu roles", "▾" not in sub and "aria-haspopup" not in sub
      and 'role="menu' not in sub)
check("the page you're on is marked", 'class="tabdrop on' in sub and re.search(r'class="tabhead"[^>]*aria-current="page"', sub))
check("the page keeps its header", re.search(r"<h1>[^<]*</h1>", main) is not None)
side, _m = parts(b.get(W + "/problems").get_data(as_text=True))
check("Problems: its sub-section is the one marked", re.search(r'data-tab="problems" class="on"', side) is not None
      and 'class="tabdrop on' not in side)
page = b.get("/dashboard/password").get_data(as_text=True)
side, _m = parts(page)
check("its one clinic stays open on other pages, not marked as the page",
      'class="tabs"' in side and f'<a class="open" href="{W}">' in side and 'class="on"' not in side.split('class="tabs"')[1])
with b.session_transaction() as sess:
    sess.pop("view_as", None)

print("--- a clinic's own account")
d, _ = login("desk@welland.ca")
page = d.get(W).get_data(as_text=True)
side, main = parts(page)
check("the clinic's tabs in the side menu under its name; none above the page",
      'class="tabs"' in side and 'class="tabs"' not in main and f'<a class="on open" href="{W}">' in side)
page = d.get("/dashboard/password").get_data(as_text=True)
side, _m = parts(page)
check("... and on its other pages", 'class="tabs"' in side and f'<a class="open" href="{W}">' in side)

# where the side menu doesn't list the clinic: the row above the page, as before
from flask import render_template  # noqa: E402
with app.test_request_context(W):
    c = {"id": "welland", "name": "Welland", "system": "Open Dental", "system_key": "opendental"}
    kw = dict(c=c, tab="overview", can=lambda s: True, added_here=lambda cid: False, move_pending=lambda cid: False,
              systems=clinics.SYSTEMS, user={"role": "profound_admin", "email": "x@y"})
    alone = render_template("clinic_tabs.html", nav={}, side_open=set(), **kw)
    listed = render_template("clinic_tabs.html", nav={"opendental": [c]}, side_open={"welland"}, **kw)
check("not in the side menu: the tab row above the page (with its ▾ menu)", 'class="tabs"' in alone and "▾" in alone)
check("in the side menu: no row above the page", 'class="tabs"' not in listed and "<h1>Welland</h1>" in listed)

ui = open(os.path.join(HERE, "dashboard", "static", "ui.js"), encoding="utf-8").read()
check("touch screens: the first-tap menu is only the row above the page's", 'querySelectorAll("main .tabdrop")' in ui)
check("a click on Results / Numbers / Appointments in the side menu doesn't hide them",
      'item.closest("nav.side")' in ui)
css = "".join(x.split("</style>")[0] for x in page.split("<style>")[1:])
check("the side menu's Overview sections are always shown (no pop-up)",
      re.search(r"nav\.side \.tabmenu-list\{[^}]*display:block", css) is not None
      and re.search(r"nav\.side \.tabmenu-list\{[^}]*position:static", css) is not None)

if failed:
    print(f"{failed} failed")
    sys.exit(1)
print("\nALL PART 27 TESTS PASSED")

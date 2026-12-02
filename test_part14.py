"""The booking form's new look (Dec 2, part 14):  python test_part14.py
A band in the clinic's colour at the top with the logo in a white badge on its edge (it stays put while the form
scrolls under it, on the form's own page / in the iframe); the clinic's name, address (map link), Call and Email
centred under it; steps 1-2-3 with a filling line; the chosen service as one row with Change; day tiles with a dot
on days that have times and a highlight that slides to the picked day; the day's times cascading in; a bar at the
bottom with the chosen time and Continue. No help box at the bottom any more, no outside font."""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
w = open(os.path.join(HERE, "scheduler_widget.js"), encoding="utf-8").read()

# ── the top ──
assert "fonts.googleapis" not in w and "@import" not in w                 # no outside font: opens faster
assert '<div class="band"><div class="badge">' in w                        # the band and the logo badge
assert "cl.logo ? '<img src=\"' + esc(cl.logo)" in w                       # the logo (or the name) in the badge
top = w.split('<header class="clinic">')[1].split("</header>")[0]
assert "esc(cl.name" in top and "esc(cl.address)" in top and "encodeURIComponent(cl.address)" in top
assert "'tel:' + esc(cl.phone.replace(" in top and "'mailto:' + esc(cl.email)" in top
assert '<div class="help">' not in w and "please contact us." not in w     # the box at the bottom is gone
css = w[w.index("function css(main)"):w.index("function onlyType()")]
assert re.search(r"\.band\{[^}]*background:var\(--main\)", css)
assert re.search(r"\.stand \.band\{[^}]*position:sticky;top:0", css)       # fixed only on its own page / iframe
assert re.search(r"\.stand \.bar\{[^}]*position:sticky;bottom:0", css)
assert 'host.hasAttribute("data-standalone")' in w
assert re.search(r"\.clinic\{[^}]*text-align:center", css)
print("ok  top: the band in the clinic's colour, the logo badge on its edge, the clinic's details centred under it")

# ── steps, service, days, times, bottom bar ──
assert '["Appointment", "Your details", "Confirm"]' in w
assert 'class="svc"' in w and 'data-act="chg"' in w                         # the chosen service, with Change
assert "<small>' + DAYS[d.getDay()] + '</small><b>' + d.getDate() + '</b><i></i>" in w   # day tile with its dot
assert '<span class="pill" aria-hidden="true"></span>' in w and "S.pillFrom" in w      # the sliding highlight
assert 'S.pillFrom = pillBox(); S.date = b.getAttribute("data-day")' in w      # it slides FROM the day picked before
assert "@keyframes rise" in css and "animation-delay:calc(var(--i) * 22ms)" in css   # times cascade in
assert "S.anim = true" in w and "S.anim = false" in w                     # only when the day changes
assert re.search(r"prefers-reduced-motion:reduce\)\{[^}]*animation:none", css)
assert '<div class="bar">' in w and "Your appointment" in w and ">Continue" in w
for act in ('data-act="next0"', 'data-act="back1"', 'data-act="back2"', 'data-act="book"', 'data-act="backrev"', 'data-act="addp"'):
    assert act in w, act                                                     # every button kept
print("ok  steps 1-2-3, the service row with Change, day tiles with dots, the sliding highlight, times cascading in, "
      "the bottom bar")

# ── the form's own page: grey around the form, marked standalone; the iframe fills the screen ──
sch = open(os.path.join(HERE, "scheduler.py"), encoding="utf-8").read()
page = sch[sch.index("def scheduler_page"):sch.index("@bp.get(\"/scheduler/availability\")")]
assert "data-standalone" in page and "#eef1f5" in page
from dashboard import booking_forms  # noqa: E402
code = booking_forms.embed("https://x.ca", "c1", "kids")["code"]
assert code == ('<iframe src="https://x.ca/c/c1/scheduler?form=kids" title="Book an appointment" '
                'style="width:100%;height:100vh;border:0" loading="lazy"></iframe>'), code
print("ok  the form's own page: standalone (band and bar stay put), grey around; the iframe is the screen's height")
print("\nALL PART 14 TESTS PASSED")

"""The online booking form's appointment-type boxes: centred, and sized to how many there are (2 sit in the middle,
3 make one row, more wrap onto centred rows; 2 per row on a phone). One type only: that page is skipped.
    python test_widget_layout.py"""
import os
import re

src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "scheduler_widget.js"), encoding="utf-8").read()
types = re.search(r"\.types\{([^}]*)\}", src).group(1)
assert "display:flex" in types and "flex-wrap:wrap" in types and "justify-content:center" in types, types
assert "grid-template-columns" not in types, "a fixed grid leaves 2 boxes stuck on the left"
ty = re.search(r"\.ty\{([^}]*)\}", src).group(1)
assert "flex:0 1 calc((100% - 36px) / 3)" in ty, ty                       # 3 per row on a computer, never stretched
phone = src.split("@media(max-width:640px){", 1)[1]
assert ".types{gap:12px}" in phone and ".ty{flex-basis:calc((100% - 12px) / 2)" in phone, phone[:300]
assert "function onlyType()" in src and "S.type = onlyType();" in src   # one type: straight to its times
print("ok  booking form: type boxes centred and sized to their number; one type skips the page")

# the calendar (option B): week header, bookable days marked, Next available, month view instead of the week,
# times grouped; every type's times pre-loaded when the form opens
for piece in ('function rangeLabel(', 'class="wkh"', '" ok" : " no"', 'data-act="nexta"', 'Next available',
              '"Week view" : "Month view"', "monthGrid(today);   // the month REPLACES the week strip", '"Morning"', '"Afternoon"', '"Evening"',
              'function preload()', 'S.cfg = c; track(c.clinic || {}); preload(); render();', 'if (S.list.length || !PRE[id])'):
    assert piece in src, piece
assert 'data-act="month" aria-label=' not in src, "the old round month button is gone"
print("ok  booking form: clearer week calendar, Next available, month view, times by part of day; times pre-loaded")
print("\nALL WIDGET LAYOUT TESTS PASSED")

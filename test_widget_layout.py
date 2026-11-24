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
print("\nALL WIDGET LAYOUT TESTS PASSED")

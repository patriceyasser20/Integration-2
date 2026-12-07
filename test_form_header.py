"""The booking form's header (Dec 7): a thinner band in the clinic's colour, and the logo in a round white badge,
the whole logo visible (object-fit: contain), on a phone too.  python test_form_header.py"""
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
w = open(os.path.join(HERE, "scheduler_widget.js"), encoding="utf-8").read()
failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


def rule(sel, css):
    m = re.search(r'(?:^|[}"])' + re.escape(sel) + r"\{([^}]*)\}", css)
    return m.group(1) if m else ""


desk, phone = w.split("@media(max-width:640px)")[0], w.split("@media(max-width:640px)")[1].split('"\n')[0]
px = lambda s, prop: int(re.search(prop + r":(\d+)px", s).group(1)) if re.search(prop + r":(\d+)px", s) else None
check("the band is thinner: 34px (was 58), 30px on a phone (was 50)",
      px(rule(".band", desk), "height") == 34 and px(rule(".band", phone), "height") == 30)
b = rule(".badge", desk)
check("the logo badge is a circle (same width and height, round)", "border-radius:50%" in b
      and px(b, "width") and px(b, "width") == px(b, "height"))
img = rule(".badge img", desk)
check("the logo fills the circle without being cut (object-fit: contain)", "object-fit:contain" in img
      and "width:100%" in img and "height:100%" in img)
bp = rule(".badge", phone)
check("on a phone: a smaller circle", px(bp, "width") and px(bp, "width") == px(bp, "height") and px(bp, "width") < px(b, "width"))
top, size, pad = px(b, "top"), px(b, "width"), px(rule(".clinic", desk), "padding")
check("the clinic's name starts below the circle", pad is not None and top + size < 34 + pad)
print("\nall passed" if not failed else f"\n{failed} FAILED")
sys.exit(1 if failed else 0)

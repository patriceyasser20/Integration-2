"""Opening hours: a × next to every Exclude empties it in one click (Dec 6: Aroma's Saturday had 2:00 AM - 12:00 PM
excluded and it couldn't easily be removed). Every day, Open Dental schedule days too (their lunch break is kept on
purpose, Dec 2); the clinic's hours and a booking form's own hours. Saving it empty removes that exclude and keeps
the others.  python test_exclude_clear.py"""
import json
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_part8.py"), encoding="utf-8").read()
exec(src.split('print("ok  Opening hours: every day')[0])     # an OD clinic, Saturday on the Open Dental schedule
failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


check("the clinic's hours: a × next to each day's Exclude, Saturday (Open Dental schedule) too",
      len(re.findall(r'<span class="exh">.*?data-exclear', hrs, re.S)) == 7
      and re.search(r'name="ex_to_5"[^>]*>\s*<button type="button" class="ghost exclear" data-exclear aria-label="Clear '
                    r'Saturday.s excluded hours"', sat) is not None)
own = a.get(base + "/forms/new").get_data(as_text=True).split('id="ownhours"')[1].split("</table>")[0]
check("a booking form's own hours: a × too", own.count("data-exclear") == 7)
js = open(os.path.join(HERE, "dashboard", "static", "ui.js"), encoding="utf-8").read()
check("ui.js: × empties both times of that Exclude", "data-exclear" in js)
if shutil.which("node"):
    handler = js[js.index("// Opening hours (Dec 6)"):]           # the × handler, as the page runs it
    run = r"""
var handlers = [];
var document = {addEventListener: function(t, f){ if (t === "click") handlers.push(f); }};
function inp(v){ return {value: v, focus: function(){}}; }
var a1 = inp("02:00"), b1 = inp("12:00"), other = inp("12:00");
var box = {querySelectorAll: function(s){ return s === "input[type=time]" ? [a1, b1] : []; }};
var btn = {closest: function(s){ return s === "[data-exclear]" ? btn : (s === ".exh" ? box : null); }};
""" + handler + r"""
handlers.forEach(function(f){ f({target: btn}); });
handlers.forEach(function(f){ f({target: {closest: function(){ return null; }}}); });   // a click elsewhere: nothing
console.log(JSON.stringify([a1.value, b1.value, other.value]));
"""
    r = subprocess.run(["node", "-e", run], capture_output=True, text=True)
    out = (r.stdout.strip().splitlines() or [""])[-1]
    check("clicking × empties both times (the other days untouched)", out == '["","","12:00"]')
print("--- saving it empty")
from dashboard import booking as bk  # noqa: E402
cur = {"hours": [{"ex": None, "ex_more": []} for _ in range(7)], "od_days": [5]}
cur["hours"][5] = {"ex": ["02:00", "12:00"], "ex_more": []}
cur["hours"][1] = {"ex": ["12:00", "13:00"], "ex_more": []}
form = {f"ex_from_{d}": "" for d in range(7)} | {f"ex_to_{d}": "" for d in range(7)}
form.update(ex_from_1="12:00", ex_to_1="13:00")       # Tuesday's lunch left as it was; Saturday's emptied with ×
out = bk._breaks(form, cur, {"1": [["09:00", "17:00"]]})
check("saved empty: Saturday's exclude gone, Tuesday's lunch kept", "5" not in out and out.get("1") == [["12:00", "13:00"]])

if failed:
    print(f"{failed} failed")
    sys.exit(1)
print("\nALL EXCLUDE-CLEAR TESTS PASSED")

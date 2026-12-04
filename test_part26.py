"""The Numbers for a clinic's own account: no marketing investment either (Dec 4, part 26):  python test_part26.py
Clinic accounts (and Profound viewing as a clinic) see Production, the marketing's treatment value and new patients;
no "Marketing investment" box, no Investment column (nor the ROI: part 24). Profound sees it all. Both kinds of
Numbers: a synced clinic's (numbers.html) and a booking-only clinic's (numbers_ghl.html)."""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_nav.py"), encoding="utf-8").read().split("# ── clinic tabs ──")[0]
exec(src)                                   # the sample dashboard of test_nav (boss b: Profound admin)
os.environ["DASHBOARD_CLINIC_ACCESS"] = "1"
W = "/dashboard/opendental/welland"


def numbers(page):
    return page[page.index('id="numbers"'):page.index('id="appointments"')]


def heads(sec):
    return re.findall(r'<th class="n">([^<]+)</th>', sec.split("</tr>")[0])


def same_cells(sec):
    rows = re.findall(r"<tr>(.*?)</tr>", sec, re.S)
    return len({len(re.findall(r"<t[dh][ >]", r)) for r in rows}) == 1


boss = numbers(b.get(W).get_data(as_text=True))
assert "Marketing investment" in boss and heads(boss)[-2:] == ["Investment", "ROI"], heads(boss)
print("ok  Profound: the investment box and column")

desk, _ = login("desk@welland.ca")
for who, cl in (("a clinic account", desk), ("Profound viewing as the clinic", None)):
    if cl is None:
        cl = b
        with cl.session_transaction() as sess:
            sess["view_as"] = {"role": "clinic_admin", "clinic": "welland"}
    sec = numbers(cl.get(W).get_data(as_text=True))
    assert "Marketing investment" not in sec and 'id="investment"' not in sec and "Investment" not in sec, who
    assert all(k in sec for k in ("Production", "From our marketing", "New patients from marketing")), who
    assert heads(sec)[-1] == "Treatment value from marketing", (who, heads(sec))
    assert same_cells(sec), (who, "every row the same number of cells")
    print(f"ok  {who}: no marketing investment (box and column), the rest as before")
with b.session_transaction() as sess:
    sess.pop("view_as", None)

# a booking-only clinic's Numbers (from its GHL): the same template rule
from flask import render_template_string  # noqa: E402
tpl = open(os.path.join(HERE, "dashboard", "templates", "numbers_ghl.html"), encoding="utf-8").read()
row = {"label": "Nov 2026", "production": 450.0, "procedures": 1, "booked": 1, "showed": 1, "won": 1, "marketing": 450.0}
n = dict(row, rows=[row], group="month", **{"from": "2026-11-01", "to": "2026-11-30"})
for role, shown in (("profound_admin", True), ("clinic_admin", False), ("clinic_staff", False)):
    with app.test_request_context():
        html = render_template_string(tpl, n=n, user={"role": role}, c={"system_key": "ghl_only", "id": "bk1"},
                                      keep_src=[], ranges=[], groups=[], choice="all")
    assert ("Marketing investment" in html) == shown and ("Investment</th>" in html) == shown, role
    assert same_cells(html), role
    print(f"ok  booking-only, {role}: {'with' if shown else 'no'} marketing investment")
print("\nALL PART 26 TESTS PASSED")

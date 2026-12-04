"""The Numbers section for a clinic's own account: everything but the ROI (Dec 4, part 24):  python test_part24.py
Clinic accounts (and Profound viewing as a clinic) see Production, the marketing's treatment value, new patients and
the investment, but no "Return on investment" box and no ROI column. Profound sees it all."""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_nav.py"), encoding="utf-8").read().split("# ── clinic tabs ──")[0]
exec(src)                                   # the sample dashboard of test_nav (boss b: Profound admin; d: Welland's viewer)
os.environ["DASHBOARD_CLINIC_ACCESS"] = "1"
W = "/dashboard/opendental/welland"


def numbers(page):
    return page[page.index('id="numbers"'):page.index('id="appointments"')]


def heads(sec):
    return re.findall(r'<th class="n">([^<]+)</th>', sec.split("</tr>")[0])


boss = numbers(b.get(W).get_data(as_text=True))
assert "Return on investment" in boss and heads(boss)[-2:] == ["Investment", "ROI"], heads(boss)
print("ok  Profound: the ROI box and column")

desk, _ = login("desk@welland.ca")
for who, cl in (("a clinic account", desk), ("Profound viewing as the clinic", None)):
    if cl is None:
        cl = b
        with cl.session_transaction() as sess:
            sess["view_as"] = {"role": "clinic_admin", "clinic": "welland"}
    sec = numbers(cl.get(W).get_data(as_text=True))
    assert "Return on investment" not in sec and 'id="roi"' not in sec and "ROI" not in sec, who
    assert all(k in sec for k in ("Production", "From our marketing", "New patients from marketing",
                                  "Marketing investment")), who
    assert heads(sec)[-1] == "Investment", (who, heads(sec))
    rows = re.findall(r"<tr>(.*?)</tr>", sec, re.S)
    assert len({len(re.findall(r"<t[dh][ >]", r)) for r in rows}) == 1, (who, "every row the same number of cells")
    print(f"ok  {who}: the Numbers without the ROI (box and column), the rest as before")
with b.session_transaction() as sess:
    sess.pop("view_as", None)
print("\nALL PART 24 TESTS PASSED")

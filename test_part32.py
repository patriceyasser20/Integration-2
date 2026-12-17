"""Booking alert emails: one email per box, "+ Add email" for another, × to remove one (Dec 4, part 32):
python test_part32.py
Both on the Booking alerts card (each calendar) and in "Create new calendar in GHL". Empty boxes are ignored; at most
10 emails (the Add button goes once there are 10); several emails typed in one box (the old way) still work."""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_part19.py"), encoding="utf-8").read()
exec(src.split('print("--- Profound sees everything")')[0])   # bk100001: form "emergency" on CAL-EM, clinic access open
from werkzeug.datastructures import MultiDict  # noqa: E402

applied = []
calendars.set_booking_alerts = lambda cid, cal, emails, patient=None: applied.append((cal, emails, patient))
SAVE = "/dashboard/ghl_only/bk100001/booking/alerts"


def card(pg):
    return pg[pg.index('id="alerts"'):].split("</section>")[0]


def fcard():   # (Dec 17) each calendar's emails are on the form's page now ("Booking emails")
    pg = a.get(base + "/forms/emergency").get_data(as_text=True)
    return pg[pg.index('id="femails"'):].split("</section>")[0]


def boxes(html, name):
    return re.findall(rf'<input type="text"[^>]*name="{re.escape(name)}"[^>]*value="([^"]*)"', html)


def post(path, pairs):
    return a.post(path, data=MultiDict([("csrf", csrf_of(a.get(base)))] + list(BASE_FORM.items()) + pairs))


print("--- the card")
c0 = fcard()
check("nothing saved: one empty box, and '+ Add email'", boxes(c0, "fcc_CAL-EM") == [""] and "+ Add email" in c0)
r = post(SAVE, [("alerts_CAL-EM", "Front@Clinic.com"), ("alerts_CAL-EM", ""), ("alerts_CAL-EM", "dr@clinic.com"),
                ("patient_CAL-EM", "1")])
check("several boxes saved as a list (empty ones ignored)", r.status_code == 302
      and applied == [("CAL-EM", ["front@clinic.com", "dr@clinic.com"], True)])
c1 = fcard()
check("shown one email per box", boxes(c1, "fcc_CAL-EM") == ["front@clinic.com", "dr@clinic.com"])
rows = [x for x in re.findall(r'<div class="mailrow">(.*?)</div>', c1, re.S) if 'name="fcc_CAL-EM"' in x]
check("each box with its own × (Remove this email)", len(rows) == 2 and all(
    'aria-label="Remove this email"' in x and 'type="button"' in x for x in rows))
check("the Add button doesn't send the page", re.search(r'<button type="button"[^>]*data-addmail[^>]*>\+ Add email</button>',
                                                        c1) is not None)
applied.clear()
r = post(SAVE, [("alerts_CAL-EM", "ok@clinic.com"), ("alerts_CAL-EM", "not-an-email"), ("patient_CAL-EM", "1")])
check("a wrong one: refused, named on the page (Dec 17: the boxes are on the form's page)", r.status_code == 200
      and not applied and "not-an-email" in r.get_data(as_text=True))
r = post(SAVE, [("alerts_CAL-EM", "a@clinic.com, b@clinic.com"), ("patient_CAL-EM", "1")])
check("several in one box (the old way) still work", applied[-1][1] == ["a@clinic.com", "b@clinic.com"])
ten = [f"u{i}@clinic.com" for i in range(10)]
post(SAVE, [("alerts_CAL-EM", x) for x in ten] + [("patient_CAL-EM", "1")])
c3 = fcard()
check("10 emails: 10 boxes, no Add button (the most there can be)", boxes(c3, "fcc_CAL-EM") == ten
      and re.search(r"<button[^>]*data-addmail[^>]*hidden", c3) is not None)

print("--- Create new calendar in GHL")
path = base + "/forms/new"
nc = re.search(r'<details class="newcal"[^>]*>(.*?)</details>', a.get(path).get_data(as_text=True), re.S).group(1)
check("the panel: one empty box and '+ Add email'", boxes(nc, "new_cal_alerts") == [""] and "+ Add email" in nc)
applied.clear()
made.clear()
pairs = [("csrf", csrf_of(a.get(path))), ("action", "new_calendar"), ("new_cal_name", "Hygiene"), ("new_cal_user", "U-2"),
         ("title", "X"), ("new_cal_alerts", "front@clinic.com"), ("new_cal_alerts", "dr@clinic.com")]
r = a.post(path, data=MultiDict(pairs))
check("made, its alerts to both emails", made == [("Hygiene", "U-2")]
      and applied == [("CAL-NEW", ["front@clinic.com", "dr@clinic.com"], True)])
made.clear()
pairs = [p for p in pairs if p[0] != "new_cal_alerts"] + [("new_cal_alerts", "x@clinic.com"), ("new_cal_alerts", "nope")]
pairs[0] = ("csrf", csrf_of(a.get(path)))
r = a.post(path, data=MultiDict(pairs))
nc = re.search(r'<details class="newcal"[^>]*>(.*?)</details>', r.get_data(as_text=True), re.S).group(1)
check("a wrong one: nothing made, each typed email kept in its own box", not made
      and boxes(nc, "new_cal_alerts") == ["x@clinic.com", "nope"])

if failed:
    print(f"{failed} failed")
    sys.exit(1)
print("\nALL PART 32 TESTS PASSED")

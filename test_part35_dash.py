"""Part 35 on the Booking alerts card (Dec 4):  python test_part35_dash.py
Each calendar gets a BCC list (one email per box, + Add email), saved by "Save booking alerts" or the page's Save
(CFG_GHL_BOOKING_BCC): the server sends those addresses a hidden copy of each booking (booking_bcc.py), so nothing
is set in GHL for it."""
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


def boxes(html, name):
    return re.findall(rf'<input type="text"[^>]*name="{re.escape(name)}"[^>]*value="([^"]*)"', html)


def fcard():   # (Dec 17) each calendar's emails are on the form's page now ("Booking emails")
    pg = a.get(base + "/forms/emergency").get_data(as_text=True)
    return pg[pg.index('id="femails"'):].split("</section>")[0]


def bcc():
    return json.loads(st().get("CFG_GHL_BOOKING_BCC") or "{}")


def post(path, pairs):
    return a.post(path, data=MultiDict([("csrf", csrf_of(a.get(base)))] + list(BASE_FORM.items()) + pairs))


c0 = fcard()
check("each calendar: a BCC list (one empty box, + Add email), said to be a hidden copy",
      boxes(c0, "fbcc_CAL-EM") == [""] and "BCC" in c0 and "hidden copy" in c0)
r = post(SAVE, [("alerts_CAL-EM", ""), ("patient_CAL-EM", "1"), ("bcc_CAL-EM", "Lina@Profound.test"),
                ("bcc_CAL-EM", ""), ("bcc_CAL-EM", "fadi@profound.test")])
check("Save booking alerts: the BCC list kept (empty boxes ignored); GHL gets only its own alert, never the BCC",
      r.status_code == 302 and bcc() == {"CAL-EM": ["lina@profound.test", "fadi@profound.test"]}
      and applied == [("CAL-EM", [], True)])
c1 = fcard()
check("shown one per box", boxes(c1, "fbcc_CAL-EM") == ["lina@profound.test", "fadi@profound.test"])
applied.clear()
r = post(base, [("alerts_CAL-EM", ""), ("patient_CAL-EM", "1"), ("bcc_CAL-EM", "lina@profound.test")])
check("the page's Save (or Enter): BCC changed, kept; nothing set in GHL (its alert didn't change)",
      r.status_code == 200 and bcc() == {"CAL-EM": ["lina@profound.test"]} and applied == [])
before = dict(st())
r = post(base, [("alerts_CAL-EM", ""), ("patient_CAL-EM", "1"), ("bcc_CAL-EM", "lina@profound")])
check("a wrong BCC email: refused (named), nothing saved",
      r.status_code == 200 and dict(st()) == before and "lina@profound" in r.get_data(as_text=True))
r = post(SAVE, [("alerts_CAL-EM", ""), ("patient_CAL-EM", "1"), ("bcc_CAL-EM", "")])
check("emptied: no BCC for that calendar", r.status_code == 302 and bcc() == {"CAL-EM": []})
ca = login("admin@clinic.com")
check("not on a clinic account's page", 'name="bcc_CAL-EM"' not in ca.get(base).get_data(as_text=True))
r = ca.post(base, data=dict(BASE_FORM, csrf=csrf_of(ca.get(base)), **{"bcc_CAL-EM": "x@clinic.com"}))
check("... and never saved from one", bcc() == {"CAL-EM": []})

if failed:
    print(f"{failed} failed")
    sys.exit(1)
print("\nALL PART 35 (DASHBOARD) TESTS PASSED")

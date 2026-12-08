"""The Overview of a booking-only clinic on the dashboard (Dec 4):  python test_ghl_overview_page.py
Results (Profound only), Numbers (ROI Profound only) and Appointments, counted from the clinic's GHL; read again in
the background when the page opens and the last read is over an hour old, or with "Update from GHL"."""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_part19.py"), encoding="utf-8").read()
exec(src.split('print("--- Profound sees everything")')[0])   # bk100001: form "emergency" on CAL-EM, clinic access open
from dashboard import ghl_overview  # noqa: E402

OV = "/dashboard/ghl_only/bk100001"
clinic_registry.update_settings("bk100001", {"CFG_GHL_PIPELINE_ID": "PIPE-B", "CFG_INTEGRATION_START": "2026-11-01"})
SNAP = {"contacts": {"c1": {"made": "2026-11-02", "src": "Google Ads"}, "c2": {"made": "2026-11-10", "src": "Facebook"}},
        "events": [{"id": "e1", "contact": "c1", "day": "2026-11-05", "booked": "2026-11-03", "status": "showed",
                    "cal": "CAL-EM"},
                   {"id": "e2", "contact": "c2", "day": "2026-11-12", "booked": "2026-11-11", "status": "noshow",
                    "cal": "CAL-EM"}],
        "opps": [{"id": "o1", "contact": "c1", "status": "won", "value": 450.0, "made": "2026-11-02",
                  "changed": "2026-11-06"}]}
reads = []


def fake_fetch(cid, location, calendars, pipeline, start, ghl_get, today=None):
    reads.append((cid, location, list(calendars), pipeline, start))
    return json.loads(json.dumps(SNAP))


ghl_overview.FETCH = fake_fetch
real_refresh = ghl_overview.refresh
ghl_overview.refresh = lambda *a, **k: real_refresh(*a, **dict(k, wait=True))   # no thread in the test


def sections(page):
    return re.findall(r'<section class="ovsec" id="(\w+)"', page)


print("--- Profound")
r = a.get(OV)
pg = r.get_data(as_text=True)
check("the Overview opens for a booking-only clinic (before: not found)", r.status_code == 200
      and sections(pg) == ["results", "numbers", "appointments"])
check("never read: read now from its GHL (its location, the forms' calendars, its pipeline, its start)",
      reads == [("bk100001", "LOC-B", ["CAL-EM"], "PIPE-B", "2026-11-01")])
pg = a.get(OV).get_data(as_text=True)
check("read less than an hour ago: not again", len(reads) == 1)
check("the page says when it was read, with 'Update from GHL'", "Read from the clinic's GHL" in pg
      and "Update from GHL" in pg)
res = pg[pg.index('id="results"'):pg.index('id="numbers"')]
check("Results from GHL: booked / showed / won, the Won cards' value", all(x in res for x in (
    "New patients: booked", "Showed", "Won", "Treatment value")) and "C$450" in res and "Profound team only" in res)
num = pg[pg.index('id="numbers"'):pg.index('id="appointments"')]
check("Numbers from GHL: production (Won cards), visits showed, booked/showed/won, the ROI (Profound)",
      "Visits showed" in num and "Return on investment" in num and ">ROI<" in num and "C$450" in num)
apt = pg[pg.index('id="appointments"'):]
check("Appointments from GHL: came in / no-shows, by source; no separate sources button",
      "Came in" in apt and "Google ads" in apt and "Read the sources from GHL again" not in apt)
check("... in GHL's words, not the sync's (no practice system here)", "practice system" not in apt and "synced" not in apt
      and "marked Showed in GHL" in apt and "marked No-show in GHL" in apt)
tiles = re.findall(r'<div class="k">([^<]+)</div>', res)
check("Results: the treatment value is the second tile (the highlighted one, as for other clinics)",
      tiles[:2] == ["New patients: booked", "Treatment value"])
tabs = pg[pg.index('<nav class="tabs"'):pg.index("</nav>", pg.index('<nav class="tabs"'))]
check("an Overview menu in the tabs (Results, Numbers, Appointments), then Setup (Online booking is in it, Dec 7)",
      "Overview" in tabs and all(f"#{x}" in tabs for x in ("results", "numbers", "appointments"))
      and tabs.index("Overview") < tabs.index(">Setup ") and ">Online booking<" not in tabs)
r = a.post(OV + "/overview/ghl", data={"csrf": csrf_of(a.get(OV))})
check("'Update from GHL': read again", r.status_code == 302 and len(reads) == 2)
check("contacts still not for a booking-only clinic", a.get(OV + "/contacts").status_code == 404)

print("--- the clinic's own account")
ca = login("admin@clinic.com")
pg = ca.get(OV).get_data(as_text=True)
check("Numbers and Appointments, not Results; no ROI", sections(pg) == ["numbers", "appointments"]
      and "Return on investment" not in pg and ">ROI<" not in pg)
tabs = pg[pg.index('<nav class="tabs"'):pg.index("</nav>", pg.index('<nav class="tabs"'))]
check("its Overview menu: Numbers and Appointments", "#numbers" in tabs and "#results" not in tabs)

print("--- Profound viewing as the clinic")
ghl_overview.save("bk100001", dict(ghl_overview.load("bk100001"), at="2000-01-01 00:00"))   # an old read
with a.session_transaction() as sess:
    sess["view_as"] = {"role": "clinic_admin", "clinic": "bk100001"}
n = len(reads)
pg = a.get(OV).get_data(as_text=True)
check("a preview never starts a read (even an old one)", len(reads) == n and sections(pg) == ["numbers", "appointments"])
r = a.post(OV + "/overview/ghl", data={"csrf": csrf_of(a.get(OV))})
check("... nor with the button", len(reads) == n)
with a.session_transaction() as sess:
    sess.pop("view_as", None)

if failed:
    print(f"{failed} failed")
    sys.exit(1)
print("\nALL GHL OVERVIEW PAGE TESTS PASSED")

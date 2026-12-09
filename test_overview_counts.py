"""The Overview's numbers say exactly what they count (Dec 6):  python test_overview_counts.py
Mississauga showed 1,308 "Contacts" while it has ~3,600 patients in GHL: the count left out the one-time Oryx contacts
import (oryx_contacts_done.json). "From marketing" was every win ever (316) while Results says 130 (since the
integration started). Now:
  Patients in GHL      every patient with a GHL contact, once (the sync's links, appointments, the contacts import,
                       the contacts scan): the same count as the clinic's Contacts screen
  New from marketing   the same number as Results (since the integration started)
  Existing patients    patients in GHL who aren't marketing wins
  Open leads / Appointments synced   as before, with clearer labels
and the totals leave out booking-only clinics (their rows show "-")."""
import json
import os
import re
import sys
import tempfile
from datetime import date

ROOT = tempfile.mkdtemp()
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ.update(DATA_ROOT=ROOT, DASHBOARD_DIR=os.path.join(ROOT, "dashboard"), DASHBOARD_SECRET_KEY="x" * 64,
                  DASHBOARD_INSECURE_COOKIES="1", DASHBOARD_CLINICS="mississauga")
from dashboard import clinics  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


def write(cid, name, data):
    os.makedirs(os.path.join(ROOT, cid), exist_ok=True)
    with open(os.path.join(ROOT, cid, name), "w") as f:
        json.dump(data, f)


write("mississauga", "contact_map.json", {
    "C1": {"status": "new", "pat_num": 1, "since": "2026-09-03"},        # a win before the integration started
    "C2": {"status": "new", "pat_num": 2, "since": "2026-10-20"},        # a win since
    "C3": {"status": "existing", "pat_num": 3},
    "C4": {"status": "lead", "pat_num": None},                           # a lead: not a patient (yet)
    "C6": {"pat_num": 6},                                                # linked, no status (the import's contact)
})
write("mississauga", "apt_map.json", {
    "10": {"contact_id": "C2", "pat_num": 2, "datetime": "2026-10-25 09:00:00"},
    "11": {"contact_id": "C7", "pat_num": 7, "datetime": "2026-10-26 09:00:00"},   # a patient only the appointment links
    "12": {"contact_id": "C2", "pat_num": 2, "datetime": "2026-10-27 09:00:00", "cancelled": True},
})
write("mississauga", "oryx_contacts_done.json", {"3": "C3", "8": "C8", "9": "C8", "10": "created", "11": None})
# 8 and 9 share one contact (a family): 2 patients. "created" counts; None (not made) doesn't.

o = clinics.overview("mississauga", start="2026-10-01")
check("Patients in GHL: every patient once, from the sync, its appointments and the contacts import "
      "(1, 2, 3, 6, 7, 8, 9, 10)", o["contacts"] == 8)
r = clinics.results("mississauga", "fees", today=date(2026, 12, 6), start="2026-10-01")
check("New from marketing: the same number as Results (since the integration started)",
      o["new"] == r["total_wins"] == 1)
check("Existing patients: patients in GHL who aren't marketing wins (8 - 2 wins ever)", o["existing"] == 6)
check("Appointments synced: not cancelled", o["appointments"] == 2)
o2 = clinics.overview("mississauga")
check("no start date set: every win (as Results without the setting)", o2["new"] == 2)

print("--- the page")
from dashboard import create_app, store  # noqa: E402
pw = store.add_user("boss@profoundmarketing.com", "profound_admin")
app = create_app()
cl = app.test_client()


def csrf_of(resp):
    m = re.search(r'name="csrf" value="([^"]+)"', resp.get_data(as_text=True))
    return m.group(1) if m else ""


cl.post("/dashboard/login", data={"email": "boss@profoundmarketing.com", "password": pw,
                                  "csrf": csrf_of(cl.get("/dashboard/login"))})
tok = csrf_of(cl.get("/dashboard/password"))
cl.post("/dashboard/password", data={"old": pw, "new": "a-long-new-password", "again": "a-long-new-password", "csrf": tok})
html = cl.get("/dashboard/overview").get_data(as_text=True)
tiles = [(re.sub(r"\s*<span class=\"info.*", "", k), v, sm) for k, v, sm in
         re.findall(r'<div class="k">(.*?)</div><div class="v">(.*?)</div><div class="small muted">(.*?)</div>', html)]
check("the tiles say what they count",
      ("Patients in GHL", "8", "patients with a GHL contact") in tiles
      and any(k == "Appointments synced" for k, v, s in tiles)
      and any(k == "Open leads" and s == "in the pipeline, not booked yet" for k, v, s in tiles)
      and "Contacts linked" not in html and "tied to a patient" not in html)
plain = re.sub(r'<span class="info.*?</span></span>', "", html)
plain = re.sub(r'<span class="l1">(.*?)</span> ', r"\1 ", plain)
check("the columns say what they count", all(t in plain for t in (
      ">Patients in GHL", ">New from marketing", ">Existing patients", ">Appointments synced",
      ">Open leads")) and ">From marketing" not in plain and ">Contacts<" not in plain)

print("--- an (i) on each number, saying what it counts")
import html as _h  # noqa: E402
html = _h.unescape(html)
tips = dict(re.findall(r'<div class="k">([^<]+?)\s*<span class="info[^"]*"[^>]*>i<span class="tip">(.*?)</span></span></div>', html))
check("each tile has an (i) explaining it", set(tips) >= {"Patients in GHL", "Open leads", "Appointments synced",
                                                         "Problems needing attention"}
      and "Open Dental or Oryx" in tips.get("Patients in GHL", "") and "GHL's own Contacts" in tips.get("Patients in GHL", "")
      and "Appointment Booked" in tips.get("Open leads", "")
      and "deletes" in tips.get("Appointments synced", ""))
check("Dec 9: no (i) on the columns (the tiles keep theirs)",
      not any('class="info' in inner for inner in re.findall(r"<th[^>]*>(.*?)</th>", html, re.S))
      and 'class="ib' not in html and ".ib{" not in html and "table.ov th .info" not in html)
check("no second (browser) tooltip on the columns", not re.search(r'<th[^>]* title=', html))
TWO = {"Patients in GHL": ("Patients", "in GHL"), "Open leads": ("Open", "leads"),
       "New from marketing": ("New from", "marketing"), "Existing patients": ("Existing", "patients"),
       "Appointments synced": ("Appointments", "synced")}
check("tidy (Dec 9): each number's title on two lines, split where it reads naturally",
      all('<th class="n"><span class="l1">%s</span> %s</th>' % (a, b) in html for a, b in TWO.values()))
check("... and the words still read as one title (a space between the lines, for screen readers and copy)",
      all(t in re.sub(r"<[^>]+>", "", html) for t in TWO))
check("tidy: short titles on one line", all(t in html for t in ("<th>Clinic</th>", "<th>Sync</th>", '<th class="n">Problems</th>')))
check("tidy: the first line is its own line, titles at the bottom, a little bolder",
      re.search(r"table\.ov th \.l1\{display:block\}", html) is not None
      and re.search(r"table\.ov th\{[^}]*vertical-align:bottom", html) is not None
      and re.search(r"table\.ov th\{[^}]*font-weight:600", html) is not None)
check("tidy: every tile's (i) in the same corner (top right), dark on the blue tile",
      ".tile .k .info{position:absolute;top:16px;right:16px" in html.replace(" ", "").replace("top:16px;right:16px", "top:16px;right:16px")
      or re.search(r"\.tile \.k \.info\{position:absolute;top:16px;right:16px", html) is not None)
check("... the blue tile's (i) is dark, not faint", re.search(r"nth-child\(2\):not\(\.warn\):not\(\.bad\) \.info\{[^}]*#13202a", html) is not None)
check("the appointments line says what it counts (some cards were deleted in GHL since)",
      "synced to GHL, not cancelled" in html and "on GHL cards, not cancelled" not in html)

if failed:
    print(f"{failed} failed")
    sys.exit(1)
print("\nALL OVERVIEW COUNT TESTS PASSED")

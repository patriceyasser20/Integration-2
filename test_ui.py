"""Tests for the dashboard redesign (Nov 20):  python test_ui.py
times ("2 min ago"), money (C$1.0M), the overview's summary and warning states, the clinic tabs' Settings menu,
Problems (plain labels, severity, Mark resolved) and the Results chart (at least 6 months, y-axis steps)."""
import json
import os
import re
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = tempfile.mkdtemp()
os.environ.update(DATA_ROOT=ROOT, DATA_DIR=ROOT, DASHBOARD_DIR=os.path.join(ROOT, "dashboard"), DASHBOARD_SECRET_KEY="x" * 40,
                  DASHBOARD_INSECURE_COOKIES="1", DASHBOARD_CLINIC_ACCESS="1", DASHBOARD_CLINICS="welland,aroma",
                  DASHBOARD_NIGHTLY_SCAN="0")
from werkzeug.security import generate_password_hash  # noqa: E402

from dashboard import clinics, create_app, store, ui  # noqa: E402

# ── times and money ──
now = time.time()
assert [ui.relative(now - d, now) for d in (5, 150, 7300, 90000, 5 * 86400)] == \
    ["just now", "2 min ago", "2 h ago", "yesterday", "5 days ago"]
assert ui.to_epoch("2026-11-19 23:11") and ui.to_epoch("2026-11-19 23:11:05") and ui.to_epoch("nonsense") is None
assert 'title="' in str(ui.ago(now - 120)) and ">2 min ago<" in str(ui.ago(now - 120)) and str(ui.ago(None)) == "–"
assert str(ui.money(1001175.54)) == '<span title="C$1,001,175.54">C$1.0M</span>'
assert ">C$12.3K<" in str(ui.money(12345)) and ">C$950<" in str(ui.money(950)) and str(ui.money(None)) == "–"
assert str(ui.num(2632)) == "2,632" and ">123K<" in str(ui.num(123456))
assert "&lt;b&gt;" in str(ui.ago("<b>"))                                            # escaped, never HTML
print("ok  times and money: '2 min ago' / C$1.0M with the exact value on hover")

# ── the chart: at least 6 months, round y-axis steps ──
ch = clinics.value_chart([{"month": "2026-10", "label": "Oct 2026", "value": 38500.0, "wins": 42},
                          {"month": "2026-11", "label": "Nov 2026", "value": 39400.0, "wins": 42}])
assert [b["month"] for b in ch["bars"]] == ["2026-06", "2026-07", "2026-08", "2026-09", "2026-10", "2026-11"]
assert [b["pre"] for b in ch["bars"]] == [True] * 4 + [False] * 2
assert [t["label"] for t in ch["ticks"]] == ["C$50K", "C$37.5K", "C$25K", "C$12.5K", "C$0"]
assert ch["bars"][-1]["h"] == round(39400 / 50000 * 100, 2)
assert clinics.nice_max(1001175.54) == 2_000_000 and clinics.nice_max(0) == 1.0
print("ok  Results chart: 6 months shown (earlier ones marked), y-axis steps, values on hover")

# ── sample clinics ──
clinics.PROBE = lambda cid: {"system": "Open Dental", "system_key": "opendental",
                             "settings": {"GHL_LOCATION_ID": {"value": "LOC1"}}}
stamp = lambda a: time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - a))
for cid, age in (("welland", 60), ("aroma", 1800)):
    d = os.path.join(ROOT, cid)
    os.makedirs(d)
    json.dump({"C1": {"status": "new", "pat_num": 1}, "C2": {"status": "existing", "pat_num": 2}},
              open(os.path.join(d, "contact_map.json"), "w"))
    json.dump({"A1": {"contact_id": "C1"}}, open(os.path.join(d, "apt_map.json"), "w"))
    json.dump({"at": now - age, "queued": 0}, open(os.path.join(d, "heartbeat.json"), "w"))
json.dump({"failed:1": {"kind": "failed", "text": "400 Client Error: Bad Request for url: x", "first": stamp(900),
                        "last": stamp(600), "count": 2, "patient": {"pat_num": 1, "name": "Sample Patient"}},
           "refused:2": {"kind": "refused_detail", "text": "GHL refused the email", "first": stamp(9000),
                         "last": stamp(8000), "count": 1, "patient": {"pat_num": 77, "name": "Other"}}},
          open(os.path.join(ROOT, "welland", "problems.json"), "w"))
o = clinics.overview("welland")
assert (o["health"], o["health_label"], o["problems"], o["failing"]) == ("amber", "Errors", 2, 1)   # running, but failing
o = clinics.overview("aroma")
assert (o["health"], o["health_label"], o["problems"]) == ("amber", "Delayed", 0)
rows = clinics.problems("welland", names=True)
assert [(r["kind"], r["severity"]) for r in rows] == [("failed", "red"), ("refused_detail", "amber")]
assert rows[0]["ghl_url"] == "https://app.gohighlevel.com/v2/location/LOC1/contacts/detail/C1" and not rows[1]["ghl_url"]
assert clinics.PROBLEM_KINDS["refused_detail"] == "Invalid phone/email"

for email, role, cl in [("boss@profound.ca", "profound_admin", None), ("desk@welland.ca", "clinic_viewer", "welland")]:
    store.add_user(email, role, cl)
f = os.path.join(ROOT, "dashboard", "users.json")
u = json.load(open(f))
for e in u:
    u[e].update(hash=generate_password_hash("pw-123456789"), must_change=False)
json.dump(u, open(f, "w"))
app = create_app()


def login(email):
    c = app.test_client()
    tok = re.search(r'name="csrf" value="([^"]+)"', c.get("/dashboard/login").get_data(as_text=True)).group(1)
    c.post("/dashboard/login", data={"email": email, "password": "pw-123456789", "csrf": tok})
    return c


b = login("boss@profound.ca")
page = b.get("/dashboard/overview").get_data(as_text=True)
assert "Problems needing attention" in page and 'class="tile bad"' in page and "1 failed change(s)" in page
assert "Welland: Errors." in page and "Aroma: Delayed." in page and ("min ago" in page or "just now" in page)
assert 'class="status amber"' in page and "From marketing" in page

# the clinic tabs: 5 main tabs, the rest in the ⚙ menu, the breadcrumb, "Sync settings"
page = b.get("/dashboard/opendental/welland/pipeline").get_data(as_text=True)
tabs = page.split('class="tabs"')[1].split("</div>\n</details>")[0]
assert [t for t in re.findall(r'>([A-Za-z ]+)</a>', tabs.split("<details")[0])] == \
    ["Results", "Numbers", "Pipeline", "Appointments", "Contacts", "Problems"]
assert "⚙ Settings ▾" in page and "Activity log</a>" in page and "Sync settings</a>" in page
assert "Open Dental configuration" not in page and 'class="crumbs"' in page and "Open Dental clinics</a> › Welland" in page
page = b.get("/dashboard/opendental/welland/config").get_data(as_text=True)
assert "⚙ Sync settings ▾" in page

# Problems: plain labels, severity, Mark resolved (hidden until it happens again)
d = login("desk@welland.ca")
page = d.get("/dashboard/opendental/welland/problems").get_data(as_text=True)
assert "Sync failed" in page and "Invalid phone/email" in page and 'class="sev red"' in page and "Open in GHL" in page
assert "Show details" in page and "400 Client Error" in page.split("Show details")[1]       # raw text behind the toggle
tok = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
r = d.post("/dashboard/opendental/welland/problems/resolve", data={"csrf": tok, "key": "failed:1", "last": stamp(600)})
assert r.status_code == 302
assert [x["key"] for x in clinics.problems("welland")] == ["refused:2"]
o = clinics.overview("welland")                                     # Overview counts what the Problems tab shows
assert (o["problems"], o["failing"], o["health_label"]) == (1, 0, "Running"), (o["problems"], o["failing"], o["health_label"])
assert "marked a problem resolved" in [e["action"] for e in store.read_audit()]
p = json.load(open(os.path.join(ROOT, "welland", "problems.json")))
p["failed:1"]["last"] = stamp(5)                                     # the sync runs into it again
json.dump(p, open(os.path.join(ROOT, "welland", "problems.json"), "w"))
assert [x["key"] for x in clinics.problems("welland")] == ["failed:1", "refused:2"]
assert clinics.overview("welland")["problems"] == 2                  # back on the Overview too
d.post("/dashboard/opendental/welland/problems/resolve", data={"csrf": tok, "key": "not-a-key", "last": "x"})
assert "not-a-key" not in json.dumps(clinics.resolved("welland"))
r = d.post("/dashboard/opendental/aroma/problems/resolve", data={"csrf": tok, "key": "failed:1"})
assert r.status_code in (403, 404), r.status_code                 # another clinic's problems: never
print("ok  overview summary + warning states, tabs + Settings menu, Problems severity / Mark resolved / Open in GHL")

# static helpers load (show / hide, strength meter)
assert b.get("/dashboard/static/ui.js").status_code == 200
assert "data-meter" in b.get("/dashboard/password").get_data(as_text=True)
# an account whose clinic was removed: a clear message (not an empty page), and Accounts flags it
store.add_user("old@gone.ca", "clinic_admin", "od897308")
u = json.load(open(f))
u["old@gone.ca"].update(hash=generate_password_hash("pw-123456789"), must_change=False)
json.dump(u, open(f, "w"))
g = login("old@gone.ca")
r = g.get("/dashboard/overview")
assert r.status_code == 403 and "No clinic linked" in r.get_data(as_text=True)
assert g.get("/dashboard/password").status_code == 200                       # can still change their password
page = b.get("/dashboard/users").get_data(as_text=True)
assert ">Clinic removed<" in page and "· Welland" in page and "· od897308" not in page
print("ok  an account whose clinic was removed sees 'No clinic linked'; Accounts marks it 'clinic removed'")
# setting names in plain words: no code names on the pages
assert ui.setting_label("GHL_STAGE_ID_NEW_APPOINTMENT") == "Column: Appointment Booked"
assert ui.setting_label("GHL_STAGE_ID_LOST_LEAD") == "Column: Lost Lead"
assert ui.setting_label("WELLAND__CFG_CALENDAR_MAP") == "Chairs and their GHL calendars"
assert ui.setting_label("SOME_NEW_THING_ID") == "Some new thing ID" and ui.setting_label("Connect GHL") == "Connect GHL"
assert ui.event_label("OpportunityStageUpdate") == "Card moved to another column"
page = re.sub(r"<[^>]+>", " ", b.get("/dashboard/opendental/welland/config").get_data(as_text=True))
assert "GHL sub-account" in page and not re.search(r"\b[A-Z][A-Z0-9]*_[A-Z0-9_]+\b", page), \
    re.findall(r"\b[A-Z][A-Z0-9]*_[A-Z0-9_]+\b", page)[:5]
assert 'title="GHL_LOCATION_ID"' in b.get("/dashboard/opendental/welland/config").get_data(as_text=True)  # Profound admin: the tip
store.add_user("admin@welland.ca", "clinic_admin", "welland")
u = json.load(open(f))
u["admin@welland.ca"].update(hash=generate_password_hash("pw-123456789"), must_change=False)
json.dump(u, open(f, "w"))
raw = login("admin@welland.ca").get("/dashboard/opendental/welland/config").get_data(as_text=True)
assert "GHL sub-account" in raw and not re.search(r"\b[A-Z][A-Z0-9]*_[A-Z0-9_]+\b", raw), \
    re.findall(r"\b[A-Z][A-Z0-9]*_[A-Z0-9_]+\b", raw)[:5]                           # clinic admin: not even in a tip
print("ok  settings shown in plain words, never their code names (the tip: Profound admins only)")
css = open(os.path.join(HERE, "dashboard", "templates", "dash_base.html"), encoding="utf-8").read()
assert "details.tabmenu{position:relative;margin-left:auto}" not in css and "details.tabmenu{position:relative}" in css
assert "details.tabmenu .kmenu{top:40px;min-width:220px;left:0;right:auto}" in css
print("ok  the settings menu sits beside the last tab (Problems), its list opening under it")
shutil.rmtree(ROOT, ignore_errors=True)
print("\nALL UI TESTS PASSED")

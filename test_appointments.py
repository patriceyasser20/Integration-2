"""Tests for the Appointments tab:  python test_appointments.py"""
import json
import os
import re
import shutil
import sys
import tempfile
from datetime import date, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = tempfile.mkdtemp()
os.environ.update(DATA_ROOT=ROOT, DATA_DIR=ROOT, DASHBOARD_DIR=os.path.join(ROOT, "dashboard"), DASHBOARD_SECRET_KEY="x" * 40,
                  DASHBOARD_INSECURE_COOKIES="1", DASHBOARD_CLINIC_ACCESS="1", DASHBOARD_CLINICS="welland,aroma",
                  DASHBOARD_NIGHTLY_SCAN="0")
from werkzeug.security import generate_password_hash  # noqa: E402

from dashboard import clinics, create_app, store  # noqa: E402

today = date(2026, 11, 18)                                          # a Wednesday
mon = today - timedelta(days=today.weekday())


def at(days):
    return (today + timedelta(days=days)).isoformat() + " 09:00:00"


apts = {"1": {"datetime": at(0), "origin": "ghl", "arrived": True, "contact_id": "C1", "patient": "Secret Name"},
        "2": {"datetime": at(-1), "origin": "od", "noshow": True},
        "3": {"datetime": at(-2), "origin": "od", "cancelled": True, "arrived": True},       # cancelled wins
        "4": {"datetime": at(-7), "origin": "od", "arrived": True},
        "5": {"datetime": at(7), "origin": "ghl"},                                          # next week
        "6": {"datetime": at(-200), "origin": "od", "arrived": True},                       # too old: not shown
        "7": {"ghl_dt": at(-8)[:10] + "T10:00:00-05:00"},                                   # only a GHL time
        "8": "not an entry"}
os.makedirs(os.path.join(ROOT, "welland"))
from dashboard import sources  # noqa: E402

FB, GO, GA, GB = "Facebook / Instagram / social", "Google search", "Google ads", "Google Business Profile / reviews"
for raw, cat in [("Facebook Lead Form", FB), ("inbound call", "Phone call"), ("Missed Call", "Phone call"),
                 ("Google Ads", GA), ("Paid Search", GA), ("GMB", GB), ("Organic Search", GO), ("Search Engine", GO),
                 ("Website Form", "Form"), ("Appointment Form - Invisalign", "Form"), ("Website", "Website"),
                 ("Paid Social", FB), ("Oryx import", "Clinic (walk-in / existing)"), ("Tik Tok", FB),
                 ("Referral", "Referral"), ("Friend or family", "Referral"), ("Invisalign Lead Campaign", "Other"),
                 ("Google search, Review websites, Promotional offer, Instagram", GO),     # the first answer counts
                 ("Review websites", GB), ("Search Engine, Review websites", GO), ("Direct traffic", "Website"),
                 ("Mississauga Smiles (New Local Number Pool) (Number Pool)", "Phone call"),
                 ("| UTM Source: GMB_Listing | UTM Medium: organic | Main Appointment Form |", GB),
                 ("| UTM Source: | UTM Medium: | Main Appointment Form | Main Appointment Form |", "Form"),
                 ("", "Not recorded"), (None, "Not recorded")]:
    assert sources.category(raw) == cat, (raw, sources.category(raw))
assert sources.raw_source({"source": "", "attributionSource": {"sessionSource": "Paid Search"}}) == "Paid Search"
sources.FETCH = lambda cid: {"C1": "Facebook Lead Form", "C4": "inbound call"}
assert sources.refresh("welland", "test", wait=True) == ""
apts["4"]["contact_id"] = "C4"
json.dump(apts, open(os.path.join(ROOT, "welland", "apt_map.json"), "w"))
a = clinics.appointments("welland", today=today)
assert len(a["weeks"]) == 16 and a["this_week"] == mon.isoformat()
this = next(w for w in a["weeks"] if w["week"] == mon.isoformat())
assert (this["total"], this["came"], this["noshow"], this["cancelled"]) == (3, 1, 1, 1)
assert this["by"] == {FB: 1, "Not recorded": 2}
last = next(w for w in a["weeks"] if w["week"] == (mon - timedelta(weeks=1)).isoformat())
assert last["total"] == 2 and last["came"] == 1 and last["by"] == {"Phone call": 1, "Not recorded": 1}
nxt = next(w for w in a["weeks"] if w["week"] == (mon + timedelta(weeks=1)).isoformat())
assert nxt["future"] and nxt["total"] == 1
assert a["totals"] == {"total": 5, "came": 2, "noshow": 1, "cancelled": 1}                # future weeks not in totals
assert a["by_total"] == {FB: 1, "Phone call": 1, "Not recorded": 3}
assert a["cats"] == ["Phone call", FB, "Not recorded"]
assert (FB, "Facebook Lead Form", 1) in a["raw"]

clinics.PROBE = lambda cid: {"system": "Open Dental", "system_key": "opendental", "settings": {}}
store.add_user("desk@welland.ca", "clinic_viewer", "welland")
f = os.path.join(ROOT, "dashboard", "users.json")
users = json.load(open(f))
for e in users:
    users[e].update(hash=generate_password_hash("pw-123456789"), must_change=False)
json.dump(users, open(f, "w"))
app = create_app()
c = app.test_client()
tok = re.search(r'name="csrf" value="([^"]+)"', c.get("/dashboard/login").get_data(as_text=True)).group(1)
c.post("/dashboard/login", data={"email": "desk@welland.ca", "password": "pw-123456789", "csrf": tok})
page = c.get("/dashboard/opendental/welland/appointments", follow_redirects=True).get_data(as_text=True)
assert "Where the patients came from" in page and "Facebook / Instagram / social" in page and "Secret Name" not in page
import html as _h  # noqa: E402
assert "The sources as they're written in GHL" in _h.unescape(page) and "Show the 3 sources" in page
f = c.get("/dashboard/opendental/welland/appointments?src=Phone+call", follow_redirects=True).get_data(as_text=True)     # the filter
assert "From the sources picked below" in f and "Show the 1 source<" in f and 'value="Phone call" checked' in f
assert "<th class=\"n\">Phone call</th>" in f and "<th class=\"n\">Facebook / Instagram / social</th>" not in f
# a source from a call tag: shown as the tag's name + " (tag)"; a tag no group knows is its own group, with a colour
sources.FETCH = lambda cid: {"C1": "email phone (tag)", "C4": "gmb marketing (tag)"}
assert sources.refresh("welland", "test", wait=True) == ""
a = clinics.appointments("welland", today=today)
assert a["cats"] == [GB, "email phone (tag)", "Not recorded"], a["cats"]
assert (GB, "gmb marketing (tag)", 1) in a["raw"] and ("email phone (tag)", "email phone (tag)", 1) in a["raw"]
t = c.get("/dashboard/opendental/welland/appointments", follow_redirects=True).get_data(as_text=True)
assert re.search(r'value="email phone \(tag\)" ?><span class="sw" style="background:#[0-9a-f]{6}"', t), t
assert "gmb marketing (tag)" in t
f = c.get("/dashboard/opendental/welland/appointments?src=email+phone+(tag)", follow_redirects=True).get_data(as_text=True)   # its filter
assert 'value="email phone (tag)" checked' in f and "Show the 1 source<" in f
calls = []
sources.FETCH = lambda cid: calls.append(cid) or {}
tok2 = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
assert c.post("/dashboard/opendental/welland/appointments/sources", data={"csrf": tok2}).status_code == 302
import time  # noqa: E402
for _ in range(30):
    if calls:
        break
    time.sleep(0.1)
assert calls == ["welland"] and "read contact sources from GHL" in [e["action"] for e in store.read_audit()]
assert "Appointments</a>" in c.get("/dashboard/opendental/welland/pipeline").get_data(as_text=True)    # the tab
assert c.get("/dashboard/opendental/aroma/appointments", follow_redirects=True).status_code in (403, 404)                  # not their clinic
shutil.rmtree(ROOT, ignore_errors=True)
print("ok  Appointments: per week (linked, from GHL, came in, no-shows, cancelled), counts only, own clinic only")
print("\nALL APPOINTMENTS TESTS PASSED")

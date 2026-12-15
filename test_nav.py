"""Navigation (Dec 2):  python test_nav.py
Clinic tabs: Overview (a menu: Results, Numbers, Appointments) -> Online booking -> Setup -> Problems; the other tabs
are hidden, not deleted (their pages still open). The account menu: Change password, Change email, Sign out. The
Overview table has no "Last change" column."""
import json
import os
import re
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

from dashboard import clinics, create_app, store  # noqa: E402

clinics.PROBE = lambda cid: {"system": "Open Dental", "system_key": "opendental",
                             "settings": {"GHL_LOCATION_ID": {"value": "LOC1"}}}
for cid in ("welland", "aroma"):
    d = os.path.join(ROOT, cid)
    os.makedirs(d)
    json.dump({"at": time.time() - 60, "queued": 0}, open(os.path.join(d, "heartbeat.json"), "w"))
for email, role, cl in [("boss@profound.ca", "profound_admin", None), ("desk@welland.ca", "clinic_viewer", "welland"),
                        ("taken@profound.ca", "profound_staff", None)]:
    store.add_user(email, role, cl)
f = os.path.join(ROOT, "dashboard", "users.json")
u = json.load(open(f))
for e in u:
    u[e].update(hash=generate_password_hash("pw-123456789"), must_change=False)
json.dump(u, open(f, "w"))
app = create_app()


def login(email, pw="pw-123456789"):
    c = app.test_client()
    tok = re.search(r'name="csrf" value="([^"]+)"', c.get("/dashboard/login").get_data(as_text=True)).group(1)
    r = c.post("/dashboard/login", data={"email": email, "password": pw, "csrf": tok})
    return c, r


def csrf(page):
    return re.search(r'name="csrf" value="([^"]+)"', page).group(1)


b, _ = login("boss@profound.ca")
page = b.get("/dashboard/overview").get_data(as_text=True)
assert "Last change" not in page and "New from marketing" in re.sub(r"<[^>]+>", "", page), "Overview: no Last change column"
print("ok  Overview: the Last change column is gone")

# ── clinic tabs ──
page = b.get("/dashboard/opendental/welland").get_data(as_text=True)
tabs = page.split('class="tabs"')[1].split("</nav>")[0]
top = re.findall(r'data-tab="([a-z]+)"', tabs)
assert top == ["overview", "booking", "login", "agent", "problems"], top   # Welland runs on Render: no Setup tab; its login (Dec 7); its Agent (Dec 15)
menu = tabs.split('class="tabmenu-list')[1].split("</div>")[0]   # (the Overview's own items)
assert re.findall(r'>([A-Za-z]+)</a>', menu) == ["Results", "Numbers", "Appointments"], menu
assert 'class="tabdrop on' in tabs and re.search(r'class="tabhead"[^>]*aria-current="page"', tabs)   # one Overview page
for hidden in (">Pipeline<", ">Contacts<", ">Activity log<", ">Sync settings<"):
    assert hidden not in tabs, hidden
for path in ("pipeline", "contacts", "config", "numbers", "appointments", "activity"):
    r = b.get(f"/dashboard/opendental/welland/{path}", follow_redirects=True)
    assert r.status_code == 200, (path, r.status_code)            # hidden, never deleted
r = b.get("/dashboard/opendental/welland/numbers")                    # the old address: its section of the Overview
assert r.status_code == 302 and r.headers["Location"].endswith("/dashboard/opendental/welland#numbers")
page = b.get("/dashboard/opendental/welland/problems").get_data(as_text=True)
tabs = page.split('class="tabs"')[1].split("</nav>")[0]
assert 'class="tabdrop on' not in tabs and re.search(r'data-tab="problems"[^>]*class="on"|class="on"[^>]*data-tab="problems"', tabs)
d, _ = login("desk@welland.ca")
page = d.get("/dashboard/opendental/welland/problems").get_data(as_text=True)
tabs = page.split('class="tabs"')[1].split("</nav>")[0]
assert re.findall(r'data-tab="([a-z]+)"', tabs) == ["overview", "problems"], tabs   # a clinic viewer: what they may see
menu = tabs.split('class="tabmenu-list')[1].split("</div>")[0]   # (the Overview's own items)
assert re.findall(r'>([A-Za-z]+)</a>', menu) == ["Numbers", "Appointments"], menu     # no Results (Profound only)
print("ok  clinic tabs: Overview (Results, Numbers, Appointments) -> Online booking -> Setup -> Problems; others hidden, "
      "their pages still open")

# ── account menu ──
page = b.get("/dashboard/overview").get_data(as_text=True)
acc = page.split('class="account')[1].split("</details>")[0]
assert "boss@profound.ca" in acc and ">Change password</a>" in acc and ">Change email</a>" in acc
assert 'action="/dashboard/logout"' in acc and ">Sign out</button>" in acc
print("ok  account menu: Change password, Change email, Sign out")

# ── change email ──
page = b.get("/dashboard/email").get_data(as_text=True)
assert 'name="new_email"' in page and 'name="password"' in page
tok = csrf(page)
for data, says in [({"new_email": "not-an-email", "password": "pw-123456789"}, "email address"),
                   ({"new_email": "taken@profound.ca", "password": "pw-123456789"}, "already"),
                   ({"new_email": "fadi@profound.ca", "password": "wrong"}, "password is wrong")]:
    r = b.post("/dashboard/email", data=dict(data, csrf=tok))
    assert r.status_code == 200 and says in r.get_data(as_text=True), (data, says)
    assert store.get_user("boss@profound.ca") and not store.get_user("fadi@profound.ca")
r = b.post("/dashboard/email", data={"new_email": " Fadi@Profound.ca ", "password": "pw-123456789", "csrf": tok})
assert r.status_code == 302, r.status_code
assert store.get_user("fadi@profound.ca")["role"] == "profound_admin" and not store.get_user("boss@profound.ca")
assert "fadi@profound.ca" in b.get("/dashboard/overview").get_data(as_text=True)   # still signed in, as the new email
assert any(e["action"] == "changed their email" and "boss@profound.ca" in e["detail"] for e in store.read_audit())
_, r = login("boss@profound.ca")
assert r.status_code != 302 or "/login" in r.headers.get("Location", ""), "the old email can't sign in"
c, r = login("fadi@profound.ca")
assert r.status_code == 302 and "/login" not in r.headers["Location"]
print("ok  change email: needs the password; refuses a bad or taken email; the account moves, the session stays")
print("\nALL NAVIGATION TESTS PASSED")

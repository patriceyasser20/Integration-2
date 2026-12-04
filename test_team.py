"""Tests for "Your team" (a clinic admin manages their own clinic's accounts) and moving a clinic account:
    python test_team.py"""
import html
import json
import os
import re
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = tempfile.mkdtemp()
os.environ.update(DATA_ROOT=ROOT, DATA_DIR=ROOT, DASHBOARD_DIR=os.path.join(ROOT, "dashboard"), DASHBOARD_SECRET_KEY="x" * 40,
                  DASHBOARD_INSECURE_COOKIES="1", DASHBOARD_CLINIC_ACCESS="1",
                  DASHBOARD_CLINICS="welland,aroma")
from werkzeug.security import generate_password_hash  # noqa: E402

from dashboard import clinics, create_app, store  # noqa: E402

clinics.PROBE = lambda cid: {"system": "Open Dental", "system_key": "opendental", "settings": {}}
for email, role, cl in [("boss@profoundmarketing.com", "profound_admin", None), ("staff@profoundmarketing.com", "profound_staff", None),
                        ("admin@welland.ca", "clinic_admin", "welland"), ("desk@welland.ca", "clinic_viewer", "welland"),
                        ("admin@aroma.ca", "clinic_admin", "aroma"), ("desk@aroma.ca", "clinic_viewer", "aroma")]:
    store.add_user(email, role, cl)
f = os.path.join(ROOT, "dashboard", "users.json")
users = json.load(open(f))
for e in users:
    users[e].update(hash=generate_password_hash("pw-123456789"), must_change=False)
json.dump(users, open(f, "w"))
app = create_app()


def csrf_of(resp):
    m = re.search(r'name="csrf" value="([^"]+)"', resp.get_data(as_text=True))
    return m.group(1) if m else ""


def client(email):
    c = app.test_client()
    c.post("/dashboard/login", data={"email": email, "password": "pw-123456789", "csrf": csrf_of(c.get("/dashboard/login"))})
    return c


T = "/dashboard/team"
for who in ("desk@welland.ca", "staff@profoundmarketing.com", "boss@profoundmarketing.com"):
    assert client(who).get(T).status_code == 403, who                 # clinic admins only
w = client("admin@welland.ca")
page = w.get(T).get_data(as_text=True)
assert "Your team" in page and "desk@welland.ca" in page and "admin@welland.ca" in page
assert "desk@aroma.ca" not in page and "boss@profoundmarketing.com" not in page and "staff@" not in page
sub = page[page.index('<p class="sub">'):].split("</p>")[0]
assert "The accounts of" in sub and 'class="info"' not in sub and 'class="tip"' not in sub, sub   # no ⓘ (Dec 4)
tok = csrf_of(w.get(T))
# add a front desk account: shown once, belongs to Welland, audited
r = w.post(T, data={"csrf": tok, "action": "add", "email": "New.Desk@Welland.ca", "role": "clinic_viewer"}).get_data(as_text=True)
m = re.search(r"First password for new.desk@welland.ca:</b> <code>([^<]+)</code>", r)
assert m, r[-1500:]
u = store.get_user("new.desk@welland.ca")
assert u["clinic"] == "welland" and u["role"] == "clinic_viewer" and u["must_change"]
assert m.group(1) not in w.get(T).get_data(as_text=True)                # never shown again
# can't make Profound accounts, or touch another clinic's / Profound's accounts
r = html.unescape(w.post(T, data={"csrf": tok, "action": "add", "email": "x@welland.ca", "role": "profound_admin"}).get_data(as_text=True))
assert "Pick Front desk" in r and store.get_user("x@welland.ca") is None
for target in ("desk@aroma.ca", "boss@profoundmarketing.com"):
    for action in ("reset", "disable"):
        r = html.unescape(w.post(T, data={"csrf": tok, "action": action, "email": target}).get_data(as_text=True))
        assert "isn't one of your clinic's" in r, (target, action)
assert not store.get_user("desk@aroma.ca").get("disabled")
# an email already used elsewhere: refused without saying whose it is
r = html.unescape(w.post(T, data={"csrf": tok, "action": "add", "email": "desk@aroma.ca", "role": "clinic_viewer"}).get_data(as_text=True))
assert "can't be added here" in r and "aroma" not in r.split("can't be added here")[0][-200:].lower()
assert store.get_user("desk@aroma.ca")["clinic"] == "aroma"
# own staff: new first password, disable / enable; not yourself
r = w.post(T, data={"csrf": tok, "action": "reset", "email": "desk@welland.ca"}).get_data(as_text=True)
assert "First password for desk@welland.ca" in r and store.get_user("desk@welland.ca")["must_change"]
w.post(T, data={"csrf": tok, "action": "disable", "email": "desk@welland.ca"})
assert store.get_user("desk@welland.ca")["disabled"]
assert client("desk@welland.ca").get("/dashboard/overview").status_code in (302, 401, 403)   # can't sign in
w.post(T, data={"csrf": tok, "action": "enable", "email": "desk@welland.ca"})
assert not store.get_user("desk@welland.ca")["disabled"]
assert "can't disable your own" in html.unescape(w.post(T, data={"csrf": tok, "action": "disable", "email": "admin@welland.ca"}).get_data(as_text=True))
# a Profound admin "viewing as" a clinic admin can look, but nothing is saved
b = client("boss@profoundmarketing.com")
b.post("/dashboard/preview", data={"csrf": csrf_of(b.get("/dashboard/users")), "clinic": "welland", "role": "clinic_admin"})
r = html.unescape(b.post(T, data={"csrf": csrf_of(b.get(T)), "action": "add", "email": "p@welland.ca", "role": "clinic_viewer"}).get_data(as_text=True))
assert "preview of a clinic account" in r and store.get_user("p@welland.ca") is None
b.post("/dashboard/preview/stop", data={"csrf": csrf_of(b.get(T))})
# the ⋮ menu: New first password, Disable, Remove (with "are you sure")
page = w.get(T).get_data(as_text=True)
assert 'class="kebab"' in page and "Remove…" in page and "Yes, remove" in page and "menus.js" in page
assert w.get("/dashboard/static/menus.js").status_code == 200
# a clinic admin removes one of their own accounts; never another clinic's, never their own
store.add_user("gone@welland.ca", "clinic_viewer", "welland")
store.add_user("other@aroma.ca", "clinic_viewer", "aroma")
tok = csrf_of(w.get(T))
w.post(T, data={"csrf": tok, "action": "remove", "email": "gone@welland.ca"})
assert store.get_user("gone@welland.ca") is None
assert "isn't one of your clinic's" in html.unescape(w.post(T, data={"csrf": tok, "action": "remove", "email": "other@aroma.ca"}).get_data(as_text=True))
assert store.get_user("other@aroma.ca") is not None
assert "can't remove your own" in html.unescape(w.post(T, data={"csrf": tok, "action": "remove", "email": "admin@welland.ca"}).get_data(as_text=True))
# a Profound admin removes any account; the person's open session ends; the last Profound admin stays
tok_b = csrf_of(b.get("/dashboard/users"))
assert "Move</button>" not in b.get("/dashboard/users").get_data(as_text=True)
first = store.reset_password("new.desk@welland.ca")
victim = app.test_client()
victim.post("/dashboard/login", data={"email": "new.desk@welland.ca", "password": first, "csrf": csrf_of(victim.get("/dashboard/login"))})
assert "login" not in victim.get("/dashboard/").headers.get("Location", "")              # signed in
b.post("/dashboard/users", data={"csrf": tok_b, "action": "remove", "email": "new.desk@welland.ca"})
assert store.get_user("new.desk@welland.ca") is None
assert "login" in victim.get("/dashboard/").headers.get("Location", "")                 # signed out on the next page
assert "can't remove your own" in html.unescape(b.post("/dashboard/users", data={"csrf": tok_b, "action": "remove",
                                               "email": "boss@profoundmarketing.com"}).get_data(as_text=True))
try:
    store.remove_user("boss@profoundmarketing.com")
    raise AssertionError("the last Profound admin was removed")
except ValueError as e:
    assert "last Profound admin" in str(e)
log = [(e["action"], e["detail"]) for e in store.read_audit()]
assert ("added account", "new.desk@welland.ca (clinic_viewer, welland) by the clinic") in log
assert ("removed account", "gone@welland.ca by the clinic") in log and ("removed account", "new.desk@welland.ca") in log
shutil.rmtree(ROOT, ignore_errors=True)
print("ok  Your team: a clinic admin adds and manages only their own clinic's accounts; remove via the ⋮ menu")
print("\nALL TEAM TESTS PASSED")

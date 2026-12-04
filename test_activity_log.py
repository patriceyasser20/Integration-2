"""The Activity log (Dec 2): the dashboard's audit log (who did what) in its own sidebar item, renamed from
"Accounts & audit log":  python test_activity_log.py
Every entry since the dashboard started (kept 90 days), filtered by dates (the clinics' days), person and words."""
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = tempfile.mkdtemp()
os.environ.update(DATA_ROOT=ROOT, DATA_DIR=ROOT, DASHBOARD_DIR=os.path.join(ROOT, "dashboard"), DASHBOARD_SECRET_KEY="x" * 40,
                  DASHBOARD_INSECURE_COOKIES="1", DASHBOARD_CLINIC_ACCESS="1", DASHBOARD_CLINICS="welland",
                  DASHBOARD_NIGHTLY_SCAN="0", DASHBOARD_TIMEZONE="America/Toronto")
from werkzeug.security import generate_password_hash  # noqa: E402

from dashboard import clinics, create_app, store  # noqa: E402

TZ = ZoneInfo("America/Toronto")


def iso(s):                                       # "2026-12-02 09:40" Toronto -> the audit's UTC stamp
    return datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=TZ).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def epoch(s):
    return datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=TZ).timestamp()


os.makedirs(os.path.join(ROOT, "dashboard"), exist_ok=True)
with open(os.path.join(ROOT, "dashboard", "audit.jsonl"), "w") as f:      # what the dashboard wrote since it started
    for at, who, action, detail in [
            ("2026-08-01 10:00", "boss@profound.ca", "created account", "first@profound.ca"),
            ("2026-11-20 09:00", "boss@profound.ca", "saved booking form", "welland: Emergency (emergency)"),
            ("2026-12-01 23:30", "staff@profound.ca", "signed in", ""),
            ("2026-12-02 00:30", "boss@profound.ca", "moved clinic to the dashboard", "aroma"),
            ("2026-12-02 14:00", "staff@profound.ca", "opened problems (names shown)", "welland")]:
        f.write(json.dumps({"at": iso(at), "who": who, "action": action, "detail": detail}) + "\n")
    f.write("not json\n")

# 1. the store: by dates, person and words, newest first
day2 = store.audit_between(epoch("2026-12-02 00:00"), epoch("2026-12-03 00:00"))
assert [e["action"] for e in day2] == ["opened problems (names shown)", "moved clinic to the dashboard"], day2
assert [e["action"] for e in store.audit_between(0, epoch("2026-12-03 00:00"), who="staff@profound.ca")] == \
    ["opened problems (names shown)", "signed in"]
assert [e["action"] for e in store.audit_between(0, epoch("2026-12-03 00:00"), q="EMERGENCY")] == ["saved booking form"]
print("ok  the audit log read by dates (the clinics' days), person and words, newest first")

# 2. kept 90 days: older entries are removed (at most once a day, when something is written)
store.prune_audit(now=epoch("2026-12-02 15:00"))
acts = [e["action"] for e in store.audit_between(0, epoch("2026-12-03 00:00"))]
assert "created account" not in acts and "saved booking form" in acts and len(acts) == 4, acts
store._PRUNED[0] = 0
store.audit("boss@profound.ca", "signed in", "")                 # a write prunes, once a day
assert store._PRUNED[0] > 0
print("ok  entries older than 90 days are removed (checked at most once a day, when something is written)")

# 3. the pages
clinics.PROBE = lambda cid: {"system": "Open Dental", "system_key": "opendental", "settings": {}}
os.makedirs(os.path.join(ROOT, "welland"), exist_ok=True)
for email, role, cl in [("boss@profound.ca", "profound_admin", None), ("staff@profound.ca", "profound_staff", None),
                        ("desk@welland.ca", "clinic_admin", "welland")]:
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
side = page.split('id="sidenav"')[1].split("<main>")[0]   # (the open clinic's sub-menu is a nav too, Dec 4)
assert 'href="/dashboard/activity"' in side and ">Activity log</a>" in side
assert ">Accounts</a>" in side and "audit log" not in side.lower()
acc = b.get("/dashboard/users").get_data(as_text=True)
assert "<h1>Accounts</h1>" in acc and "Audit log" not in acc and "moved clinic to the dashboard" not in acc
print("ok  sidebar: 'Activity log' (the audit log) and 'Accounts' (accounts only)")

page = b.get("/dashboard/activity?from=2026-12-02&to=2026-12-02").get_data(as_text=True)
assert 'name="from" value="2026-12-02"' in page and 'name="to" value="2026-12-02"' in page and 'name="who"' in page
rows = page.split("<tbody>")[1].split("</tbody>")[0]
assert "moved clinic to the dashboard" in rows and "opened problems (names shown)" in rows and "Dec 1" not in rows
assert "Dec 2, 12:30 AM" in rows and "Dec 2, 2:00 PM" in rows                      # the clinics' local time
assert rows.index("Dec 2, 2:00 PM") < rows.index("Dec 2, 12:30 AM")                 # newest first
page = b.get("/dashboard/activity?from=2026-11-01&to=2026-12-02&who=staff@profound.ca").get_data(as_text=True)
rows = page.split("<tbody>")[1].split("</tbody>")[0]
assert rows.count("<tr") == 2 and "boss@profound.ca" not in rows
page = b.get("/dashboard/activity?from=2026-11-01&to=2026-12-02&q=aroma").get_data(as_text=True)
assert page.split("<tbody>")[1].split("</tbody>")[0].count("<tr") == 1
assert '<option value="staff@profound.ca"' in page and '<option value="boss@profound.ca"' in page
r = b.get("/dashboard/activity?from=2026-12-05&to=2026-12-01")
assert r.status_code == 200 and "on or before" in r.get_data(as_text=True)
page = b.get("/dashboard/activity").get_data(as_text=True)                           # default: today
today = datetime.now(TZ).strftime("%Y-%m-%d")
assert f'name="from" value="{today}"' in page
for who in ("staff@profound.ca", "desk@welland.ca"):
    assert login(who).get("/dashboard/activity").status_code in (302, 403), who      # admins only, like before
print("ok  the page: dates, person and words; local times; admins only; wrong-way dates said, not a crash")
print("\nALL ACTIVITY LOG TESTS PASSED")

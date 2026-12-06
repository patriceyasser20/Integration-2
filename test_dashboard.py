"""Tests for the dashboard (no network, no real clinic): python test_dashboard.py"""
import json
import os
import re
import tempfile
from datetime import date

ROOT = tempfile.mkdtemp()
os.environ.update(DATA_ROOT=ROOT, DASHBOARD_DIR=os.path.join(ROOT, "dashboard"),
                  DASHBOARD_SECRET_KEY="t" * 40, DASHBOARD_INSECURE_COOKIES="1",
                  DASHBOARD_CLINICS="mississauga,welland,aroma")

from dashboard import clinics, create_app, store  # noqa: E402

# ── sample clinics: two Oryx, one Open Dental (payments) ──
PROBES = {
    "mississauga": {"system": "Oryx", "system_key": "oryx", "value_mode": "fees", "settings": {
        "ORYX_BASE_URL": {"secret": False, "value": "https://msd.oryx.example"},
        "ORYX_PASSWORD": {"secret": True, "set": True},
        "ORYX_PATIENTS_SINCE": {"secret": False, "value": "2000-01-01"},
        "GHL_PRIVATE_TOKEN": {"secret": True, "set": True},
        "GHL_LOCATION_ID": {"secret": False, "value": "LOC1"},
        "GHL_STAGE_ID_TREATMENT_STARTED": {"secret": False, "value": "S_TREAT"},
        "LEAD_FIRST_IS_WIN": {"secret": False, "value": True},
        "OPENDENTAL_CUSTOMER_KEY": {"secret": True, "set": False}}},
    "aroma": {"system": "Oryx", "system_key": "oryx", "value_mode": "fees", "settings": {}},
    "welland": {"system": "Open Dental", "system_key": "opendental", "value_mode": "payments", "settings": {
        "OPENDENTAL_CUSTOMER_KEY": {"secret": True, "set": True},
        "OPENDENTAL_DEFAULT_PROV_NUM": {"secret": False, "value": 1},
        "ORYX_BASE_URL": {"secret": False, "value": "should-not-show"},
        "VALUE_MODE": {"secret": False, "value": "payments"}}},
}
clinics.PROBE = lambda cid: json.loads(json.dumps(PROBES[cid]))


def write(cid, name, data):
    os.makedirs(os.path.join(ROOT, cid), exist_ok=True)
    with open(os.path.join(ROOT, cid, name), "w") as f:
        json.dump(data, f)


write("mississauga", "contact_map.json", {
    "C1": {"status": "new", "pat_num": 1, "since": "2026-09-03"},
    "C2": {"status": "new", "pat_num": 2, "since": "2026-10-20", "lead_first": True},
    "C3": {"status": "existing", "pat_num": 3},
    "C4": {"status": "lead", "pat_num": None},
    "C5": {"status": "new", "pat_num": 5},                     # no date
})
write("mississauga", "apt_map.json", {
    "10": {"contact_id": "C1", "datetime": "2026-09-10 09:00:00", "arrived": True, "fee": 200.0, "counted_fee": 200.0},
    "11": {"contact_id": "C1", "datetime": "2026-10-02 09:00:00", "arrived": True, "fee": 150.0},
    "12": {"contact_id": "C2", "datetime": "2026-10-25 09:00:00", "arrived": True, "fee": 1000.0},
    "13": {"contact_id": "C2", "datetime": "2026-11-25 09:00:00", "arrived": False, "fee": 500.0},   # not done yet
    "14": {"contact_id": "C3", "datetime": "2026-10-05 09:00:00", "arrived": True, "fee": 999.0},   # existing
    "15": {"contact_id": "C1", "datetime": "2026-10-06 09:00:00", "arrived": True, "fee": 70.0, "cancelled": True},
    "16": {"contact_id": "C2", "datetime": "2026-10-26 09:00:00", "arrived": True, "fee": 30.0, "count_value": False},
})
write("welland", "contact_map.json", {
    "W1": {"status": "new", "pat_num": 7, "since": "2026-08-15", "counted_payments": {"1": 100.0, "2": 50.0},
           "payment_dates": {"1": "2026-08-20", "2": "2026-09-01"}},
    "W2": {"status": "new", "pat_num": 8, "since": "2026-09-15", "counted_payments": {"3": 25.0}},   # old: no dates
})

# ── numbers ──
r = clinics.results("mississauga", "fees", today=date(2026, 11, 14))
assert r["total_wins"] == 3 and r["undated_wins"] == 1, r
months = {m["month"]: m for m in r["months"]}
assert list(months) == ["2026-09", "2026-10", "2026-11"], list(months)
assert months["2026-09"]["value"] == 200.0 and months["2026-09"]["wins"] == 1
assert months["2026-10"]["value"] == 1150.0 and months["2026-10"]["wins"] == 1 and months["2026-10"]["lead_first"] == 1
assert months["2026-11"]["value"] == 0.0
assert r["total_value"] == 1350.0 and r["per_win"] == 450.0, r
write("aroma", "contact_map.json", {
    "A1": {"status": "existing", "pat_num": 1, "since": "2026-06-02"},                   # the sync started in June
    "A2": {"status": "new", "pat_num": 2, "since": "2026-09-10", "lead_first": True}})   # a patient, then a lead
write("aroma", "apt_map.json", {
    "1": {"contact_id": "A2", "datetime": "2026-08-01 09:00:00", "arrived": True, "fee": 500.0},   # before the lead
    "2": {"contact_id": "A2", "datetime": "2026-09-20 09:00:00", "arrived": True, "fee": 120.0}})
a = clinics.results("aroma", "fees", today=date(2026, 11, 14))
assert a["total_value"] == 120.0 and a["started"] == "Jun 2026" and len(a["months"]) == 6, a
assert {m["month"]: m["value"] for m in a["months"]}["2026-08"] == 0.0
write("aroma", "contact_map.json", {}); write("aroma", "apt_map.json", {})
print("ok  fees: only completed visits of marketing wins; existing / cancelled / not-counted visits left out")
write("aroma", "contact_map.json", {
    "A1": {"status": "new", "pat_num": 1, "since": "2026-01-29", "lead_first": True},   # a January lead card
    "A2": {"status": "new", "pat_num": 2, "since": "2026-10-20"}})
write("aroma", "apt_map.json", {
    "1": {"contact_id": "A1", "datetime": "2026-03-01 09:00:00", "arrived": True, "fee": 900.0},   # before the start
    "2": {"contact_id": "A1", "datetime": "2026-10-05 09:00:00", "arrived": True, "fee": 100.0},
    "3": {"contact_id": "A2", "datetime": "2026-11-02 09:00:00", "arrived": True, "fee": 50.0}})
b = clinics.results("aroma", "fees", today=date(2026, 11, 14), start="2026-10-01")
bm = {m["month"]: m for m in b["months"]}
assert b["started"] == "Oct 2026" and b["start_set"] and list(bm) == ["2026-10", "2026-11"], b
assert bm["2026-10"]["wins"] == 1 and bm["2026-10"]["value"] == 0.0 and bm["2026-11"]["value"] == 50.0, bm
assert b["total_wins"] == 1 and b["total_value"] == 50.0          # the January lead and its visits: not counted
write("aroma", "contact_map.json", {
    "U1": {"status": "new", "pat_num": 3},                         # no date: win_dates.json says May -> left out
    "U2": {"status": "new", "pat_num": 4},                         # no date: win_dates.json says Nov 3 -> counted
    "U3": {"status": "new", "pat_num": 5}})                        # no date anywhere -> "No date recorded"
write("aroma", "win_dates.json", {"U1": {"lead": "2026-05-10"}, "U2": {"lead": "2026-11-03"}})
write("aroma", "apt_map.json", {
    "4": {"contact_id": "U1", "datetime": "2026-11-04 09:00:00", "arrived": True, "fee": 700.0},
    "5": {"contact_id": "U2", "datetime": "2026-11-02 09:00:00", "arrived": True, "fee": 80.0},    # before its lead
    "6": {"contact_id": "U2", "datetime": "2026-11-05 09:00:00", "arrived": True, "fee": 60.0},
    "7": {"contact_id": "U3", "datetime": "2026-11-06 09:00:00", "arrived": True, "fee": 10.0}})
b = clinics.results("aroma", "fees", today=date(2026, 11, 14), start="2026-10-30")
assert b["total_wins"] == 2 and b["undated_wins"] == 1 and b["total_value"] == 70.0, b
write("aroma", "contact_map.json", {"D1": {"status": "new", "since": "2026-11-10"},     # linked Nov 10, lead in January
                                    "D2": {"status": "new", "since": "2026-11-12"}})    # linked Nov 12, lead Nov 11
write("aroma", "win_dates.json", {"D1": {"lead": "2026-01-10"}, "D2": {"lead": "2026-11-11"}})
write("aroma", "apt_map.json", {"8": {"contact_id": "D1", "datetime": "2026-11-11 09:00:00", "arrived": True, "fee": 205.0},
                                "9": {"contact_id": "D2", "datetime": "2026-11-11 15:00:00", "arrived": True, "fee": 40.0}})
b = clinics.results("aroma", "fees", today=date(2026, 11, 14), start="2026-10-30")
assert b["total_wins"] == 1 and b["total_value"] == 40.0, b       # the GHL lead date wins when it is earlier
write("aroma", "win_dates.json", {"D1": {"lead": "2026-01-10"}, "D2": {"lead": "2026-11-11", "patient_created": "2019-04-02"}})
b = clinics.results("aroma", "fees", today=date(2026, 11, 14), start="2026-10-30")
assert sum(m["lead_first"] for m in b["months"]) == 1, b          # created in 2019, lead in 2026: already a patient
write("aroma", "win_dates.json", {})
write("aroma", "win_dates.json", {})
assert not clinics.results("aroma", "fees", today=date(2026, 11, 14))["start_set"]       # no setting: a guess
write("aroma", "contact_map.json", {}); write("aroma", "apt_map.json", {})
print("ok  only visits from the lead on count; with INTEGRATION_START the months start there and earlier leads "
      "count from the start")

w = clinics.results("welland", "payments", today=date(2026, 11, 14))
wm = {m["month"]: m for m in w["months"]}
assert wm["2026-08"]["value"] == 100.0 and wm["2026-09"]["value"] == 50.0 and w["undated_value"] == 25.0
assert w["total_value"] == 175.0 and w["total_wins"] == 2
print("ok  payments: by payment month; payments without a date shown apart")

e = clinics.results("aroma", "fees")
assert e["months"] == [] and e["total_wins"] == 0
print("ok  a clinic with no data")

o = clinics.overview("mississauga")
assert (o["contacts"], o["new"], o["existing"], o["leads"], o["appointments"]) == (4, 3, 1, None, 6), o   # leads: from the pipeline count (none here); contacts = patients in GHL (Dec 6: the lead C4 isn't a patient)
assert o["health"] == "unknown"
print("ok  overview counts")

# the GHL app sign-in fails: the Overview says so (amber), with what to do
import time as _t  # noqa: E402
write("mississauga", "heartbeat.json", {"at": _t.time()})
assert clinics.overview("mississauga")["health"] == "green"
write("mississauga", "ghl_auth.json", {"wanted": "app", "using": "private", "error": "GHL refused the renewal"})
o = clinics.overview("mississauga")
assert o["health"] == "amber" and "GHL app connection" in o["health_note"] and "Connect GHL again" in o["health_note"], o
assert "older private token" in o["health_note"] and "GHL refused the renewal" in o["health_note"], o
write("mississauga", "ghl_auth.json", {"wanted": "app", "using": "none", "error": "x"})
o = clinics.overview("mississauga")
assert o["health"] == "amber" and "can't reach GHL" in o["health_note"], o
write("mississauga", "ghl_auth.json", {"wanted": "app", "using": "app", "error": None})
assert clinics.overview("mississauga")["health"] == "green"
os.remove(os.path.join(clinics.data_dir("mississauga"), "ghl_auth.json"))
os.remove(os.path.join(clinics.data_dir("mississauga"), "heartbeat.json"))
print("ok  overview: a failing GHL app sign-in turns the clinic amber, with the reason")

g = {x["title"]: [r["name"] for r in x["rows"]] for x in clinics.config_groups(clinics.info("welland"))}
assert "Open Dental connection" in g and "ORYX_BASE_URL" not in sum(g.values(), []), g
g2 = {x["title"]: [r["name"] for r in x["rows"]] for x in clinics.config_groups(clinics.info("mississauga"))}
assert "Oryx connection" in g2 and "OPENDENTAL_CUSTOMER_KEY" not in sum(g2.values(), []), g2
print("ok  each system's Configuration tab shows only its own system's settings")

# ── the probe never prints a secret ──
import sys, types  # noqa: E401,E402
fake = types.ModuleType("config")
fake.GHL_PRIVATE_TOKEN, fake.ORYX_PASSWORD, fake.ORYX_USERNAME = "pit-SECRET", "pw-SECRET", "user-SECRET"
fake.GHL_LOCATION_ID, fake.GHL_STAGE_ID_NO_SHOW, fake.VALUE_MODE = "LOC", "S1", "fees"
fake.GHL_AUTH, fake.OPENDENTAL_AUTH_HEADER = "app", "ODFHIR dev-SECRET"
sys.modules["config"] = fake
sys.modules["envconfig"] = types.SimpleNamespace(apply=lambda: None)
sys.modules["pms"] = types.SimpleNamespace(capabilities=lambda: types.SimpleNamespace(label="Oryx"))
import io, contextlib  # noqa: E401,E402
from dashboard import probe  # noqa: E402
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    probe.main()
out = buf.getvalue()
assert "SECRET" not in out, out
p = json.loads(out)
assert p["system_key"] == "oryx" and p["settings"]["GHL_PRIVATE_TOKEN"] == {"secret": True, "set": True}
assert p["settings"]["GHL_LOCATION_ID"]["value"] == "LOC" and p["settings"]["ORYX_USERNAME"]["secret"]
assert p["settings"]["GHL_AUTH"] == {"secret": False, "value": "app"}          # only a mode: shown
assert p["settings"]["OPENDENTAL_AUTH_HEADER"] == {"secret": True, "set": True}  # any other AUTH name: still hidden
print("ok  the probe reports secrets as set / not set only")

# ── logins and roles ──
app = create_app()
c = app.test_client()


def csrf_of(resp):
    m = re.search(r'name="csrf" value="([^"]+)"', resp.get_data(as_text=True))
    return m.group(1) if m else ""


def login(client, email, pw):
    tok = csrf_of(client.get("/dashboard/login"))
    return client.post("/dashboard/login", data={"email": email, "password": pw, "csrf": tok})


assert c.get("/dashboard/overview").status_code == 302                      # not signed in -> login
admin_pw = store.add_user("fadi@profoundmarketing.com", "profound_admin")
staff_pw = store.add_user("staff@profoundmarketing.com", "profound_staff")
clinic_pw = store.add_user("office@clinic.ca", "clinic_viewer", clinic="mississauga")

assert login(c, "fadi@profoundmarketing.com", "wrong").status_code == 401
r1 = login(c, "fadi@profoundmarketing.com", admin_pw)
assert r1.status_code == 302 and "/password" in r1.headers["Location"]       # must change first
assert c.get("/dashboard/overview").status_code == 302                      # still forced to change
tok = csrf_of(c.get("/dashboard/password"))
assert c.post("/dashboard/password", data={"old": admin_pw, "new": "short", "again": "short", "csrf": tok}).status_code == 200
c.post("/dashboard/password", data={"old": admin_pw, "new": "a-long-new-password", "again": "a-long-new-password",
                                    "csrf": tok})
ov = c.get("/dashboard/overview")
assert ov.status_code == 200 and "Mississauga" in ov.get_data(as_text=True)
assert c.get("/dashboard/oryx/mississauga/config").status_code == 200
assert "should-not-show" not in c.get("/dashboard/opendental/welland/config").get_data(as_text=True)
# the old GHL private token: "not needed" for a clinic on the GHL app, still red when the clinic relies on it
PROBES["welland"]["settings"]["GHL_PRIVATE_TOKEN"] = {"secret": True, "set": False}
clinics._cache.pop("welland", None)
page = c.get("/dashboard/opendental/welland/config").get_data(as_text=True)
assert "<b>not set</b>" in page and "not needed" not in page
PROBES["welland"]["settings"]["GHL_AUTH"] = {"secret": False, "value": "app"}
clinics._cache.pop("welland", None)
page = c.get("/dashboard/opendental/welland/config").get_data(as_text=True)
assert "not needed (connected through the GHL app)" in page and "<b>not set</b>" not in page
for k in ("GHL_PRIVATE_TOKEN", "GHL_AUTH"):
    PROBES["welland"]["settings"].pop(k)
clinics._cache.pop("welland", None)
assert c.get("/dashboard/oryx/welland").status_code == 404                  # wrong system for the clinic
assert c.get("/dashboard/oryx/nope").status_code == 404
res = c.get("/dashboard/oryx/mississauga").get_data(as_text=True)
assert "1,350" in res and "New patients from marketing" in res
res = re.sub(r'name="csrf" value="[^"]*"', "", res)                          # a random form token could hold "C1"
assert "C1" not in res and "pat_num" not in res                              # no ids / patient details
assert c.post("/dashboard/users", data={"action": "add", "email": "x@y.com", "role": "profound_staff"}).status_code == 400
print("ok  admin: forced password change, every screen, CSRF required on forms")

# ── "View as a clinic" (admin preview) ──
tok = csrf_of(c.get("/dashboard/users"))
c.post("/dashboard/preview", data={"clinic": "welland", "role": "clinic_viewer", "csrf": tok})
ov = c.get("/dashboard/overview").get_data(as_text=True)
assert "Welland" in ov and "Mississauga" not in ov and "Viewing as" in ov, "only their own clinic"
_ov = c.get("/dashboard/opendental/welland")                                    # Dec 2: one Overview page
assert _ov.status_code == 200 and 'id="results"' not in _ov.get_data(as_text=True)  # no Results for clinics
assert "Profound team only" not in _ov.get_data(as_text=True) and 'id="numbers"' in _ov.get_data(as_text=True)
assert c.get("/dashboard/oryx/").status_code == 403
assert c.get("/dashboard/opendental/welland/config").status_code == 403          # viewer: no settings
assert c.get("/dashboard/users").status_code == 403
tok = csrf_of(c.get("/dashboard/overview"))
c.post("/dashboard/preview/stop", data={"csrf": tok})
c.post("/dashboard/preview", data={"clinic": "welland", "role": "clinic_admin", "csrf": csrf_of(c.get("/dashboard/users"))})
assert c.get("/dashboard/opendental/welland/config").status_code == 200          # clinic admin: own settings
assert c.get("/dashboard/oryx/mississauga/config").status_code == 404           # never another clinic's
c.post("/dashboard/preview/stop", data={"csrf": csrf_of(c.get("/dashboard/overview"))})
assert "Mississauga" in c.get("/dashboard/overview").get_data(as_text=True)      # back to the admin's own view
print("ok  View as a clinic: own clinic only, no Results, settings only for a clinic admin; stop returns")

s = app.test_client()
login(s, "staff@profoundmarketing.com", staff_pw)
tok = csrf_of(s.get("/dashboard/password"))
s.post("/dashboard/password", data={"old": staff_pw, "new": "staff-password-123", "again": "staff-password-123",
                                    "csrf": tok})
assert s.get("/dashboard/overview").status_code == 200                      # Profound staff: Overview yes
assert s.get("/dashboard/oryx/mississauga").status_code == 200
assert s.get("/dashboard/oryx/mississauga/config").status_code == 403       # no settings for staff
assert s.get("/dashboard/users").status_code == 403
assert s.post("/dashboard/preview", data={"clinic": "welland", "role": "clinic_admin",
                                          "csrf": csrf_of(s.get("/dashboard/overview"))}).status_code == 403
assert "configuration" not in s.get("/dashboard/oryx/mississauga").get_data(as_text=True).lower().split("tabs")[1][:400]
from dashboard import app as dapp  # noqa: E402
assert dapp.SCREENS["results"] == store.PROFOUND, "the clinic numbers are Profound-only"
assert not dapp.can("results", {"role": "clinic_admin"}) and not dapp.can("results", {"role": "clinic_viewer"})
assert dapp.visible({"role": "clinic_admin", "clinic": "welland"}, clinics.all_clinics())[0]["id"] == "welland"
assert len(dapp.visible({"role": "clinic_admin", "clinic": "welland"}, clinics.all_clinics())) == 1
print("ok  Profound staff: Overview and Results, no Configuration, no accounts; clinics never get Results")

v = app.test_client()
login(v, "office@clinic.ca", clinic_pw)
assert v.get("/dashboard/oryx/mississauga").status_code in (302, 403)        # phase 1: clinics can't get in
tok = csrf_of(v.get("/dashboard/login"))
print("ok  clinic accounts are kept out in phase 1")

for _ in range(store.MAX_FAILED):
    login(app.test_client(), "staff@profoundmarketing.com", "nope")
assert login(app.test_client(), "staff@profoundmarketing.com", "staff-password-123").status_code == 401
print("ok  an account locks after repeated wrong passwords")

log = store.read_audit()
actions = {e["action"] for e in log}
assert {"signed in", "sign-in failed", "changed their password", "opened configuration", "opened overview"} <= actions
assert not any("password-123" in json.dumps(e) or admin_pw in json.dumps(e) for e in log)
users_raw = open(os.path.join(ROOT, "dashboard", "users.json")).read()
assert admin_pw not in users_raw and "a-long-new-password" not in users_raw
print("ok  audit log written; no password stored or logged")

# ── Pipeline and Problems ──
write("mississauga", "pipeline_daily.json", {"stages": [{"id": "L", "name": "Lead"}, {"id": "B", "name": "Booked"}],
      "days": {"2026-11-13": {"L": {"cards": 5, "value": 0, "open": 5}}, "2026-11-14": {"L": {"cards": 3, "value": 0, "open": 3},
               "B": {"cards": 2, "value": 500.0, "open": 2}, "GONE": {"cards": 1, "value": 0}}},
      "moves": {"2026-11-13": {}, "2026-11-14": {"L>B": 2}, "2026-09-01": {"L>B": 9}}, "new": {"2026-11-14": 1}})
pp = clinics.pipeline("mississauga", today=date(2026, 11, 14))
rows = {r["name"]: r for r in pp["rows"]}
assert pp["day"] == "2026-11-14" and pp["total"] == 6 and rows["Booked"]["in7"] == 2 and rows["Lead"]["out7"] == 2
assert rows["Booked"]["in30"] == 2 and pp["moves30"] == 2                      # the September move is outside 30 days
assert "Not in the pipeline any more" in rows and pp["new7"] == 1
assert clinics.pipeline("aroma") == {"ready": False}
write("mississauga", "problems.json", {
    "no_details:9": {"kind": "no_details", "text": "No phone and no email", "first": "2026-11-10 09:00:00",
                     "last": "2026-11-14 09:00:00", "count": 2, "patient": {"pat_num": 9, "name": "Zed Secretname"}},
    "failed:x": {"kind": "failed", "text": "od_apt 1: boom", "first": "2026-11-12 09:00:00", "last": "2026-11-12 09:00:00",
                 "count": 1}})
assert clinics.problems("mississauga", names=False)[0]["patient"] == "hidden"
assert clinics.problems("mississauga", names=True)[0]["patient"] == "Zed Secretname"
pg = c.get("/dashboard/oryx/mississauga/pipeline")                           # admin client
assert pg.status_code == 200 and b"Booked" in pg.data
pr = c.get("/dashboard/oryx/mississauga/problems")
assert pr.status_code == 200 and b"Zed Secretname" in pr.data                  # admin: names
s2 = app.test_client(); login(s2, "staff@profoundmarketing.com", "staff-password-123")
# (staff got locked above by the wrong-password test: unlock it)
import time as _t  # noqa: E402
u = json.load(open(os.path.join(ROOT, "dashboard", "users.json")))
u["staff@profoundmarketing.com"]["locked_until"] = None
json.dump(u, open(os.path.join(ROOT, "dashboard", "users.json"), "w"))
s2 = app.test_client(); login(s2, "staff@profoundmarketing.com", "staff-password-123")
sp = s2.get("/dashboard/oryx/mississauga/problems")
assert sp.status_code == 200 and b"Zed Secretname" not in sp.data and b"No phone and no email" in sp.data
assert dapp.can("problems", {"role": "clinic_admin"}) and dapp.can("problems", {"role": "clinic_viewer"})
assert dapp.can("names", {"role": "clinic_viewer"}) and not dapp.can("config", {"role": "clinic_viewer"})
assert dapp.can("names", {"role": "clinic_admin"}) and not dapp.can("names", {"role": "profound_staff"})
acts = [e["action"] for e in store.read_audit()]
assert "opened problems (names shown)" in acts and "opened problems" in acts
write("welland", "pipeline_daily.json", {"stages": [{"id": "T", "name": "Treatment Started"}, {"id": "E", "name": "Existing"}],
      "days": {"2026-11-15": {"T": {"cards": 3, "value": 900.0, "open": 1, "won": 2, "lost": 0, "abandoned": 0,
                                    "value_open": 100.0, "value_won": 800.0, "value_lost": 0.0, "value_abandoned": 0.0},
                              "E": {"cards": 2, "value": 0.0, "open": 2, "won": 0, "lost": 0, "abandoned": 0,
                                    "value_open": 0.0, "value_won": 0.0, "value_lost": 0.0, "value_abandoned": 0.0}}},
      "taken": {"2026-11-15": {"at": "11:42", "cards": 5, "ghl_total": 5}}})
won = clinics.pipeline("welland", status="won")
assert won["total"] == 2 and won["value"] == 800.0 and won["value_known"] and won["at"] == "11:42"
assert [r["name"] for r in clinics.pipeline("welland", status="won", hide_empty=True)["rows"]] == ["Treatment Started"]
assert clinics.pipeline("welland", status="open")["value"] == 100.0
assert clinics.pipeline("welland", status="nonsense")["status"] == "all"
ow = clinics.pipeline("welland", status="won,open")
assert ow["status"] == "open,won" and ow["picked"] == ["open", "won"] and ow["label"] == "Open + Won", ow["status"]
assert ow["total"] == clinics.pipeline("welland", status="open")["total"] + won["total"]
assert ow["value"] == round(clinics.pipeline("welland", status="open")["value"] + won["value"], 2)
assert clinics.pipeline("welland", status="open,won,lost,abandoned")["status"] == "all"
for st in ("open", "won", "open,won", "lost,abandoned"):                # an empty column doesn't hide the total
    assert clinics.pipeline("welland", status=st)["value_known"], st
hrefs = {c["label"]: c["href"] for c in ow["chips"]}
assert hrefs["Won"] == "?status=open" and hrefs["Lost"] == "?status=open,won,lost" and hrefs["All cards"] == "?status=all"
old_snap = clinics.pipeline("mississauga", status="won", today=date(2026, 11, 14))     # an older count: no value by status
assert not old_snap["value_known"]
pg = c.get("/dashboard/opendental/welland/pipeline?status=won&hide=1")
assert pg.status_code == 200 and b"800.00" in pg.data and b"Existing" not in pg.data.split(b'<table class="pipe">')[1]
print("ok  Pipeline (cards per column, moves in 7 / 30 days; filters by status, hide empty columns) and Problems "
      "(names only for admins, every look logged)")

# phase 2: clinic sign-in, once DASHBOARD_CLINIC_ACCESS=1
os.environ["DASHBOARD_CLINIC_ACCESS"] = "1"
write("mississauga", "problems.json", {"no_details:9": {"kind": "no_details", "text": "No phone and no email",
      "first": "2026-11-15 13:00:00", "last": "2026-11-16 14:00:00", "count": 3,
      "patient": {"pat_num": 9, "name": "Front Desk Fixme"}}})
fd = app.test_client()
login(fd, "office@clinic.ca", clinic_pw)
tok = csrf_of(fd.get("/dashboard/password"))
fd.post("/dashboard/password", data={"old": clinic_pw, "new": "front-desk-password-1", "again": "front-desk-password-1",
                                     "csrf": tok})
fp = fd.get("/dashboard/oryx/mississauga/problems")
assert fp.status_code == 200 and b"Front Desk Fixme" in fp.data                  # the front desk sees names to fix
assert fd.get("/dashboard/oryx/mississauga/pipeline").status_code == 200
assert 'id="results"' not in fd.get("/dashboard/oryx/mississauga").get_data(as_text=True)   # Results: Profound only
assert fd.get("/dashboard/oryx/mississauga/config").status_code == 403           # settings: not for the front desk
assert fd.get("/dashboard/opendental/welland/problems").status_code == 404       # never another clinic
assert "Welland" not in fd.get("/dashboard/overview").get_data(as_text=True)
assert any(e["action"] == "opened problems (names shown)" and e["who"] == "office@clinic.ca" for e in store.read_audit())
tok = csrf_of(c.get("/dashboard/users"))
r = c.post("/dashboard/users", data={"action": "add", "email": "admin@welland.ca", "role": "clinic_admin",
                                     "clinic": "welland", "csrf": tok})
assert r.status_code == 200 and b"First password for admin@welland.ca" in r.data
assert json.load(open(os.path.join(ROOT, "dashboard", "users.json")))["admin@welland.ca"]["clinic"] == "welland"
tok = csrf_of(c.get("/dashboard/users"))
assert b"Pick the clinic" in c.post("/dashboard/users", data={"action": "add", "email": "x@y.ca", "role": "clinic_viewer",
                                                              "clinic": "", "csrf": tok}).data
del os.environ["DASHBOARD_CLINIC_ACCESS"]
assert fd.get("/dashboard/oryx/mississauga/problems").status_code == 403         # switched off again: kept out
print("ok  phase 2: the front desk signs in (when switched on), sees its own clinic's Problems with names, "
      "Pipeline, never Results, settings or another clinic; Profound makes clinic accounts")

print("\nALL DASHBOARD TESTS PASSED")

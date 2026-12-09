"""Booking-only clinics ("No practice system", PMS "ghl_only"): the dashboard side. A fake GHL, a local SQLite
vault, nothing real touched.

    python test_ghl_only_dashboard.py

Plan: docs/superpowers/plans/2026-12-01-booking-only-clinics.md (Part 2)
"""
import json
import os
import re
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = tempfile.mkdtemp()
os.environ.update(VAULT_SQLITE=os.path.join(ROOT, "vault.db"), DATABASE_URL="", DATA_ROOT=ROOT, DATA_DIR=ROOT,
                  DASHBOARD_DIR=os.path.join(ROOT, "dashboard"), DASHBOARD_SECRET_KEY="x" * 40,
                  DASHBOARD_INSECURE_COOKIES="1", GHL_APP_CLIENT_ID="app1-x", GHL_APP_CLIENT_SECRET="s",
                  CLINICS="demo", DEMO__GHL_PRIVATE_TOKEN="pt", DEMO__GHL_LOCATION_ID="LOC-DEMO",
                  DEMO__GHL_PIPELINE_ID="P", DEMO__GHL_STAGE_ID_NEW_APPOINTMENT="S", DEMO__WEBHOOK_SECRET="w",
                  DEMO__OPENDENTAL_CUSTOMER_KEY="k")
os.environ.pop("DASHBOARD_CLINICS", None)

import vault  # noqa: E402

os.environ["VAULT_KEY"] = vault.make_key()
import launcher  # noqa: E402

launcher.CHILD_CMD = [sys.executable, "-c", "import time; time.sleep(60)"]
import clinic_registry  # noqa: E402

clinic_registry.install(launcher, os.environ)
from werkzeug.security import generate_password_hash  # noqa: E402

from dashboard import clinics, create_app, store  # noqa: E402
from dashboard import probe as probe_mod  # noqa: E402
import pms  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


LABEL = {"oryx": "Oryx", "opendental": "Open Dental", "ghl_only": "No practice system"}


def probe(cid):
    pre = launcher.env_prefix(cid)
    key = os.environ.get(pre + "CFG_PMS", "opendental")
    return {"system": LABEL[key], "system_key": key, "settings": {}}


clinics.PROBE = probe
clinics.PROBE_TTL = 0
store.add_user("boss@profoundmarketing.com", "profound_admin")
users = json.load(open(os.path.join(ROOT, "dashboard", "users.json")))
for e in users:
    users[e].update(hash=generate_password_hash("pw-123456789"), must_change=False)
json.dump(users, open(os.path.join(ROOT, "dashboard", "users.json"), "w"))
app = create_app()
app.config["TESTING"] = True


def csrf_of(resp):
    m = re.search(r'name="csrf" value="([^"]+)"', resp.get_data(as_text=True))
    return m.group(1) if m else ""


a = app.test_client()
a.post("/dashboard/login", data={"email": "boss@profoundmarketing.com", "password": "pw-123456789",
                                 "csrf": csrf_of(a.get("/dashboard/login"))})

print("--- Task 6: add a clinic, menu, Overview")
check("the probe names a clinic with no practice system 'ghl_only'",
      probe_mod.system_key(pms.capabilities("ghl_only")) == "ghl_only"
      and probe_mod.system_key(pms.capabilities("opendental")) == "opendental"
      and probe_mod.system_key(pms.capabilities("oryx")) == "oryx")
page = a.get("/dashboard/clinics/new").get_data(as_text=True)
check("the Add a clinic form offers 'No practice system'", 'value="ghl_only"' in page and "No practice system" in page)
got = clinic_registry.make_id("x", "ghl_only")
check("a booking-only clinic's id is BK + 6 digits", re.fullmatch(r"bk[1-9]\d{5}", got) is not None)
real_make_id = clinic_registry.make_id
clinic_registry.make_id = lambda name, p: "bk100001"
r = a.post("/dashboard/clinics/new", data={"csrf": csrf_of(a.get("/dashboard/clinics/new")),
                                           "name": "Bright Smile", "pms": "ghl_only"})
e = clinic_registry.get("bk100001") or {}
check("adding it needs only a name (no keys) and goes on to its setup",
      r.status_code == 302 and "/clinics/bk100001/setup" in r.headers.get("Location", "")
      and e.get("pms") == "ghl_only" and e["settings"].get("CFG_PMS") == "ghl_only")
check("its clinic process wouldn't be refused for a missing practice-system key",
      not [m for m in launcher.missing_settings({"CFG_PMS": "ghl_only", "CFG_GHL_AUTH": "app"})
           if "OPENDENTAL" in m or "ORYX" in m or "PMS" in m])
ov = a.get("/dashboard/overview").get_data(as_text=True)
check("the Overview has a 'Booking-only clinics' group with it, and the Open Dental group is unchanged",
      "Booking-only clinics" in ov and "Bright Smile" in ov and "Open Dental clinics" in ov)
block = ov[ov.index("<h3 style=\"margin:0 0 10px\">Booking-only clinics"):]
row = block[block.index("Bright Smile"):block.index("</tr>", block.index("Bright Smile"))]
table = block[:block.index("</table>")]
heads = [re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", h)).strip() for h in re.findall(r"<th[^>]*>(.*?)</th>", table, re.S)]
check("Dec 9: its table shows only what belongs to a clinic without a practice system: Clinic, Status, Open leads, "
      "Problems (no synced-patient or appointment columns, no 'Sync')", heads == ["Clinic", "Status", "Open leads", "Problems"])
check("... so its row has just its 4 cells (no '–' placeholders for synced numbers)",
      row.count("<td") == 3 and row.count('<td class="n">–</td>') <= 1)
check("... and its status note doesn't talk about a sync (it has none): 'its booking service'",
      "sync" not in row.lower() and "its booking service hasn&#39;t reported in" in row)
od = ov[ov.index("Open Dental clinics"):]
od_heads = [re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", h)).strip()
            for h in re.findall(r"<th[^>]*>(.*?)</th>", od[:od.index("</table>")], re.S)]
check("... the Open Dental group keeps all its columns",
      od_heads == ["Clinic", "Sync", "Patients in GHL", "Open leads", "New from marketing", "Existing patients",
                   "Appointments synced", "Problems"])
check("the menu lists it under 'Booking-only clinics'",
      re.search(r"<h4>Booking-only clinics</h4>.*?Bright Smile", ov, re.S) is not None)

print("--- Task 7: tabs, menu links, setup page")
from dashboard import app as appmod  # noqa: E402
from dashboard import golive  # noqa: E402

PIPES = {"pipelines": [{"id": "PIPE-B", "name": "Bookings", "stages": [
    {"id": "ST-NEW", "name": "New Lead", "position": 0}, {"id": "ST-BOOKED", "name": "Appointment Booked", "position": 1}]}]}
CALS = {"calendars": [{"id": "CAL-1", "name": "Online Booking", "teamMembers": [
    {"userId": "U-2", "isPrimary": False}, {"userId": "U-1", "isPrimary": True}]},
    {"id": "CAL-2", "name": "Hygiene", "teamMembers": [{"userId": "U-9"}]},
    {"id": "CAL-3", "name": "Nobody", "teamMembers": []}]}
asked = []


def fake_ghl_get(cid, path, params=None, version=None):
    asked.append((path, version))
    if path == "/opportunities/pipelines":
        return PIPES
    if path == "/calendars/":
        return CALS
    return {}


from dashboard import calendars as _cals  # noqa: E402
USERS = [{"id": "U-1", "name": "Dr. Amal"}, {"id": "U-2", "name": "Front Desk"}, {"id": "U-9", "name": "Hygienist"}]
_cals.ghl_users = lambda cid, loc: USERS
real_status = appmod._ghl_status
appmod._ghl_status = lambda cid: dict(real_status(cid), connected=True, location_id="LOC-B")
appmod._ghl_get = fake_ghl_get
base = "/dashboard/ghl_only/bk100001"
from dashboard import ghl_overview as _gov   # Dec 4: the Overview is read from the clinic's GHL (no thread here)
_gov.FETCH = lambda *a, **k: {"contacts": {}, "events": [], "opps": []}
_real_refresh = _gov.refresh
_gov.refresh = lambda *a, **k: _real_refresh(*a, **dict(k, wait=True))
check("booking-only: its Overview opens (Dec 4: read from its GHL)", a.get(base).status_code == 200)
for path in ("/numbers", "/appointments"):
    r = a.get(base + path)
    check(f"booking-only: the old {path.strip('/')} address goes to its Overview section",
          r.status_code == 302 and r.headers["Location"].endswith("bk100001#" + path.strip("/")))
check("booking-only: the contacts page is not there (404)", a.get(base + "/contacts").status_code == 404)
check("booking-only: 'All Booking-only clinics' page is not there (404)", a.get("/dashboard/ghl_only/").status_code == 404)
pg = a.get(base + "/pipeline")
html = pg.get_data(as_text=True)
tabs = html[html.index('<nav class="tabs"'):html.index("</nav>", html.index('<nav class="tabs"'))]
check("booking-only: the Pipeline page still opens (hidden from the tabs, Dec 2); its tabs: the Overview (Results / "
      "Numbers / Appointments, Dec 4), no Contacts",
      pg.status_code == 200 and ">Pipeline<" not in tabs and ">Contacts<" not in tabs
      and all(w in tabs for w in (">Overview ", ">Results<", ">Numbers<", ">Appointments<")))
ov = a.get("/dashboard/overview").get_data(as_text=True)
check("the menu and the Overview open a booking-only clinic on its first tab, the Overview (Dec 4; Online booking before)",
      ov.count('href="/dashboard/ghl_only/bk100001"') >= 2 and 'href="/dashboard/ghl_only/bk100001/booking"' not in ov
      and 'href="/dashboard/ghl_only/"' not in ov)
check("an Open Dental clinic's pages are unchanged", a.get("/dashboard/opendental/demo").status_code == 200)

setup = a.get("/dashboard/clinics/bk100001/setup").get_data(as_text=True)
check("setup: no booking calendars, no 'Assign bookings to', no 'Create a booking calendar' (Dec 1: each booking "
      "form picks its calendar and team member); the Integration start is back (Dec 4: its Overview counts leads from it)",
      'name="calendar"' not in setup and 'name="ghl_user"' not in setup and "Create a booking calendar" not in setup
      and 'name="INTEGRATION_START"' in setup)
check("setup: no customer key, no preview of a first sync, no import of past appointments",
      "customer key" not in setup.lower() and "Preview the first start" not in setup
      and "Import past appointments" not in setup)
check("setup: no 'Tell the clinic about each booking' card (removed Dec 1: set up in GHL itself)",
      "Tell the clinic about each booking" not in setup)
check("setup: the connection check says it checks GHL only, and the steps are numbered 4 then 5",
      "Reads one appointment from the practice system" not in setup and "Checks GHL" in setup
      and "5. Start" in setup and "6. Start" not in setup)
clinic_registry.update_settings("bk100001", {"CFG_CALENDAR_MAP": json.dumps(
    [{"op": "*", "name": "From a form", "ghl_calendar_id": "CAL-F", "ghl_user_id": "U-1"}])})
tok = csrf_of(a.get("/dashboard/clinics/bk100001/setup"))
r = a.post("/dashboard/clinics/bk100001/pipeline", data={"csrf": tok, "pipeline": "PIPE-B",
                                                         "GHL_STAGE_ID_NEW_APPOINTMENT": "ST-BOOKED",
                                                         "INTEGRATION_START": "2026-11-15"})
st = clinic_registry.get("bk100001")["settings"]
check("setup saves the Integration start of a booking-only clinic (Dec 4)", st.get("CFG_INTEGRATION_START") == "2026-11-15")
check("setup saves just the pipeline and the Appointment Booked column, and leaves the forms' calendars alone",
      st.get("CFG_GHL_PIPELINE_ID") == "PIPE-B" and st.get("CFG_GHL_STAGE_ID_NEW_APPOINTMENT") == "ST-BOOKED"
      and json.loads(st["CFG_CALENDAR_MAP"]) == [{"op": "*", "name": "From a form", "ghl_calendar_id": "CAL-F",
                                                  "ghl_user_id": "U-1"}])
check("the old 'Create a booking calendar' address is gone (404)",
      a.post("/dashboard/clinics/bk100001/calendars/new", data={"csrf": tok}).status_code == 404)
golive._save("bk100001", check={"ok": True, "t": __import__("time").time()})
check("booking-only: starting needs the connection check only (no preview: there's nothing to sync)",
      golive.can_start("bk100001") == "")
golive._save("bk100001", check={})
check("booking-only: still no start without the check", golive.can_start("bk100001") != "")

from dashboard import check as checkmod  # noqa: E402
import config  # noqa: E402
config.PMS = "ghl_only"
checkmod.ITEMS.clear()
checkmod.check_pms(config)
check("the connection check reads no practice system for a booking-only clinic",
      len(checkmod.ITEMS) == 1 and checkmod.ITEMS[0]["ok"] and "booking" in checkmod.ITEMS[0]["detail"].lower())
check("the connection check wants a booking form (its calendar) for a booking-only clinic, and says where to add one",
      checkmod.no_calendar_item(has_pms=False)["ok"] is False and "Online booking" in checkmod.no_calendar_item(False)["detail"]
      and checkmod.no_calendar_item(has_pms=True)["ok"] is True)

print("--- Task 8: Online booking tab + the hours on the GHL calendar")
from dashboard import booking, calendars  # noqa: E402
import requests  # noqa: E402

check("hours -> GHL openHours: our Monday (0) is GHL's 1, Saturday (5) is 6, Sunday (6) is 0; closed days aren't sent",
      calendars.open_hours({"0": [["13:00", "17:00"]], "5": [["09:30", "12:00"], ["13:00", "16:45"]]}) == [
          {"daysOfTheWeek": [1], "hours": [{"openHour": 13, "openMinute": 0, "closeHour": 17, "closeMinute": 0}]},
          {"daysOfTheWeek": [6], "hours": [{"openHour": 9, "openMinute": 30, "closeHour": 12, "closeMinute": 0},
                                           {"openHour": 13, "openMinute": 0, "closeHour": 16, "closeMinute": 45}]}]
      and calendars.open_hours({"6": [["10:00", "14:00"]]})[0]["daysOfTheWeek"] == [0])
puts = []


class PutResp:
    def __init__(self, code):
        self.status_code = code

    def json(self):
        return {"message": "calendar type has no open hours"} if self.status_code >= 400 else {"calendar": {}}


put_code = [200]
requests.put = lambda url, json=None, headers=None, timeout=None, **kw: puts.append((url, json, headers)) or PutResp(put_code[0])
calendars._token = lambda cid: ("https://ghl.test", "TOK")
calendars.set_open_hours("bk100001", "CAL-1", {"1": [["08:00", "12:00"]]})
check("the hours are PUT on the calendar with GHL's calendars API version",
      puts[-1][0] == "https://ghl.test/calendars/CAL-1" and puts[-1][2]["Version"] == "2021-04-15"
      and puts[-1][1] == {"openHours": [{"daysOfTheWeek": [2], "hours": [
          {"openHour": 8, "openMinute": 0, "closeHour": 12, "closeMinute": 0}]}]})

read_chairs = []
booking.CHAIRS = lambda cid: read_chairs.append(cid) or {"chairs": []}
bp = a.get(base + "/booking")
page = bp.get_data(as_text=True)
check("booking-only: the Online booking page opens, without chairs or procedure codes, and reads no practice system",
      bp.status_code == 200 and "Opening hours" in page and "Preferred chair" not in page
      and "Procedure codes" not in page and "Chairs for online booking" not in page and read_chairs == [])
tabs_html = a.get(base + "/pipeline").get_data(as_text=True)
check("booking-only: Profound has no Online booking tab (Dec 7: it's on Setup)", ">Online booking<" not in tabs_html)
bar = tabs_html[tabs_html.index('<nav class="tabs"'):]
bar = bar[:bar.index("</nav>")]
check("booking-only: exactly these tabs, in this order: Overview (Results, Numbers, Appointments), Setup (with Online "
      "booking, Dec 7), Bookings (Pipeline hidden, Dec 2; Overview, Dec 4)",
      "<details" not in bar and "⚙" not in bar and bar.index(">Overview ") < bar.index(">Setup ")
      and re.findall(r'data-tab="([a-z]+)"', bar) == ["overview", "setup", "bookings"])   # (Setup is a menu too, Dec 8)
sp = a.get("/dashboard/clinics/bk100001/setup").get_data(as_text=True)
sbar = sp[sp.index('<nav class="tabs"'):]
sbar = sbar[:sbar.index("</nav>")]
check("booking-only: the Setup page keeps the clinic's tabs, with Setup selected",
      re.findall(r'data-tab="([a-z]+)"', sbar) == ["overview", "setup", "bookings"]
      and re.search(r'class="tabdrop on" data-tab="setup">\s*<a class="tabhead" href="/dashboard/clinics/bk100001/setup"'
                    r'[^>]*aria-current="page"', sbar) is not None)
check("booking-only Setup: the side menu highlights the clinic, not 'Add a clinic' (Dec 1)",
      re.search(r'<a href="/dashboard/clinics/new" class="on">', sp) is None
      and re.search(r'<a class="on" href="/dashboard/ghl_only/bk100001">', sp) is not None)   # (its Overview, Dec 4)
check("'Add a clinic' is the top bar's button (Dec 2), not a side menu item",
      'class="newclinic kebab"' in a.get("/dashboard/clinics/new").get_data(as_text=True)
      and 'href="/dashboard/clinics/new"' not in sp.split('<nav class="side"')[1].split("<main>")[0])
form = {"csrf": csrf_of(a.get(base + "/booking")), "c_name": "Bright Smile", "open_0": "1", "from_0": "13:00",
        "to_0": "17:00", "open_5": "1", "from_5": "13:00", "to_5": "17:00", "t_name_0": "Cleaning", "t_min_0": "60",
        "t_icon_0": "tooth", "step": "60", "notice": "4", "window": "60"}
# Dec 1 (booking forms): the clinic's hours go to the calendars of the forms that use them
clinic_registry.update_settings("bk100001", {"CFG_SCHEDULER_FORMS": json.dumps([
    {"id": "main", "name": "Main", "title": "", "color": "", "types": ["cleaning"],
     "calendar": {"ghl_calendar_id": "CAL-1", "name": "Online Booking", "ghl_user_id": "U-1"}, "hours": None}])})
puts.clear()
r = a.post(base + "/booking", data=form).get_data(as_text=True)
st = clinic_registry.get("bk100001")["settings"]
check("save: the form's hours are saved (Monday and Saturday 1-5 PM)",
      json.loads(st["CFG_SCHEDULER_HOURS"]) == {"0": [["13:00", "17:00"]], "5": [["13:00", "17:00"]]})
check("save: the same hours are set on the GHL booking calendar, once, with only the open days",
      len(puts) == 1 and puts[0][0].endswith("/calendars/CAL-1")
      and [d["daysOfTheWeek"] for d in puts[0][1]["openHours"]] == [[1], [6]])
put_code[0] = 422
form["from_0"] = "14:00"
form["csrf"] = csrf_of(a.get(base + "/booking"))
r = a.post(base + "/booking", data=form).get_data(as_text=True)
st = clinic_registry.get("bk100001")["settings"]
check("GHL refusing: the form's hours are still saved, and the page says GHL's calendar wasn't changed",
      json.loads(st["CFG_SCHEDULER_HOURS"])["0"] == [["14:00", "17:00"]] and "GHL" in r and "calendar type has no open hours" in r)
put_code[0] = 200

print("--- Task 9: the Bookings tab")
import time as _t  # noqa: E402
os.makedirs(os.path.join(ROOT, "bk100001"), exist_ok=True)
soon = _t.strftime("%Y-%m-%dT%H:%M", _t.localtime(_t.time() + 3 * 86400))
gone = _t.strftime("%Y-%m-%dT%H:%M", _t.localtime(_t.time() - 3 * 86400))
json.dump([{"when": gone, "type": "Cleaning", "name": "Old Visit", "at": "2026-11-01 10:00"},
           {"when": soon, "type": "Consultation", "name": "Ann Lee", "at": "2026-12-01 09:00"}],
          open(os.path.join(ROOT, "bk100001", "bookings.json"), "w"))
bk = a.get(base + "/bookings")
page = bk.get_data(as_text=True)
check("booking-only: the Bookings tab lists the online bookings, coming ones first",
      bk.status_code == 200 and "Ann Lee" in page and "Consultation" in page and "Old Visit" in page
      and page.index("Ann Lee") < page.index("Old Visit"))
check("booking-only: the clinic's tabs offer Bookings", ">Bookings<" in a.get(base + "/pipeline").get_data(as_text=True))
check("an Open Dental clinic has no Bookings tab (404)", a.get("/dashboard/opendental/demo/bookings").status_code == 404
      and ">Bookings<" not in a.get("/dashboard/opendental/demo/pipeline").get_data(as_text=True))
check("no bookings yet: a plain sentence, not an error",
      clinics.bookings("nobody") == {"rows": []})

if failed:
    print(f"{failed} failed")
    sys.exit(1)
print("all passed")

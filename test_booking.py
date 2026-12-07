"""Tests for the Online booking tab: python test_booking.py   (needs launcher.py next to it, or in ../la_fix)
No Open Dental, no GHL: the clinics' settings and chairs are stand-ins; the database is a local SQLite file."""
import html
import json
import os
import re
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
if not os.path.exists(os.path.join(HERE, "launcher.py")):
    sys.path.insert(1, os.path.join(os.path.dirname(HERE), "la_fix"))
ROOT = tempfile.mkdtemp()
os.environ.update(VAULT_SQLITE=os.path.join(ROOT, "vault.db"), DATABASE_URL="", DATA_ROOT=ROOT, DATA_DIR=ROOT,
                  DASHBOARD_DIR=os.path.join(ROOT, "dashboard"), DASHBOARD_SECRET_KEY="x" * 40,
                  DASHBOARD_INSECURE_COOKIES="1", DASHBOARD_CLINIC_ACCESS="1", CLINICS="welland",
                  WELLAND__GHL_LOCATION_ID="LOC-W", NEWSMILE__CFG_SCHEDULER_WINDOW_DAYS="30")   # on Render: wins
os.environ.pop("DASHBOARD_CLINICS", None)
import vault  # noqa: E402

os.environ["VAULT_KEY"] = vault.make_key()
import launcher  # noqa: E402
import clinic_registry  # noqa: E402

clinic_registry.install(launcher, os.environ)
clinic_registry.add("newsmile", "New Smile", "opendental", {"CFG_GHL_LOCATION_ID": "LOC-N"},
                    {"OPENDENTAL_CUSTOMER_KEY": "k", "WEBHOOK_SECRET": "w" * 32}, "test")

from werkzeug.security import generate_password_hash  # noqa: E402

from dashboard import booking, clinics, create_app, store  # noqa: E402

CAL = [{"ghl_calendar_id": "G1", "op": 3, "name": "Chair 3"}, {"ghl_calendar_id": "G2", "op": 5},
       {"ghl_calendar_id": "G9", "op": 9, "online": False}]
WELLAND_TYPES = [{"id": "np", "name": "New patient exam", "minutes": 60, "icon": "user-plus", "op": 3,
                  "codes": ["01202"], "extra": "kept"}]


def probe(cid):
    pre = launcher.env_prefix(cid)
    raw_map = os.environ.get(pre + "CFG_CALENDAR_MAP")
    s = {"CALENDAR_MAP": {"secret": False, "value": json.loads(raw_map) if raw_map else (CAL if cid == "welland" else [])}}
    if cid == "welland":
        s.update(SCHEDULER_CLINIC={"secret": False, "value": {"name": "Welland Dental", "phone": "(905) 555-0100",
                                                               "logo": "https://welland.example/logo.png"}},
                 SCHEDULER_TYPES={"secret": False, "value": WELLAND_TYPES},
                 SCHEDULER_HOURS={"secret": False, "value": {"0": [["09:00", "12:00"], ["13:00", "17:00"]],
                                                              "5": [["09:00", "13:00"]]}})
    if cid == "newsmile":
        s["SCHEDULER_OD_SCHEDULE_DAYS"] = {"secret": False, "value": [5]}
    for n in booking.NAMES:
        raw = os.environ.get(pre + "CFG_" + n)
        if raw:
            s[n] = {"secret": False, "value": json.loads(raw)}
    return {"system": "Open Dental", "system_key": "opendental", "settings": s}


clinics.PROBE, clinics.PROBE_TTL = probe, 0
booking.CHAIRS = lambda cid: {"chairs": [{"num": "3", "name": "Hygiene 1", "hidden": False, "prov": "2"},
                                         {"num": "5", "name": "Doctor 2", "hidden": False, "prov": ""},
                                         {"num": "7", "name": "Old room", "hidden": True, "prov": ""}],
                              "providers": [{"num": "1", "name": "Dr A"}, {"num": "2", "name": "Hygienist B"}]}
for email, role, cl in [("boss@profoundmarketing.com", "profound_admin", None),
                        ("staff@profoundmarketing.com", "profound_staff", None),
                        ("admin@welland.ca", "clinic_admin", "welland"), ("desk@welland.ca", "clinic_viewer", "welland"),
                        ("admin@newsmile.ca", "clinic_admin", "newsmile")]:
    store.add_user(email, role, cl)
users = json.load(open(os.path.join(ROOT, "dashboard", "users.json")))
for e in users:
    users[e].update(hash=generate_password_hash("pw-123456789"), must_change=False)
json.dump(users, open(os.path.join(ROOT, "dashboard", "users.json"), "w"))
app = create_app()


def csrf_of(resp):
    m = re.search(r'name="csrf" value="([^"]+)"', resp.get_data(as_text=True))
    return m.group(1) if m else ""


def client(email):
    c = app.test_client()
    c.post("/dashboard/login", data={"email": email, "password": "pw-123456789", "csrf": csrf_of(c.get("/dashboard/login"))})
    return c


def form_of(page):
    """The form's current values, as a browser would send them."""
    out = {}
    for m in re.finditer(r'<input type="(?:hidden|text|number|time)" name="([^"]+)"[^>]*?value="([^"]*)"', page):
        out[m.group(1)] = m.group(2).replace("&#39;", "'").replace("&amp;", "&")
    for m in re.finditer(r'<input type="checkbox" name="([^"]+)" value="1" checked', page):
        out[m.group(1)] = "1"
    for m in re.finditer(r'<select name="([^"]+)">(.*?)</select>', page, re.S):
        sel = re.search(r'<option value="([^"]*)" selected', m.group(2))
        out[m.group(1)] = sel.group(1) if sel else ""
    return out


W = "/dashboard/opendental/welland/booking"
N = "/dashboard/opendental/newsmile/booking"
assert client("desk@welland.ca").get(W).status_code == 403                  # front desk: no
assert client("staff@profoundmarketing.com").get(W).status_code == 403      # Profound staff: no
assert client("admin@welland.ca").get(N).status_code in (403, 404)          # another clinic: no

# ── a Render clinic, Profound admin: current values shown; saving changes nothing, shows what to paste ──
b = client("boss@profoundmarketing.com")
page = b.get(W).get_data(as_text=True)
assert "Online booking" in page and "Hygiene 1" in page and "Doctor 2" in page and "New patient exam" in page
assert 'name="w1f_0" value="09:00"' in page and 'name="w1t_0" value="12:00"' in page    # Monday's two parts: Work 9-12,
assert 'name="ex_from_0" value="12:00"' in page and 'name="ex_to_0" value="13:00"' in page  # the gap excluded (Dec 2),
assert 'name="w2f_0" value="13:00"' in page and 'name="w2t_0" value="17:00"' in page      # Work 1-5 (Dec 7)
assert ">Chair 9<" not in page                                              # not bookable online: not offered
f = form_of(page)
assert f["open_0"] == "1" and f.get("open_5") == "1" and "open_6" not in f and f["t_op_0"] == "3"
r = b.post(W, data=f).get_data(as_text=True)
assert "Settings to put on Render" in r and "WELLAND__CFG_SCHEDULER_TYPES" in r
vals = {k: json.loads(v.replace("&#34;", '"').replace("&quot;", '"')) for k, v in
        re.findall(r"<code>(WELLAND__CFG_\w+)</code></td><td><textarea[^>]*>([^<]*)</textarea>", r)}
assert vals["WELLAND__CFG_SCHEDULER_HOURS"] == {"0": [["09:00", "17:00"]], "5": [["09:00", "13:00"]]}
assert vals["WELLAND__CFG_SCHEDULER_BREAKS"] == {"0": [["12:00", "13:00"]]}  # the same times offered: the gap excluded
assert vals["WELLAND__CFG_SCHEDULER_TYPES"] == WELLAND_TYPES                # nothing lost on the first save
assert vals["WELLAND__CFG_SCHEDULER_CLINIC"] == {"name": "Welland Dental", "phone": "(905) 555-0100",
                                                 "logo": "https://welland.example/logo.png"}
assert "WELLAND__CFG_SCHEDULER_ALERT_EMAILS" not in vals                     # alerts come from GHL workflows
# clinic details: the logo is optional (Remove = no logo), mistakes explained (logo files: test_part4.py)
r = b.post(W, data=dict(f, c_logo_remove="1", c_email="desk@welland.example"))   # "Remove the logo" ticked
vals = {k: json.loads(html.unescape(v)) for k, v in
        re.findall(r"<code>(WELLAND__CFG_\w+)</code></td><td><textarea[^>]*>([^<]*)</textarea>", r.get_data(as_text=True))}
assert vals["WELLAND__CFG_SCHEDULER_CLINIC"] == {"name": "Welland Dental", "phone": "(905) 555-0100",
                                                 "email": "desk@welland.example"}          # no "logo" at all
for change, msg in [({"c_email": "nope"}, "doesn't look right"), ({"c_phone": "call me"}, "may only use")]:
    assert msg in html.unescape(b.post(W, data=dict(f, **change)).get_data(as_text=True)), msg
# Dec 4: the clinic's name, phone and email are optional too (the form then just doesn't show them)
r = b.post(W, data=dict(f, c_name="", c_phone="", c_email="", c_logo_remove="1"))
vals = {k: json.loads(html.unescape(v)) for k, v in
        re.findall(r"<code>(WELLAND__CFG_\w+)</code></td><td><textarea[^>]*>([^<]*)</textarea>", r.get_data(as_text=True))}
assert vals["WELLAND__CFG_SCHEDULER_CLINIC"] == {}, vals.get("WELLAND__CFG_SCHEDULER_CLINIC")
labels = re.findall(r'<span>(Clinic name|Phone|Email) <em>Optional</em></span><input type="text" name="c_(name|phone|email)"',
                    b.get(W).get_data(as_text=True))
assert [x[0] for x in labels] == ["Clinic name", "Phone", "Email"], labels   # each labelled Optional, like Location
page_w = b.get(W).get_data(as_text=True)
assert "Customer Booked Appointment" not in page_w and 'name="alerts"' not in page_w   # Dec 2: that hint is gone
assert vals["WELLAND__CFG_SCHEDULER_STEP_MINUTES"] == 30 and vals["WELLAND__CFG_SCHEDULER_CLOSED_DATES"] == []
assert "WELLAND__CFG_SCHEDULER_TYPES" not in os.environ

# what scheduler.py gets back after envconfig's fix: numbers for days, (open, close) pairs
def fix(v):          # the same rules as envconfig._fix
    if isinstance(v, dict):
        return {int(k) if str(k).isdigit() else k: fix(x) for k, x in v.items()}
    if isinstance(v, list):
        if len(v) == 2 and all(isinstance(x, str) for x in v):
            return tuple(v)
        return [fix(x) for x in v]
    return v
assert fix(vals["WELLAND__CFG_SCHEDULER_HOURS"])[0] == [("09:00", "17:00")]       # read back as scheduler.py does:
assert fix(vals["WELLAND__CFG_SCHEDULER_BREAKS"])[0] == [("12:00", "13:00")]      # 9-5 with 12-1 out = 9-12 and 1-5

# mistakes are explained, and what was typed stays in the boxes
bad = dict(f, w1f_1="18:00", w1t_1="09:00", w2f_1="", w2t_1="", ex_from_1="", ex_to_1="", open_1="1", t_name_1="Cleaning", t_min_1="45")
r = b.post(W, data=bad).get_data(as_text=True)
assert "Tuesday: opening must be before closing" in r and 'value="Cleaning"' in r
for change, msg in [({"t_min_0": "47"}, "steps of 5"), ({"t_op_0": "9"}, "isn't one the booking form"),
                    ({"t_codes_0": "D0120; DROP"}, "isn't a procedure code"), ({"closed": "Dec 25"}, "must look like"),
                    ({"step": "0"}, "between 5 and 120"), ({"t_name_0": ""}, "at least one visit type")]:
    assert msg in html.unescape(b.post(W, data=dict(f, **change)).get_data(as_text=True)), msg

# ── a clinic admin on a Render clinic: sent to Profound, Profound sees it ──
w = client("admin@welland.ca")
f2 = form_of(w.get(W).get_data(as_text=True))
f2.update(t_name_1="Emergency", t_min_1="30", t_icon_1="alert", t_codes_1="D0140, d9110", closed="2026-12-25 2026-12-26")
r = w.post(W, data=f2).get_data(as_text=True)
assert "Sent to Profound" in r and "Settings to put on Render" not in r
req = booking.load_request("welland")
assert req["by"] == "admin@welland.ca" and req["values"]["SCHEDULER_CLOSED_DATES"] == ["2026-12-25", "2026-12-26"]
em = req["values"]["SCHEDULER_TYPES"][1]
assert em == {"id": "emergency", "name": "Emergency", "minutes": 30, "icon": "alert", "codes": ["D0140", "d9110"]}
p = b.get(W).get_data(as_text=True)
assert "admin@welland.ca</b> sent booking changes" in p
assert "WELLAND__CFG_SCHEDULER_CLOSED_DATES" in b.get(W + "?use=request").get_data(as_text=True)

# ── chairs for online booking (GHL calendars): only for clinics added from the dashboard ──
from dashboard import app as dash_app, calendars  # noqa: E402

assert "Chairs: website form &amp; GHL calendars" not in b.get(W).get_data(as_text=True)          # Render clinics: as they are
tok = csrf_of(b.get(W))
assert b.post(W + "/chairs", data={"csrf": tok, "online_3": "1"}).status_code == 404
n = client("admin@newsmile.ca")
page = n.get(N).get_data(as_text=True)
assert "Chairs: website form &amp; GHL calendars" in page and "Connect GHL first" in page
dash_app._ghl_status = lambda cid: {"connected": True, "location_id": "LOC-N"}
made, fail_on = [], [None]


class R:
    def __init__(self, code, body):
        self.status_code, self.body = code, body

    def json(self):
        return self.body


def fake_get(url, params=None, headers=None, timeout=None):
    assert url.endswith("/users/") and params == {"locationId": "LOC-N"} and headers["Authorization"] == "Bearer TOK"
    return R(200, {"users": [{"id": "U1", "name": "Front Desk"}, {"id": "U2", "firstName": "Old", "deleted": True}]})


def fake_post(url, json=None, headers=None, timeout=None):
    assert url.endswith("/calendars/") and headers["Version"] == "2021-04-15" and json["locationId"] == "LOC-N"
    if json["name"] == fail_on[0]:
        return R(422, {"message": "name taken"})
    made.append(json)
    return R(201, {"calendar": {"id": f"CAL-{len(made)}"}})


st0 = clinic_registry.get("newsmile")["settings"]
assert st0["CFG_CALENDAR_MAP"] == "[]" and st0["CFG_GHL_EVENTS"] == "app"          # a new clinic starts with its own
# a dashboard clinic added before that (no list of its own): config.py's built-in list is never shown as its own
vault.update(*clinic_registry.REG, lambda r: dict(r, newsmile=dict(r["newsmile"], settings={
    k: v for k, v in r["newsmile"]["settings"].items() if k != "CFG_CALENDAR_MAP"})))
os.environ["NEWSMILE__CFG_CALENDAR_MAP"] = json.dumps(CAL)                         # e.g. config.py's (Demo's) list
calendars.requests = type("Rq", (), {"get": staticmethod(fake_get), "post": staticmethod(fake_post)})
calendars._token = lambda cid: ("https://ghl.test", "TOK")
page = n.get(N).get_data(as_text=True)
assert "no calendar list of its own yet" in page and 'dot green"></span>linked' not in page
os.environ.pop("NEWSMILE__CFG_CALENDAR_MAP")
assert "Hygiene 1" in page and "Doctor 2" in page and "Old room" not in page and "Front Desk" in page
assert ">Old<" not in page and 'value="2" selected' in page                    # chair 3's own provider preselected
tok = csrf_of(n.get(N))
r = html.unescape(n.post(N + "/chairs", data={"csrf": tok, "online_3": "1"}).get_data(as_text=True))
assert "pick the GHL user" in r and made == []                                    # nothing made without a user
r = html.unescape(n.post(N + "/chairs", data={"csrf": tok, "online_3": "1", "prov_3": "2", "online_5": "1",
                                               "prov_5": "1", "ghl_user": "U1"}).get_data(as_text=True))
assert 'class="saved"' in r and ">Saved</div>" in r, r[:3000]   # Dec 2: just "Saved"
assert [m["name"] for m in made] == ["Hygiene 1", "Doctor 2"] and made[0]["teamMembers"][0]["userId"] == "U1"
cmap = json.loads(clinic_registry.get("newsmile")["settings"]["CFG_CALENDAR_MAP"])
assert cmap == [{"op": 3, "name": "Hygiene 1", "ghl_calendar_id": "CAL-1", "ghl_user_id": "U1", "prov": 2},
                {"op": 5, "name": "Doctor 2", "ghl_calendar_id": "CAL-2", "ghl_user_id": "U1", "prov": 1}], cmap
assert os.environ["NEWSMILE__CFG_CALENDAR_MAP"] == clinic_registry.get("newsmile")["settings"]["CFG_CALENDAR_MAP"]
dash_app._ghl_calendar_names = lambda cid: {"CAL-1": "Hygiene (GHL)"}     # its GHL calendars' own names
page = n.get(N).get_data(as_text=True)
assert 'dot green"></span>linked: Hygiene (GHL)' in page                         # the calendar it's linked to
assert page.count('dot green"></span>linked<') == 1                             # a name GHL didn't give: just "linked"
ed = b.get(N + "/forms/main").get_data(as_text=True)          # (a dashboard clinic: services are on its forms)
assert 'name="svc_op_' in ed and '<option value="5"' in ed.split('name="new_op___i__"')[1].split("</select>")[0]  # both chairs offered now
# unticking keeps the calendar (online: false); saving again makes nothing new
r = n.post(N + "/chairs", data={"csrf": tok, "online_3": "1", "prov_3": "2", "prov_5": "1"}).get_data(as_text=True)
assert len(made) == 2
cmap = json.loads(clinic_registry.get("newsmile")["settings"]["CFG_CALENDAR_MAP"])
assert cmap[1]["online"] is False and cmap[1]["ghl_calendar_id"] == "CAL-2" and cmap[0].get("online") is None
page = n.get(N).get_data(as_text=True)
ed = b.get(N + "/forms/main").get_data(as_text=True)
assert '<option value="5"' not in ed.split('name="new_op___i__"')[1].split("</select>")[0]   # not bookable online any more
# GHL refuses one: the calendars already made are still saved
booking.CHAIRS = (lambda old: lambda cid: dict(old(cid), chairs=old(cid)["chairs"] + [
    {"num": "8", "name": "Ortho", "hidden": False, "prov": ""}, {"num": "9", "name": "Surgery", "hidden": False, "prov": ""}]))(booking.CHAIRS)
fail_on[0] = "Surgery"
r = html.unescape(n.post(N + "/chairs", data={"csrf": tok, "online_3": "1", "online_8": "1", "online_9": "1",
                                               "ghl_user": "U1"}).get_data(as_text=True))
assert "name taken" in r and "Made and saved before the error: Ortho" in r
cmap = json.loads(clinic_registry.get("newsmile")["settings"]["CFG_CALENDAR_MAP"])
assert [x["op"] for x in cmap] == [3, 5, 8]
# a CALENDAR_MAP on Render wins: the card says so and makes nothing
os.environ["NEWSMILE__CFG_CALENDAR_MAP"] = "[]"
clinic_registry._FROM_REGISTRY.discard("NEWSMILE__CFG_CALENDAR_MAP")
r = html.unescape(n.post(N + "/chairs", data={"csrf": tok, "online_9": "1", "ghl_user": "U1"}).get_data(as_text=True))
assert "set on Render, so they're managed there" in r and len(made) == 3
os.environ.pop("NEWSMILE__CFG_CALENDAR_MAP")
clinic_registry.merge_into(os.environ)
assert "saved chairs for online booking" in open(os.path.join(ROOT, "dashboard", "audit.jsonl")).read()
print("ok  chairs for online booking: GHL calendars made and linked for dashboard clinics only; nothing deleted")

# ── a clinic added from the dashboard: saved in its encrypted settings ──
page = n.get(N).get_data(as_text=True)
assert "Visit types" not in page and 'name="t_name_0"' not in page   # services are on its forms (Dec 2)
assert 'name="c_name" maxlength="80" value="New Smile"' in page and "Demo Dental" not in page    # scheduler.py's defaults shown
f3 = form_of(page)
assert "Open Dental schedule" in page and "[5]" not in page and 'name="open_5"' not in page
f3.update(open_4="", w1f_0="10:00")   # (Dec 7: the first work period)
r = n.post(N, data=f3).get_data(as_text=True)
assert "Saved." in r and "Booking form: days ahead is also set on Render" in r
st = clinic_registry.get("newsmile")["settings"]
assert "CFG_SCHEDULER_TYPES" not in st                                          # the tab never writes the services
tok = csrf_of(b.get(N + "/forms/main"))
assert b.post(N + "/forms/main", data={"csrf": tok, "title": "", "all_types": "1", "hours_mode": "clinic",
                                       "svc_op_cosmetic": "3"}).status_code == 302   # a chair picked on the form
st = clinic_registry.get("newsmile")["settings"]
types = json.loads(st["CFG_SCHEDULER_TYPES"])
assert len(types) == 6 and types[0] == {"id": "cosmetic", "name": "Cosmetic Consultation", "minutes": 20, "icon": "tooth", "op": 3}
hrs = json.loads(st["CFG_SCHEDULER_HOURS"])
assert hrs["0"] == [["10:00", "17:00"]] and "4" not in hrs and "5" not in hrs
assert os.environ["NEWSMILE__CFG_SCHEDULER_TYPES"] == st["CFG_SCHEDULER_TYPES"]   # in place for the next start
assert os.environ["NEWSMILE__CFG_SCHEDULER_WINDOW_DAYS"] == "30"                 # Render's value still wins
page = n.get(N).get_data(as_text=True)
assert form_of(page)["w1f_0"] == "10:00" and 'value="3" selected' in b.get(N + "/forms/main").get_data(as_text=True)
log = open(os.path.join(ROOT, "dashboard", "audit.jsonl")).read()
assert "saved online booking settings" in log and "sent online booking changes" in log
shutil.rmtree(ROOT, ignore_errors=True)
print("ok  Online booking: who can open it, current values kept, mistakes explained, Render clinics get lines to paste,")
print("    clinic admins' changes go to Profound, dashboard clinics are saved encrypted (Render still wins)")
print("\nALL ONLINE BOOKING TESTS PASSED")

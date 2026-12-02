"""Tests for the clinic's "Numbers" page and the clinic's own sign-in page (no network, no real clinic).

    python test_numbers.py
"""
import json
import os
import re
import tempfile
from datetime import date

ROOT = tempfile.mkdtemp()
os.environ.update(DATA_ROOT=ROOT, DASHBOARD_DIR=os.path.join(ROOT, "dashboard"),
                  DASHBOARD_SECRET_KEY="n" * 40, DASHBOARD_INSECURE_COOKIES="1",
                  DASHBOARD_CLINICS="mississauga,welland")
os.environ.pop("DASHBOARD_CLINIC_ACCESS", None)

from dashboard import clinics, create_app, store  # noqa: E402
from dashboard import app as dapp  # noqa: E402

PROBES = {
    "mississauga": {"system": "Oryx", "system_key": "oryx", "value_mode": "fees",
                    "settings": {"INTEGRATION_START": {"secret": False, "value": "2026-09-01"},
                                 "CLINIC_NAME": {"secret": False, "value": "Mississauga Smiles Dentistry"}}},
    "welland": {"system": "Open Dental", "system_key": "opendental", "value_mode": "fees", "settings": {}},
}
clinics.PROBE = lambda cid: json.loads(json.dumps(PROBES[cid]))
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
    "C1": {"status": "new", "pat_num": 1, "since": "2026-09-03"},
    "C2": {"status": "new", "pat_num": 2, "since": "2026-10-20"},
    "C3": {"status": "existing", "pat_num": 3}})
write("mississauga", "apt_map.json", {
    "10": {"contact_id": "C1", "datetime": "2026-09-10 09:00:00", "arrived": True, "fee": 200.0},
    "12": {"contact_id": "C2", "datetime": "2026-10-25 09:00:00", "arrived": True, "fee": 1000.0}})
write("mississauga", "production.json", {
    "version": 2, "updated": "2026-11-28T19:55:00", "since": "2026-09-01", "source": "x",
    "days": {"2026-09-15": {"count": 2126, "total": 366368.48}, "2026-10-08": {"count": 2000, "total": 300000.0},
             "2026-10-20": {"count": 140, "total": 45783.82}, "2026-11-03": {"count": 2125, "total": 311479.02}},
    "months": {"2026-09": {"count": 2126, "total": 366368.48}, "2026-10": {"count": 2140, "total": 345783.82},
               "2026-11": {"count": 2125, "total": 311479.02}}})
TODAY = date(2026, 11, 28)          # a Saturday

print("--- 1. the date range: ready-made choices and From/To")
R = clinics.date_range
check("this month", R("this_month", "", "", "2026-09-01", TODAY) == ("2026-11-01", "2026-11-28", "this_month"))
check("last month", R("last_month", "", "", "2026-09-01", TODAY) == ("2026-10-01", "2026-10-31", "last_month"))
check("last 3 months", R("last_3_months", "", "", "2026-09-01", TODAY) == ("2026-09-01", "2026-11-28", "last_3_months"))
check("this year", R("this_year", "", "", "2026-09-01", TODAY) == ("2026-01-01", "2026-11-28", "this_year"))
check("since the start (the default)", R("", "", "", "2026-09-01", TODAY) == ("2026-09-01", "2026-11-28", "all"))
check("From/To", R("custom", "2026-10-18", "2026-10-21", "2026-09-01", TODAY) == ("2026-10-18", "2026-10-21", "custom"))
check("dates typed in while a ready-made choice is picked: those dates win",
      R("this_month", "2026-10-18", "2026-10-21", "2026-09-01", TODAY) == ("2026-10-18", "2026-10-21", "custom"))
check("the ready-made choice's own dates sent back: it stays picked",
      R("last_month", "2026-10-01", "2026-10-31", "2026-09-01", TODAY) == ("2026-10-01", "2026-10-31", "last_month"))
check("From after To: swapped", R("custom", "2026-10-21", "2026-10-18", None, TODAY)[:2] == ("2026-10-18", "2026-10-21"))
check("a To in the future: today", R("custom", "2026-11-01", "2027-02-01", None, TODAY)[:2] == ("2026-11-01", "2026-11-28"))
check("unreadable dates or an unknown choice: since the start",
      R("custom", "soon", "x", "2026-09-01", TODAY)[2] == "all" and R("bogus", "", "", "2026-09-01", TODAY)[2] == "all")
check("no start date: the 1st of the month 5 months back", R("", "", "", None, TODAY)[0] == "2026-06-01")

print("--- 2. the numbers for a range, by month, week or day")
n = clinics.numbers("mississauga", "fees", start="2026-09-01", frm="2026-09-01", to="2026-11-28", group="month")
rows = {r["key"]: r for r in n["rows"]}
check("by month: one row per month", list(rows) == ["2026-09", "2026-10", "2026-11"] and rows["2026-10"]["label"] == "Oct 2026")
check("production per month from the days", rows["2026-10"]["production"] == 345783.82 and rows["2026-10"]["procedures"] == 2140)
check("marketing per month", rows["2026-09"]["marketing"] == 200.0 and rows["2026-10"]["marketing"] == 1000.0
      and rows["2026-10"]["wins"] == 1)
check("totals for the range", n["production"] == round(366368.48 + 345783.82 + 311479.02, 2) and n["procedures"] == 6391
      and n["marketing"] == 1200.0 and n["wins"] == 2)
check("ROI and investment are not known yet (None everywhere)", n["roi"] is None and n["investment"] is None
      and all(r["roi"] is None and r["investment"] is None for r in n["rows"]))
check("when production was last updated", n["production_updated"] == "2026-11-28T19:55:00")
w = clinics.numbers("mississauga", "fees", start="2026-09-01", frm="2026-10-01", to="2026-10-31", group="week")
wk = {r["key"]: r for r in w["rows"]}
check("by week: weeks start on Monday, the first and last cut to the range",
      list(wk) == ["2026-09-28", "2026-10-05", "2026-10-12", "2026-10-19", "2026-10-26"]
      and wk["2026-10-19"]["label"] == "Week of Oct 19")
check("by week: the right week gets each day", wk["2026-10-05"]["production"] == 300000.0
      and wk["2026-10-19"]["production"] == 45783.82 and wk["2026-10-19"]["wins"] == 1
      and wk["2026-10-19"]["marketing"] == 1000.0 and wk["2026-09-28"]["production"] == 0.0)
check("nothing outside the range counts", w["production"] == 345783.82 and w["marketing"] == 1000.0 and w["wins"] == 1)
d = clinics.numbers("mississauga", "fees", start="2026-09-01", frm="2026-10-18", to="2026-10-21", group="day")
dy = {r["key"]: r for r in d["rows"]}
check("by day: every day in the range", list(dy) == ["2026-10-18", "2026-10-19", "2026-10-20", "2026-10-21"]
      and dy["2026-10-20"]["label"] == "Tue Oct 20")
check("by day: the numbers of that day", dy["2026-10-20"]["production"] == 45783.82 and dy["2026-10-20"]["wins"] == 1
      and dy["2026-10-18"]["production"] == 0.0 and d["marketing"] == 0.0)
check("an unknown grouping is by month", clinics.numbers("mississauga", "fees", frm="2026-10-01", to="2026-10-31",
                                                          group="year")["group"] == "month")
check("a day-by-day list over a long range is shown by week instead (no list of hundreds of rows)",
      clinics.numbers("mississauga", "fees", frm="2025-01-01", to="2026-11-28", group="day")["group"] == "week")
write("aroma_old", "production.json", {"months": {"2026-10": {"count": 1, "total": 5.0}}})
o = clinics.numbers("aroma_old", "fees", frm="2026-10-01", to="2026-10-31", group="month")
check("an older production.json (months only): production shows as not known, not $0",
      o["production"] is None and all(r["production"] is None for r in o["rows"]))
x = clinics.numbers("welland", "fees", frm="2026-10-01", to="2026-10-31", group="month")
check("no production.json: production is None, not $0", x["production"] is None)
write("welland", "production.json", {"days": "broken"})
check("a broken production.json is treated as none",
      clinics.numbers("welland", "fees", frm="2026-10-01", to="2026-10-31", group="month")["production"] is None)

check("the clinic's name comes from its CLINIC_NAME setting", clinics.info("mississauga")["name"] == "Mississauga Smiles Dentistry"
      and clinics.info("welland")["name"] == "Welland")

print("--- 3. who may open it")
check("every role may open Numbers (each clinic only its own)", dapp.SCREENS["numbers"] == set(store.ROLES))
check("Results stays Profound-only", dapp.SCREENS["results"] == store.PROFOUND)

app = create_app()


def csrf_of(resp):
    m = re.search(r'name="csrf" value="([^"]+)"', resp.get_data(as_text=True))
    return m.group(1) if m else ""


def sign_in(client, email, pw, path="/dashboard/login"):
    return client.post(path, data={"email": email, "password": pw, "csrf": csrf_of(client.get(path))})


def first_password(client, old, new, path="/dashboard/login"):
    tok = csrf_of(client.get("/dashboard/password"))
    return client.post("/dashboard/password", data={"old": old, "new": new, "again": new, "csrf": tok})


admin_pw = store.add_user("admin@profoundmarketing.com", "profound_admin")
office_pw = store.add_user("office@msd.ca", "clinic_viewer", clinic="mississauga")
a = app.test_client()
sign_in(a, "admin@profoundmarketing.com", admin_pw)
first_password(a, admin_pw, "admin-password-123")
page = a.get("/dashboard/oryx/mississauga/numbers", follow_redirects=True)
text = page.get_data(as_text=True)
check("Profound opens a clinic's Numbers", page.status_code == 200)
check("by default: since the start, by month", "1.0M" in text and "311.5K" in text and "Oct 2026" in text
      and re.search(r'<option value="all" selected', text) and re.search(r'<option value="month" selected', text))
check("shows marketing value and new patients", "1,200" in text)
check("ROI shows as –", re.search(r'id="roi"[^>]*>\s*–\s*<', text) is not None)
check("no patient details or ids on the page", "pat_num" not in text and "C1" not in re.sub(r'value="[^"]*"', "", text))
check("Numbers is in the Overview menu (a section of the Overview page)", 'href="/dashboard/oryx/mississauga#numbers"' in text)
check("phones: a menu button that opens the side menu", re.search(r'<button class="burger"[^>]*aria-controls="sidenav"', text)
      and 'id="sidenav"' in text and 'class="navclose"' in text and "@media (max-width:760px)" in text)
js = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "dashboard", "static", "ui.js")).read()
check("phones: the menu button's script (opens, closes on the shade / Escape / a link)",
      ".burger" in js and "nav-open" in js and "Escape" in js and "aria-expanded" in js)

print("--- 4. choosing dates and grouping on the page")
lm = a.get("/dashboard/oryx/mississauga/numbers?range=custom&from=2026-10-01&to=2026-10-31&by=week", follow_redirects=True).get_data(as_text=True)
check("October by week (fixed dates: the test must not depend on today)", "Week of Oct 19" in lm and "345.8K" in lm and "311.5K" not in lm
      and 'value="2026-10-01"' in lm and re.search(r'<option value="week" selected', lm) is not None)
cd = a.get("/dashboard/oryx/mississauga/numbers?range=all&from=2026-10-18&to=2026-10-21&by=day", follow_redirects=True).get_data(as_text=True)
check("From/To by day: the dates win and From/To is picked", "Tue Oct 20" in cd
      and re.search(r'<option value="custom" selected', cd) is not None)
check("a strange value in the address is harmless",
      a.get("/dashboard/oryx/mississauga/numbers?range=%3Cx%3E&from=%3Cscript%3E&by=%22", follow_redirects=True).status_code == 200)
check("the wrong system for the clinic is 404", a.get("/dashboard/opendental/mississauga/numbers", follow_redirects=True).status_code == 404)
wp = a.get("/dashboard/opendental/welland/numbers", follow_redirects=True).get_data(as_text=True)
check("a clinic without production says so", "isn't available yet" in wp)
check("opening it is in the audit log", any(e["action"] == "opened overview" for e in store.read_audit()))

print("--- 4b. adding an account shows a ready message to send them, with the one-time password")
os.environ["RENDER_EXTERNAL_URL"] = "https://profound-connector.onrender.com"
try:
    tok = csrf_of(a.get("/dashboard/users"))
    added = a.post("/dashboard/users", data={"csrf": tok, "action": "add", "email": "frontdesk@msd.ca",
                                              "role": "clinic_viewer", "clinic": "mississauga"})
    body = added.get_data(as_text=True)
    box = re.search(r'<textarea id="welcome"[^>]*>(.*?)</textarea>', body, re.S)
    msg = box.group(1) if box else ""
    pw_shown = re.search(r"<code>([^<]+)</code>", body)
    check("a message box with a copy button", box is not None and 'data-copy="welcome"' in body)
    check("it names the clinic, the email and the clinic's sign-in address",
          "Mississauga Smiles Dentistry" in msg and "frontdesk@msd.ca" in msg
          and "https://profound-connector.onrender.com/dashboard/login/mississauga" in msg)
    check("it explains the one-time password and changing it",
          "one-time password" in msg and "choose your own password" in msg)
    check("no 'reply to this message' line", "reply to this message" not in msg)
    check("the message box uses the dashboard's colours (dark mode too), not a white box",
          re.search(r"input,select,textarea\{[^}]*background:var\(--panel\);color:var\(--ink\)", body) is not None)
    check("the password itself is in the message (Patrice, Nov 30)", pw_shown is not None and
          f"One-time password: {pw_shown.group(1)}" in msg)
    check("the password is also shown to the admin, once", pw_shown is not None)
    tok = csrf_of(a.get("/dashboard/users"))
    reset = a.post("/dashboard/users", data={"csrf": tok, "action": "reset", "email": "frontdesk@msd.ca"}).get_data(as_text=True)
    rbox = re.search(r'<textarea id="welcome"[^>]*>(.*?)</textarea>', reset, re.S)
    rpw = re.search(r"<code>([^<]+)</code>", reset)
    check("a new first password gets a message too, with the new password and the clinic's address",
          rbox is not None and rpw is not None and f"One-time password: {rpw.group(1)}" in rbox.group(1)
          and "/dashboard/login/mississauga" in rbox.group(1) and rpw.group(1) != pw_shown.group(1))
    tok = csrf_of(a.get("/dashboard/users"))
    staff = a.post("/dashboard/users", data={"csrf": tok, "action": "add", "email": "new@profoundmarketing.com",
                                              "role": "profound_staff"}).get_data(as_text=True)
    sm = re.search(r'<textarea id="welcome"[^>]*>(.*?)</textarea>', staff, re.S)
    check("a Profound account gets the general sign-in address",
          sm is not None and "https://profound-connector.onrender.com/dashboard/login" in sm.group(1)
          and "/dashboard/login/" not in sm.group(1))
    check("no message on a plain visit", 'id="welcome"' not in a.get("/dashboard/users").get_data(as_text=True))
finally:
    os.environ.pop("RENDER_EXTERNAL_URL", None)

print("--- 5. the clinic's own sign-in page")
fd = app.test_client()
lp = fd.get("/dashboard/login/mississauga")
check("shows the clinic's name", lp.status_code == 200 and "Mississauga Smiles Dentistry" in lp.get_data(as_text=True))
check("no menu button on the sign-in page (there's no menu)", 'class="burger"' not in lp.get_data(as_text=True))
check("an unknown clinic is 404", fd.get("/dashboard/login/nope").status_code == 404)
wl = fd.get("/dashboard/login/welland").get_data(as_text=True)
check("every clinic has its page (no CLINIC_NAME: its id as the name)", "<h1>Welland</h1>" in wl)
os.environ["DASHBOARD_CLINIC_ACCESS"] = "1"
try:
    r = sign_in(fd, "office@msd.ca", office_pw, "/dashboard/login/mississauga")
    check("first sign-in still asks for a new password", r.status_code == 302 and "/password" in r.headers["Location"])
    first_password(fd, office_pw, "front-desk-password-9")
    mine = fd.get("/dashboard/oryx/mississauga/numbers", follow_redirects=True)
    check("clinic access open: their own Numbers", mine.status_code == 200)
    check("never another clinic's", fd.get("/dashboard/opendental/welland/numbers", follow_redirects=True).status_code == 404)
    check("still no Results for a clinic", 'id="results"' not in fd.get("/dashboard/oryx/mississauga").get_data(as_text=True))
    home = fd.get("/dashboard/")
    check("a clinic account's home is the Overview", home.status_code == 302
          and home.headers["Location"].endswith("/dashboard/overview"))
    ov = fd.get("/dashboard/overview").get_data(as_text=True)
    check("their Overview shows only their own clinic", "Mississauga Smiles Dentistry" in ov and "Welland" not in ov)
    fd.post("/dashboard/logout", data={"csrf": csrf_of(fd.get("/dashboard/oryx/mississauga/numbers", follow_redirects=True))})
    again = sign_in(fd, "office@msd.ca", "front-desk-password-9", "/dashboard/login/mississauga")
    hop = fd.get(again.headers["Location"]) if again.status_code == 302 else None
    check("signing in on the clinic's page goes to the Overview (through the home page, like every sign-in)",
          hop is not None and hop.status_code == 302 and hop.headers["Location"].endswith("/dashboard/overview"))
    wrong = sign_in(app.test_client(), "office@msd.ca", "nope", "/dashboard/login/mississauga")
    check("a wrong password stays on the clinic's page", wrong.status_code == 401
          and "Mississauga Smiles Dentistry" in wrong.get_data(as_text=True))
finally:
    os.environ.pop("DASHBOARD_CLINIC_ACCESS", None)
closed = app.test_client()
sign_in(closed, "office@msd.ca", "front-desk-password-9", "/dashboard/login/mississauga")
check("clinic access closed: kept out", closed.get("/dashboard/oryx/mississauga/numbers", follow_redirects=True).status_code == 403)
pa = app.test_client()
sign_in(pa, "admin@profoundmarketing.com", "admin-password-123", "/dashboard/login/mississauga")
check("a Profound account signed in on a clinic's page can open that clinic's Numbers",
      pa.get("/dashboard/oryx/mississauga/numbers", follow_redirects=True).status_code == 200)

if failed:
    print(f"{failed} failed")
    raise SystemExit(1)
print("all passed")

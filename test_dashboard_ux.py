"""The dashboard redesign (Dec 17, Patrice):  python test_dashboard_ux.py
Holidays by country / province (holidays.py), Closed dates as chips; double booking per chair (chair_rules.py, on each
form's page); each form's own booking emails (Booking CC / BCC on the contact, the calendars' lists = every form's
together); the Chairs card saved by the page's Save; the preview / import output as a summary; the Running status;
the loading line, button spinners, folding sections, Back button (static/ux.js)."""
import json
import os
import re
import subprocess
import sys
from datetime import date, datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_booking_forms_od_screen.py"), encoding="utf-8").read()
exec(src.split("before = {k: st()[k]")[0])   # an Open Dental clinic (od100001: chairs 3 and 2, CAL-3 / CAL-2)
from werkzeug.datastructures import MultiDict  # noqa: E402
import config  # noqa: E402
import holidays  # noqa: E402
import chair_rules  # noqa: E402
from dashboard import app as dapp, calendars as dcal, custom_values as dcv, output_view, booking as dbooking  # noqa: E402

applied, cv = [], []
dcal.set_booking_alerts = lambda cid, cal, emails, patient=None, profound_sends=False: applied.append((cal, list(emails)))
dcal.team_member_email = lambda cid, cal, user=None: {"CAL-3": "dr.np@welland.ca"}.get(cal, "")
dcv.save_booking_values = lambda cid, cals, alerts, bcc, team, to=None: cv.append((dict(alerts), dict(bcc))) or {}
dapp._ghl_calendar_names = lambda cid: {"CAL-3": "Operatory 1", "CAL-2": "Operatory 2"}
dapp._holiday_region = lambda cid, c: "CA-ON"


def post(path, pairs):
    return a.post(path, data=MultiDict([("csrf", csrf_of(a.get(path)))] + pairs))


FORM = [("title", ""), ("hours_mode", "clinic"), ("type_np-exam", "1"), ("type_emergency-exam", "1"),
        ("svc_op_np-exam", "3"), ("svc_op_emergency-exam", "2")]
FP = base + "/forms/main"

print("--- holidays.py: the dates")
us = {k: d for k, _n, d, _o in holidays.listing("US", 2026)}
on = {k: d for k, _n, d, _o in holidays.listing("CA-ON", 2026)}
qc = {k: d for k, _n, d, _o in holidays.listing("CA-QC", 2026)}
check("US 2026: Thanksgiving Nov 26, Memorial May 25, Labor Sep 7, MLK Jan 19",
      us["thanksgiving"] == date(2026, 11, 26) and us["memorial"] == date(2026, 5, 25)
      and us["labor"] == date(2026, 9, 7) and us["mlk"] == date(2026, 1, 19))
check("US: July 4 2026 is a Saturday, observed Friday July 3", us["independence"] == date(2026, 7, 3))
check("Ontario 2026: Good Friday Apr 3, Victoria May 18, Family Day Feb 16, Civic Aug 3, Thanksgiving Oct 12",
      on["good_friday"] == date(2026, 4, 3) and on["victoria"] == date(2026, 5, 18) and on["family"] == date(2026, 2, 16)
      and on["civic"] == date(2026, 8, 3) and on["thanksgiving"] == date(2026, 10, 12))
check("Canada: Boxing Day 2026 is a Saturday, observed Monday Dec 28 (Christmas stays Friday)",
      on["boxing"] == date(2026, 12, 28) and on["christmas"] == date(2026, 12, 25))
check("Quebec: Saint-Jean-Baptiste, no Family Day; Ontario: no Saint-Jean", "st_jean" in qc and "family" not in qc
      and "st_jean" not in on)
check("Easter 2027 = Mar 28 (Good Friday Mar 26)", dict((k, d) for k, _n, d, _o in holidays.listing("CA-ON", 2027))[
      "good_friday"] == date(2027, 3, 26))
check("the usual ones: Christmas on, Christmas Eve off", "christmas" in holidays.defaults("US")
      and "christmas_eve" not in holidays.defaults("CA-ON"))
check("from GHL's address: US / Canada + province (name or code); unknown: None",
      holidays.region_from("US", "Texas") == "US" and holidays.region_from("CA", "Ontario") == "CA-ON"
      and holidays.region_from("Canada", "QC") == "CA-QC" and holidays.region_from("", "") is None)
up = holidays.upcoming("CA-ON", today=date(2026, 12, 17))
check("the coming year, each holiday once, from today on", up[0][0] == "christmas_eve" and len({r[0] for r in up}) == len(up)
      and all(date(2026, 12, 17) <= r[2] <= date(2027, 12, 18) for r in up))
setting = {"region": "CA-ON", "on": ["christmas", "boxing"]}
check("closed_on: a picked one, the observed day; not a holiday that wasn't picked; nothing set: never",
      holidays.closed_on(date(2026, 12, 28), setting) and not holidays.closed_on(date(2026, 12, 26), setting)
      and not holidays.closed_on(date(2027, 1, 1), setting) and not holidays.closed_on(date(2026, 12, 25), None))

print("--- the booking form: no times on a picked holiday")
import scheduler  # noqa: E402
config.SCHEDULER_HOURS = {d: [("08:00", "17:00")] for d in range(7)}
config.SCHEDULER_CLOSED_DATES = []
config.SCHEDULER_HOLIDAYS = setting
fri = date(2026, 12, 25)
check("Christmas (picked): no times", scheduler._candidates(fri, 30, datetime(2026, 12, 1)) == [])
check("a day that isn't one: times as usual", scheduler._candidates(date(2026, 12, 23), 30, datetime(2026, 12, 1)) != [])
config.SCHEDULER_HOLIDAYS = None
check("no holidays saved: Christmas offered as before (nothing changes until the clinic saves)",
      scheduler._candidates(fri, 30, datetime(2026, 12, 1)) != [])

print("--- double booking, per chair (chair_rules.py)")
config.PREVENT_DOUBLE_BOOKING = True
config.DOUBLE_BOOK_OPS = None
check("not set: the clinic's one old switch (on = no chair)", not chair_rules.double_ok(3) and chair_rules.any_guarded())
config.PREVENT_DOUBLE_BOOKING = False
check("...the old switch off: every chair", chair_rules.double_ok(3) and chair_rules.double_ok("2"))
_map, config.CALENDAR_MAP = config.CALENDAR_MAP, [{"op": 2, "ghl_calendar_id": "A"}, {"op": 3, "ghl_calendar_id": "B"}]
config.DOUBLE_BOOK_OPS = ["3"]
check("a list: of the chairs on the form page, only those (whatever the old switch says)", chair_rules.double_ok(3) and not chair_rules.double_ok(2))
config.DOUBLE_BOOK_OPS = '["2"]'
check("...also as text (JSON)", chair_rules.double_ok(2) and not chair_rules.double_ok(3))
config.DOUBLE_BOOK_OPS, config.PREVENT_DOUBLE_BOOKING = None, True
config.CALENDAR_MAP = _map

import calendar_sync  # noqa: E402


class OD:
    def __init__(self, op):
        self.op = op

    def get_appointment(self, n):
        return {"AptNum": n, "AptStatus": "Scheduled", "Op": self.op, "PatNum": 9, "AptDateTime": "2099-01-05 10:00:00",
                "Pattern": "XXXXXX"}


seen = []
real_overlaps = calendar_sync._active_overlaps
calendar_sync._active_overlaps = lambda od, s, e, ignore_apt=None: seen.append(ignore_apt) or []
config.DOUBLE_BOOK_OPS = ["3"]
calendar_sync.od_overlap_guard(51, OD(3), None)
calendar_sync.od_overlap_guard(52, OD(2), None)
check("the Open Dental clean-up: a chair that allows it is left alone; another chair is still checked", seen == [52])
calendar_sync._active_overlaps = real_overlaps
config.DOUBLE_BOOK_OPS = None

print("--- the booking's Booking CC / Booking BCC (each form's own emails)")
import booking_bcc  # noqa: E402
import ghl_auth  # noqa: E402
booking_bcc.profound_for = lambda cid: ["team@profound.test"]
ghl_auth.clinic = lambda: "od100001"
config.SCHEDULER_FORMS = [{"id": "main", "alerts": {"CAL-3": {"cc": ["f1@x.ca"], "bcc": []}}},
                          {"id": "f2", "alerts": {"CAL-3": {"cc": ["f2@x.ca"], "bcc": ["boss@x.ca"]},
                                                  "CAL-2": {"cc": ["f2b@x.ca"], "bcc": []}}},
                          {"id": "f3"}]
config.GHL_BOOKING_ALERTS = {"CAL-3": ["f1@x.ca", "f2@x.ca"]}
config.GHL_BOOKING_BCC = {"CAL-3": ["boss@x.ca"]}
from flask import Flask  # noqa: E402
fl = Flask("t")


def fields(fid, cals):
    with fl.test_request_context():
        scheduler._use_form(fid)
        return scheduler._alert_fields(cals)


check("Form 1: only its CC; BCC only the Profound team", fields("main", ["CAL-3"]) == {
      "Booking CC": "f1@x.ca", "Booking BCC": "team@profound.test"})
check("Form 2, same chair: only its own CC and BCC (+ Profound)", fields("f2", ["CAL-3"]) == {
      "Booking CC": "f2@x.ca", "Booking BCC": "boss@x.ca, team@profound.test"})
check("a family on two chairs (one email): both chairs' lists of that form, each once",
      fields("f2", ["CAL-3", "CAL-2", "CAL-3"])["Booking CC"] == "f2@x.ca, f2b@x.ca")
check("a form never saved with its own: the calendar's lists (every form's together)", fields("f3", ["CAL-3"]) == {
      "Booking CC": "f1@x.ca, f2@x.ca", "Booking BCC": "boss@x.ca, team@profound.test"})
s_src = open(os.path.join(HERE, "scheduler.py"), encoding="utf-8").read()
check("both booking paths and the family email write them", s_src.count("cal_id=cal") == 2
      and "**_alert_fields(gcals.get(k, []))" in s_src)
config.SCHEDULER_FORMS, config.GHL_BOOKING_ALERTS, config.GHL_BOOKING_BCC = [], {}, {}

print("--- Setup: Closed dates")
page = a.get(base).get_data(as_text=True)
closed = page[page.index('id="closed"'):].split('id="rules"')[0]
check("holidays: the picked ones as pills, the full list under 'Choose holidays', every region there (one shown)",
      'data-holpills' in closed and '<details class="holpick">' in closed and 'data-holset="CA-ON"' in closed
      and re.search(r'data-holset="US"[^>]*hidden', closed) is not None and 'name="hol_CA-ON_christmas"' in closed)
check("never saved: the usual ones ticked, and it says they apply once saved", re.search(
      r'name="hol_CA-ON_christmas" value="1" checked', closed) is not None and re.search(
      r'name="hol_CA-ON_christmas_eve" value="1" checked', closed) is None and "They apply once you Save" in closed)
check("other days: chips (one hidden box each) and a date to add", 'data-cdates' in closed and 'data-adddate' in closed
      and 'name="closed_shown"' in closed)
rules = [("c_name", "Welland"), ("open_0", "1"), ("from_0", "09:00"), ("to_0", "17:00"), ("step", "30"), ("notice", "4"),
         ("window", "60"), ("hol_shown", "1"), ("closed_shown", "1"), ("hol_region", "US"), ("hol_US_christmas", "1"),
         ("hol_US_thanksgiving", "1"), ("hol_CA-ON_boxing", "1"), ("closed_d", "2027-03-02"), ("closed_d", "2026-12-31"),
         ("closed_d", "2026-12-31")]
r = post(base, rules)
check("saved: the region picked and only its ticked holidays (another region's ticks ignored); days sorted, once",
      r.status_code == 200 and json.loads(st()["CFG_SCHEDULER_HOLIDAYS"]) == {"region": "US", "on": ["christmas", "thanksgiving"]}
      and json.loads(st()["CFG_SCHEDULER_CLOSED_DATES"]) == ["2026-12-31", "2027-03-02"])
page = a.get(base).get_data(as_text=True)
check("shown back: US picked, its ticks, the days as chips", re.search(r'<option value="US" selected', page) is not None
      and re.search(r'name="hol_US_christmas" value="1" checked', page) is not None
      and re.search(r'name="hol_US_memorial" value="1" checked', page) is None
      and 'value="2026-12-31"' in page and "Thu, Dec 31, 2026" in page and "They apply once you Save" not in page)
r = post(base, [x for x in rules if x[0] != "closed_d"] + [("closed_d", "Dec 25")])
check("a day that isn't a date: refused, nothing changed", "must look like" in r.get_data(as_text=True)
      and json.loads(st()["CFG_SCHEDULER_CLOSED_DATES"]) == ["2026-12-31", "2027-03-02"])
r = post(base, [x for x in rules if x[0] != "hol_region"])
check("no country sent (an older page): the holidays left as they were", r.status_code == 200
      and json.loads(st()["CFG_SCHEDULER_HOLIDAYS"])["region"] == "US")
r = post(base, [x for x in rules if x[0] != "hol_region"] + [("hol_region", "MARS")])
check("a country / province that isn't on the list: refused", "country / province" in r.get_data(as_text=True))
old_page = [x for x in rules if x[0] not in ("closed_shown", "closed_d", "hol_shown", "hol_region")
            and not x[0].startswith("hol_")] + [("closed", "2027-01-04, 2027-01-05")]
r = post(base, old_page)
check("an older page's text line still saves the days", json.loads(st()["CFG_SCHEDULER_CLOSED_DATES"]) == [
      "2027-01-04", "2027-01-05"])
check("Booking rules: no clinic-wide 'Allow double booking' any more", 'name="double"' not in page)


def nesting(html):
    """Each element's id -> the ids/classes of the elements around it, as a browser builds them (an extra </div> shows)."""
    from html.parser import HTMLParser
    void = {"input", "br", "img", "meta", "link", "hr", "source", "col", "area", "base", "wbr", "embed", "param", "track"}
    stack, where = [], {}

    class P(HTMLParser):
        def handle_starttag(self, t, at):
            at = dict(at)
            if at.get("id"):
                where[at["id"]] = [x for x in stack]
            if t not in void:
                stack.append((t, at.get("id") or (at.get("class") or "").split(" ")[0]))

        def handle_endtag(self, t):
            for i in range(len(stack) - 1, -1, -1):
                if stack[i][0] == t:
                    del stack[i:]
                    break
    P().feed(html)
    return {k: [n for _t, n in v] for k, v in where.items()}


nest = nesting(page)
check("(Dec 17 bug) every Setup booking card stays inside the page's form and its layout (no stray </div>)",
      all("bkform" in nest.get(x, []) for x in ("details", "hours", "closed", "rules", "forms", "alerts")))
check("(Dec 17) Forms under Clinic details, before Opening hours", page.index('id="details"') < page.index('id="forms"')
      < page.index('id="hours"') < page.index('id="closed"') < page.index('id="rules"') < page.index('id="alerts"'))
check("(Dec 17) the Profound team's card is titled for what it holds", ">Profound team copy</h3>" in page
      and ">Booking emails</h3>" not in page)

print("--- Setup: Chairs saved by the page's Save")
dapp._calendar_card = lambda *x, **k: {"rows": [{"num": "3", "name": "New Patient", "online": True, "prov": "", "linked": True,
                                                 "ghl_name": "Operatory 1"},
                                                {"num": "2", "name": "Post-OP", "online": False, "prov": "", "linked": False,
                                                 "ghl_name": ""}],
                                       "providers": [], "users": [], "inherited": False, "blocked": "", "location_id": "LOC"}
page = a.get(base).get_data(as_text=True)
chairs = page[page.index('id="chairs"'):page.index('id="forms"')]   # up to the Forms card after it
check("(Dec 17) Chairs right under Clinic details, inside the page's form, then Forms",
      page.index('id="details"') < page.index('id="chairs"') < page.index('id="forms"')
      and "bkform" in nesting(page).get("chairs", []))
check("no 'Save chairs' button; its boxes belong to the page's form", "Save chairs" not in chairs
      and 'name="online_3" value="1" form="bkform" checked' in chairs and 'name="chairs_shown" value="1" form="bkform"' in chairs
      and "<form" not in chairs.rsplit("<form", 1)[0] and 'data-fold="chairs"' in chairs)
saved_chairs = []
dcal.save = lambda cid, c, ch, form, loc, who: saved_chairs.append(dict(form)) or ([], [], None)
r = post(base, [x for x in rules] + [("chairs_shown", "1"), ("online_3", "1"), ("online_2", "1")])
check("the page's Save saves the chairs too", r.status_code == 200 and saved_chairs
      and saved_chairs[-1].get("online_2") == "1")
saved_chairs.clear()
post(base, rules)
check("...not when the card wasn't on the page", saved_chairs == [])
dcal.save = lambda cid, c, ch, form, loc, who: ([], [], "GHL said no")
r = post(base, rules + [("chairs_shown", "1")])
check("a chair problem is said on the page (everything else saved)", "Chairs: GHL said no" in r.get_data(as_text=True))
dapp._calendar_card = lambda *x, **k: None

print("--- Setup: Booking emails = the Profound team; each calendar's on the forms")
alerts = page[page.index('id="alerts"'):].split("</section>")[0]
check("this card: the Profound team only, and where the rest is", "set on each form" in alerts
      and "Profound team" in alerts and 'name="alerts_' not in alerts and 'name="bcc_CAL' not in alerts)

print("--- the form's page: Back, its chairs, double booking, booking emails")
ed = a.get(FP).get_data(as_text=True)
check("a Back button to where the forms are", re.search(r'<a class="backlink" href="[^"]*#form-main">', ed) is not None)
fem = ed[ed.index('id="femails"'):]
check("each chair bookable online: its name, its GHL calendar, the double-booking switch, To / CC / BCC",
      "<b>New Patient</b>" in fem and "GHL: Operatory 1" in fem and 'name="dbl_3"' in fem and 'name="dbl_2"' in fem
      and "dr.np@welland.ca" in fem and 'name="fcc_CAL-3"' in fem and 'name="fbcc_CAL-2"' in fem)
check("a calendar whose team member can't be read: says so", "couldn&#39;t be read from GHL" in fem or "couldn't be read" in fem)
applied.clear()
cv.clear()
r = post(FP, FORM + [("falerts_shown", "1"), ("fcc_CAL-3", "Front@Welland.ca"), ("fcc_CAL-3", ""), ("fbcc_CAL-3", "boss@x.ca"),
                     ("fcc_CAL-2", ""), ("fbcc_CAL-2", ""), ("dbl_shown", "1"), ("dbl_3", "1")])
forms = json.loads(st()["CFG_SCHEDULER_FORMS"])
main = next(x for x in forms if x["id"] == "main")
check("saved on the form: each calendar's CC / BCC (empty boxes ignored, lower-case)", r.status_code == 302
      and main.get("alerts") == {"CAL-3": {"cc": ["front@welland.ca"], "bcc": ["boss@x.ca"]}, "CAL-2": {"cc": [], "bcc": []}})
check("the chairs that allow double booking: saved for the clinic", json.loads(st()["CFG_DOUBLE_BOOK_OPS"]) == ["3"])
check("...with the chairs the page showed, so every other chair keeps the clinic's own switch (Dec 28)",
      json.loads(st()["CFG_DOUBLE_BOOK_CHAIRS"]) == ["2", "3"])
check("the calendars' own lists (for the workflow's custom values until it reads the booking's): this form's",
      json.loads(st()["CFG_GHL_BOOKING_ALERTS"]).get("CAL-3") == ["front@welland.ca"]
      and json.loads(st()["CFG_GHL_BOOKING_BCC"]).get("CAL-3") == ["boss@x.ca"] and ("CAL-3", ["front@welland.ca"]) in applied
      and cv != [])
ed = a.get(FP).get_data(as_text=True)
check("shown back: the emails in their boxes, Operatory 1's switch on, Post-OP's off",
      re.findall(r'name="fcc_CAL-3"[^>]*value="([^"]*)"', ed) == ["front@welland.ca"]
      and re.search(r'name="dbl_3" value="1" checked', ed) is not None and re.search(r'name="dbl_2" value="1" checked', ed) is None)
r = post(FP, FORM + [("falerts_shown", "1"), ("fcc_CAL-3", "ok@x.ca"), ("fcc_CAL-3", "not-an-email"), ("dbl_shown", "1")])
body = r.get_data(as_text=True)
check("a wrong email: refused (named), nothing saved, what was typed kept in its boxes", r.status_code == 200
      and "not-an-email" in body and json.loads(st()["CFG_DOUBLE_BOOK_OPS"]) == ["3"]
      and re.findall(r'name="fcc_CAL-3"[^>]*value="([^"]*)"', body) == ["ok@x.ca", "not-an-email"])
r = post(FP, FORM)
main = next(x for x in json.loads(st()["CFG_SCHEDULER_FORMS"]) if x["id"] == "main")
check("an older page without the section: the form's emails and the chairs left as they were",
      main["alerts"]["CAL-3"]["cc"] == ["front@welland.ca"] and json.loads(st()["CFG_DOUBLE_BOOK_OPS"]) == ["3"])
clinic_registry.update_settings("od100001", {"CFG_DOUBLE_BOOK_OPS": "null", "CFG_PREVENT_DOUBLE_BOOKING": "false"})
ed = a.get(FP).get_data(as_text=True)
check("a clinic still on its one old switch (on): every chair shown allowed",
      re.search(r'name="dbl_3" value="1" checked', ed) is not None and re.search(r'name="dbl_2" value="1" checked', ed) is not None)
post(FP, FORM + [("dbl_shown", "1"), ("dbl_2", "1")])
check("...saving switches one off: the others keep it", json.loads(st()["CFG_DOUBLE_BOOK_OPS"]) == ["2"])

def on(html, name):
    return re.search(r'name="%s" value="1" checked' % name, html) is not None


print("--- (Dec 28, Aroma) the chair's second switch: patients only see free times")
ed = a.get(FP).get_data(as_text=True)
check("each chair has it, off until somebody switches it on", 'name="free_2"' in ed and 'name="free_3"' in ed
      and 'name="free_shown" value="1"' in ed and not on(ed, "free_2") and not on(ed, "free_3")
      and "CFG_ONLINE_FREE_OPS" not in st())
post(FP, FORM + [("dbl_shown", "1"), ("dbl_2", "1"), ("free_shown", "1")])
check("a Save without touching it changes nothing", not json.loads(st().get("CFG_ONLINE_FREE_OPS") or "null"))
post(FP, FORM + [("dbl_shown", "1"), ("dbl_2", "1"), ("free_shown", "1"), ("free_2", "1")])
check("switched on: saved for the clinic, double booking kept", json.loads(st()["CFG_ONLINE_FREE_OPS"]) == ["2"]
      and json.loads(st()["CFG_DOUBLE_BOOK_OPS"]) == ["2"])
ed = a.get(FP).get_data(as_text=True)
check("...shown back on that chair only", on(ed, "free_2") and not on(ed, "free_3"))
post(FP, FORM + [("dbl_shown", "1"), ("dbl_2", "1")])
check("...an older page without the switch leaves it", json.loads(st()["CFG_ONLINE_FREE_OPS"]) == ["2"])
r = post(FP, FORM + [("falerts_shown", "1"), ("fcc_CAL-3", "not-an-email"), ("dbl_shown", "1"), ("free_shown", "1"), ("free_3", "1")])
body = r.get_data(as_text=True)
check("...a page that is refused: nothing saved, what was switched is kept on the page",
      r.status_code == 200 and json.loads(st()["CFG_ONLINE_FREE_OPS"]) == ["2"] and on(body, "free_3") and not on(body, "free_2"))
post(FP, FORM + [("dbl_shown", "1"), ("dbl_2", "1"), ("free_shown", "1")])
check("...switched off again", json.loads(st()["CFG_ONLINE_FREE_OPS"]) == [])
import dashboard.booking as dbk  # noqa: E402
check("a value also set on Render is noticed, like the other booking settings", "ONLINE_FREE_OPS" in dbk.NAMES)
check("the activity log names it", __import__("dashboard.ui", fromlist=["x"]).setting_label("ONLINE_FREE_OPS")
      == "Chairs where patients only see free times")
check("the activity log names the new settings", __import__("dashboard.ui", fromlist=["x"]).setting_label(
      "DOUBLE_BOOK_OPS") == "Chairs that allow double booking" and __import__("dashboard.ui", fromlist=["x"]).setting_label(
      "SCHEDULER_HOLIDAYS") == "Holidays")

print("--- the preview / import output as a summary")
OUT = """[2026-12-14 14:53:02] GHL sign-in: using the Connect GHL token (renewed by itself).
First-run preview for "od230196"   GHL location HbEcv6yEQtfVJEqIf7rJ   timezone America/Toronto
  CARDS_FOR_EXISTING_PATIENTS = True   PREVENT_DOUBLE_BOOKING = True
  Nothing is changed anywhere.

A. What the first start reads
------------------------------------------------------------------------------
     116  cards that really are in the pipeline
B. Open Dental -> GHL: contacts and cards
------------------------------------------------------------------------------
  by status: Scheduled 1
       1  existing GHL contacts updated
       0    ... of which the GHL phone would be REPLACED by Open Dental's
  !! PREVENT_DOUBLE_BOOKING is ON: overlapping appointments WOULD be moved
"""
v = output_view.summarize(OUT)
check("the top: in words, no settings, no ids", [x["text"] for x in v["intro"]] == [
      "Signed in to GHL", "Time zone: America/Toronto", "Nothing is changed anywhere."]
      and "HbEcv6" not in json.dumps(v) and "od230196" not in json.dumps(v))
check("sections with their numbers; a sub-line marked; a zero marked", [s["title"] for s in v["sections"]] == [
      "What the first start reads", "Open Dental → GHL: contacts and cards"]
      and v["sections"][0]["rows"] == [{"n": "116", "label": "cards that really are in the pipeline", "sub": False,
                                        "warn": False, "zero": False}]
      and v["sections"][1]["rows"][2]["sub"] and v["sections"][1]["rows"][2]["zero"]
      and v["sections"][1]["rows"][2]["label"].startswith("of which"))
check("a warning: marked, its setting name in words", v["sections"][1]["rows"][3]["warn"]
      and "the double-booking clean-up is ON" in v["sections"][1]["rows"][3]["text"]
      and "PREVENT_DOUBLE_BOOKING" not in json.dumps(v))
check("nothing printed yet: empty", output_view.summarize("") == {"intro": [], "sections": []})
from dashboard import golive  # noqa: E402
golive.job = lambda cid: {"kind": "preview", "state": "done", "code": 0, "at": "x", "by": "fadi", "args": [],
                          "ended": "y"}
golive.output = lambda cid: OUT
sp = a.get("/dashboard/clinics/od100001/setup").get_data(as_text=True)
check("the Setup page: the preview's summary, the full log under 'Show the full log'", 'class="ov-secs"' in sp
      and "Show the full log" in sp and "<pre>" in sp)
golive.job = lambda cid: {"kind": "import", "state": "running", "at": "x", "by": "fadi", "args": ["--apply", "--limit", "3"]}
sp = a.get("/dashboard/clinics/od100001/setup").get_data(as_text=True)
check("a job running: 'Working on it…' with a moving line, naming the step", "Working on it…" in sp
      and 'class="jobbar"' in sp and "The test on 3 patients is running" in sp)
golive.job = lambda cid: {"kind": "import", "state": "running", "at": "x", "by": "fadi", "args": []}
check("...the dry run named too", "The dry run is running" in a.get("/dashboard/clinics/od100001/setup").get_data(as_text=True))

print("--- the Running status, folding, the loading line, spinners")
import clinic_registry as _cr  # noqa: E402
run_before = _cr.running
_cr.running = lambda cid: True
sp = a.get("/dashboard/clinics/od100001/setup").get_data(as_text=True)
check("running: a green 'Running' status with the 4 steps ticked, not a progress bar", 'class="card runst"' in sp
      and ">Running<" in sp and sp.count('class="tick"') == 4 and "Step 4 of 4" not in sp)
_cr.running = run_before
check("the big sections can fold (arrow on the title)", all(f'data-fold="{x}"' in sp for x in (
      "pipeline", "check", "details", "hours", "closed", "rules", "forms", "alerts"))
      and 'data-fold="services"' in ed and 'data-fold="emails"' in ed)
base_html = open(os.path.join(HERE, "dashboard", "templates", "dash_base.html"), encoding="utf-8").read()
check("every page: the loading line and ux.js", '<div id="loadbar"' in base_html and "filename='ux.js'" in base_html)
check("the arrow: filled blue while open, outlined when folded",
      ".foldbtn{margin-left:auto;flex:none;width:34px;height:34px;border-radius:10px;border:1px solid var(--accent);"
      "background:var(--accent);color:var(--btn-ink)" in base_html
      and ".folded .foldbtn{background:var(--accent-soft);color:var(--accent)}" in base_html)
ux = os.path.join(HERE, "dashboard", "static", "ux.js")
run = r"""
var listeners = {}, wl = {}, store = {};
var bar = {cls: {}, classList: {add: function(c){ bar.cls[c] = 1; }, remove: function(c){ delete bar.cls[c]; },
           contains: function(c){ return !!bar.cls[c]; }}, offsetWidth: 1};
function el(tag, attrs){ var e = {tag: tag, attrs: attrs || {}, children: [], cls: {}, textContent: "",
  getAttribute: function(n){ return this.attrs[n]; }, setAttribute: function(n, v){ this.attrs[n] = v; },
  removeAttribute: function(n){ delete this.attrs[n]; }, hasAttribute: function(n){ return n in this.attrs; },
  appendChild: function(c){ this.children.push(c); c.parentNode = this; return c; },
  addEventListener: function(t, f){ (this.l = this.l || {})[t] = f; },
  classList: null, closest: function(){ return null; }, querySelector: function(){ return null; }};
  e.classList = {add: function(c){ e.cls[c] = 1; }, remove: function(c){ delete e.cls[c]; }, contains: function(c){ return !!e.cls[c]; },
                 toggle: function(c, on){ if (on) e.cls[c] = 1; else delete e.cls[c]; }}; return e; }
var head = el("h3"); head.textContent = "Opening hours";
var card = el("div", {"data-fold": "hours"}); card.id = "hours";
card.querySelector = function(s){ return s.indexOf(":scope") === 0 ? head : null; };
var btnSent = el("button");
var document = {getElementById: function(id){ return id === "loadbar" ? bar : null; },
  querySelectorAll: function(s){ return s === "[data-fold]" ? [card] : (s === "button.busy" ? [btnSent] : []); },
  createElement: function(t){ return el(t); }, addEventListener: function(t, f){ (listeners[t] = listeners[t] || []).push(f); }};
var window = {addEventListener: function(t, f){ (wl[t] = wl[t] || []).push(f); }};
var location = {pathname: "/dashboard/clinics/x/setup", hash: "", host: "h", search: ""};
var localStorage = {getItem: function(k){ return store[k] || null; }, setItem: function(k, v){ store[k] = v; },
                    removeItem: function(k){ delete store[k]; }};
var setTimeout = function(f){ f(); };
""" + open(ux, encoding="utf-8").read() + r"""
var r = [];
var b = head.children[0];
r.push(!!b && b.attrs["aria-expanded"] === "true");
head.l.click({target: {closest: function(s){ return s === ".foldbtn" ? b : null; }}});
r.push(card.cls.folded === 1, b.attrs["aria-expanded"] === "false", store["fold:/dashboard/clinics/x/setup:hours"] === "1");
listeners.submit.forEach(function(f){ f({defaultPrevented: false, submitter: btnSent, target: {}}); });
r.push(bar.cls.on === 1, btnSent.cls.busy === 1);
wl.pageshow.forEach(function(f){ f({}); });
r.push(!bar.cls.on, !btnSent.cls.busy);
console.log(JSON.stringify(r));
"""
got = subprocess.run(["node", "-e", run], capture_output=True, text=True)
check("ux.js: the arrow folds a section and the browser remembers it; a Save shows the line and the button's spinner; "
      "Back gives both back", got.stdout.strip() == "[true,true,true,true,true,true,true,true]" or print(got.stdout, got.stderr[-400:]))
check("ux.js runs in a page without those features (older tests' fake pages) without breaking",
      subprocess.run(["node", "-e", "var document = {addEventListener: function(){}}; var window = {};\n"
                      + open(ux, encoding="utf-8").read()], capture_output=True, text=True).returncode == 0)
prep = open(os.path.join(HERE, "prepare_deploy.py"), encoding="utf-8").read()
check("holidays.py and chair_rules.py go to Render", '"holidays.py"' in prep and '"chair_rules.py"' in prep)

print("\n" + ("all passed" if not failed else f"{failed} FAILED"))
sys.exit(1 if failed else 0)

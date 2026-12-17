"""Booking alerts (Dec 7): each calendar shows its default email (its team member's, read from GHL), and the
Profound team gets a hidden copy (BCC) of every booking at every clinic, set once for all clinics (each clinic can
still add its own BCC).  python test_alerts_defaults.py"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_part21.py"), encoding="utf-8").read()
exec(src.split('print("--- the Booking alerts card")')[0])   # bk100001: a form on CAL-EM, admin (a), fake GHL
import booking_bcc  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


print("--- the default email: the calendar's team member, read from GHL")
got = []


class R:
    def __init__(self, code, data):
        self.status_code, self._d = code, data

    def json(self):
        return self._d


def ghl_get(url, headers=None, params=None, timeout=None, **kw):
    got.append(url)
    if url.endswith("/users/U-1"):
        return R(200, {"id": "U-1", "email": "Dr.Amal@Clinic.com"})
    if url.endswith("/users/U-2"):
        return R(200, {"id": "U-2", "email": "front@clinic.com"})
    if url.endswith("/calendars/CAL-OD"):
        return R(200, {"calendar": {"id": "CAL-OD", "teamMembers": [{"userId": "U-9"}, {"userId": "U-2", "isPrimary": True}]}})
    return R(404, {"message": "not found"})


requests.get = ghl_get
calendars._token = lambda cid: ("https://ghl.test", "TOK")
calendars._DEFAULT_EMAILS.clear()
check("a form's calendar (its team member known): that user's email, lower-case",
      calendars.team_member_email("bk100001", "CAL-EM", "U-1") == "dr.amal@clinic.com" and got == ["https://ghl.test/users/U-1"])
got.clear()
check("asked again soon: not read from GHL again", calendars.team_member_email("bk100001", "CAL-EM", "U-1") == "dr.amal@clinic.com" and got == [])
check("a chair's calendar (team member not known here): the calendar's primary team member, from GHL",
      calendars.team_member_email("od1", "CAL-OD") == "front@clinic.com"
      and got == ["https://ghl.test/calendars/CAL-OD", "https://ghl.test/users/U-2"])
check("GHL can't say: empty (the page says it couldn't be read), never an error",
      calendars.team_member_email("od1", "CAL-NONE") == "")

print("--- the Profound team: a hidden copy of every booking, every clinic")
sent = []
folder = os.path.join(ROOT, "bk100001")
booking_bcc.queue({"cal": "CAL-EM", "cal_name": "Emergencies", "name": "Ann Lee", "type": "Cleaning", "when": "Dec 9 3:30 PM"}, folder)
n = booking_bcc.send_pending(["bk100001"], ROOT, lists_for=lambda cid: {"CAL-EM": ["desk@clinic.com", "lina@profound.test"]},
                             name_of=lambda cid: "Trio", send=lambda to, s, t: sent.append(to) or True,
                             everyone=lambda: ["lina@profound.test", "fadi@profound.test"])
check("sent to the calendar's own BCC and to the Profound team, each address once",
      sorted(sent) == ["desk@clinic.com", "fadi@profound.test", "lina@profound.test"] and n == 3)
sent.clear()
booking_bcc.queue({"cal": "CAL-OTHER", "name": "Bo"}, folder)
booking_bcc.send_pending(["bk100001"], ROOT, lists_for=lambda cid: {}, name_of=lambda cid: "Trio",
                         send=lambda to, s, t: sent.append(to) or True, everyone=lambda: ["fadi@profound.test"])
check("a calendar with no BCC of its own: the Profound team still gets it", sent == ["fadi@profound.test"])
DEFAULT_TEAM = ["fadi@profoundom.com", "lina@profoundom.com", "john.tayab@gmail.com", "amir.kamal.business@gmail.com"]
check("not set yet (Dec 11): the Profound team's 4 default emails", booking_bcc.profound_list() == DEFAULT_TEAM)
check("the defaults can't be changed by whoever reads them", (booking_bcc.profound_list().append("x@y.z"), booking_bcc.profound_list())[1] == DEFAULT_TEAM)

print("--- on the Booking alerts card")
calendars.team_member_email = lambda cid, cal, user=None: {"CAL-EM": "dr.amal@clinic.com"}.get(cal, "")
pg = a.get(base).get_data(as_text=True)
card = pg[pg.index('id="alerts"'):]
card = card[:card.index("</section>")]
check("(Dec 17) each calendar's To / CC / BCC moved to each form's page; this card points there",
      "set on each form" in card and 'name="alerts_CAL-EM"' not in card and 'name="default_CAL-EM"' not in card)
check("the Profound team's list: shown like the 'To' (Dec 11), not boxes to edit", '<span class="to" data-prof>BCC: ' in card
      and 'name="bcc_profound"' not in card and "Profound team" in card)
r = a.post(base, data=dict(BASE_FORM, csrf=csrf_of(a.get(base)), **{"to": "alerts",
           "bcc_profound": ["Lina@Profound.test", "", "fadi@profound.test"], "alerts_CAL-EM": "", "patient_CAL-EM": "1"}))
check("saved once for all clinics (empty boxes ignored, lower-case)",
      booking_bcc.profound_list() == ["lina@profound.test", "fadi@profound.test"] and r.status_code == 302)
pg = a.get(base).get_data(as_text=True)
check("shown back, one per pill", re.findall(r'<span class="to" data-prof[^>]*>BCC: ([^<]*)<', pg) == ["lina@profound.test", "fadi@profound.test"])
r = a.post(base, data=dict(BASE_FORM, csrf=csrf_of(a.get(base)), bcc_profound=["not-an-email"], **{"alerts_CAL-EM": "", "patient_CAL-EM": "1"}))
check("a wrong email: refused on the page, the list kept", r.status_code == 200 and "not-an-email" in r.get_data(as_text=True)
      and booking_bcc.profound_list() == ["lina@profound.test", "fadi@profound.test"])
r = a.post(base, data=dict(BASE_FORM, csrf=csrf_of(a.get(base)), **{"alerts_CAL-EM": "", "patient_CAL-EM": "1"}))
check("a save without the list on the page (a clinic's Online booking): the list is left as it is",
      booking_bcc.profound_list() == ["lina@profound.test", "fadi@profound.test"])
booking_bcc.save_profound_list([])
check("emptied on purpose: nobody extra (the defaults don't come back)", booking_bcc.profound_list() == [])
booking_bcc.save_profound_list(["lina@profound.test", "fadi@profound.test"])
ca = login("admin@clinic.com")
check("a clinic account never sees the Profound list", "bcc_profound" not in ca.get(base).get_data(as_text=True)
      and "profound.test" not in ca.get(base).get_data(as_text=True))

print("\nall passed" if not failed else f"\n{failed} FAILED")
sys.exit(1 if failed else 0)

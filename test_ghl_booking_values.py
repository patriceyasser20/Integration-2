"""(Dec 11) The booking email from a GHL workflow, its CC / BCC kept in the dashboard.

GHL's Workflows API isn't open to our clinics, so each clinic's workflow is built by hand in its GHL (External
Tracking Event "Online booking - ..." -> Internal Notification, To: Assigned user, Cc / Bcc: two custom values).
The dashboard keeps the addresses: on Save, for each calendar on the Booking alerts card, the server writes to the
clinic's GHL custom values
    "Booking CC - <calendar>"   its CC list
    "Booking BCC - <calendar>"  its BCC list + the Profound team
(made when missing, changed otherwise) and shows each one's merge field on the card, to paste into the workflow.
The GHL workflow sends the booking email by default (Patrice, Dec 11): the Profound server sends no booking email of
its own and GHL's calendar email is switched off (set once on a Save), so the workflow is the only one; a clinic
can be switched back with the setting CFG_GHL_WORKFLOW_EMAIL "0". The card shows neither the switch nor the merge
fields (the admin doesn't need them; they're in GHL's Custom Values). The Profound team's list is Fadi, Lina, John
and Amir (Patrice, Dec 11), shown like the 'To', not edited on the card.

    python test_ghl_booking_values.py
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_part21.py"), encoding="utf-8").read()
exec(src.split('print("--- the Booking alerts card")')[0])   # bk100001: a form on CAL-EM ("Emergencies"), admin (a)
import booking_bcc  # noqa: E402
import email_sender  # noqa: E402
from dashboard import custom_values  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


DEFAULT = ["fadi@profoundom.com", "lina@profoundom.com", "john.tayab@gmail.com", "amir.kamal.business@gmail.com"]

print("--- the Profound team's default list")
import vault  # noqa: E402
real_get, real_conf = vault.get, vault.configured
vault.configured = lambda: True
vault.get = lambda *k: None
check("never saved: Fadi, Lina, John and Amir", booking_bcc.profound_list() == DEFAULT)
vault.get = lambda *k: ["x@profound.test"]
check("saved on the card: that list", booking_bcc.profound_list() == ["x@profound.test"])
vault.get = lambda *k: []
check("saved empty on purpose: nobody", booking_bcc.profound_list() == [])
vault.configured = lambda: False
check("no encrypted store: the default list", booking_bcc.profound_list() == DEFAULT)
vault.get, vault.configured = real_get, real_conf

print("--- GHL's custom values")


class R:
    def __init__(self, code, data):
        self.status_code, self._d = code, data

    def json(self):
        return self._d


class GHL:
    """A stand-in for GHL's custom values: GET / POST / PUT, keys made from the name like GHL does."""
    def __init__(self, have=None, code=200):
        self.have, self.code, self.calls = list(have or []), code, []

    def get(self, url, headers=None, params=None, timeout=None):
        self.calls.append(("get", url, None, (headers or {}).get("Version")))
        return R(self.code, {"customValues": list(self.have)} if self.code < 400 else {"message": "no scope"})

    def post(self, url, json=None, headers=None, timeout=None):
        self.calls.append(("post", url, json, (headers or {}).get("Version")))
        if self.code >= 400:
            return R(self.code, {"message": "The token is not authorized for this scope."})
        cv = {"id": f"CV{len(self.have) + 1}", "name": json["name"], "value": json["value"],
              "fieldKey": "{{ custom_values." + json["name"].lower().replace(" - ", "__").replace(" ", "_") + " }}"}
        self.have.append(cv)
        return R(200, {"customValue": cv})

    def put(self, url, json=None, headers=None, timeout=None):
        self.calls.append(("put", url, json, (headers or {}).get("Version")))
        cid = url.rsplit("/", 1)[1]
        for cv in self.have:
            if cv["id"] == cid:
                cv.update(name=json["name"], value=json["value"])
                return R(200, {"customValue": cv})
        return R(404, {"message": "not found"})


CALS = [{"ghl_calendar_id": "CAL-EM", "name": "Emergencies"}]
g = GHL()
custom_values.requests = g
custom_values._token = lambda cid: ("https://ghl.test", "TOK")
custom_values.location_id = lambda cid: "LOC1"
keys = custom_values.save_booking_values("bk100001", CALS, {"CAL-EM": ["front@clinic.com", "dr@clinic.com"]},
                                         {"CAL-EM": ["hidden@clinic.com"]}, ["lina@profound.test", "hidden@clinic.com"])
posts = [c for c in g.calls if c[0] == "post"]
check("none yet: both made in the clinic's GHL (its location), named after the calendar",
      [p[2]["name"] for p in posts] == ["Booking CC - Emergencies", "Booking BCC - Emergencies"]
      and all(p[1] == "https://ghl.test/locations/LOC1/customValues" for p in posts))
check("CC: the calendar's CC list, comma-separated", posts[0][2]["value"] == "front@clinic.com, dr@clinic.com")
check("BCC: the calendar's BCC list, then the Profound team, each address once",
      posts[1][2]["value"] == "hidden@clinic.com, lina@profound.test")
check("GHL's API version for custom values", all(c[3] == "2021-07-28" for c in g.calls))
check("returns each calendar's merge fields, as GHL made them",
      keys == {"CAL-EM": {"cc": "{{custom_values.booking_cc__emergencies}}",
                          "bcc": "{{custom_values.booking_bcc__emergencies}}"}})
g.calls.clear()
custom_values.save_booking_values("bk100001", CALS, {"CAL-EM": ["front@clinic.com"]}, {}, [])
check("already there: changed in place (never a second one)",
      [c[0] for c in g.calls] == ["get", "put", "put"] and g.have[0]["value"] == "front@clinic.com" and len(g.have) == 2)
g.calls.clear()
custom_values.save_booking_values("bk100001", CALS, {"CAL-EM": ["front@clinic.com"]}, {}, [])
check("nothing changed: GHL isn't written again", [c[0] for c in g.calls] == ["get"])
check("an empty list: an empty value", g.have[1]["value"] == "")
g2 = GHL(code=401)
custom_values.requests = g2
try:
    custom_values.save_booking_values("bk100001", CALS, {"CAL-EM": ["a@b.co"]}, {}, [])
    why = ""
except RuntimeError as e:
    why = str(e)
check("no permission yet: says to connect GHL again", "Connect GHL" in why and "401" in why)
custom_values.requests = g
custom_values.location_id = lambda cid: ""
check("GHL not connected (no location): nothing written, nothing raised",
      custom_values.save_booking_values("bk100001", CALS, {"CAL-EM": ["a@b.co"]}, {}, []) is None)
custom_values.location_id = lambda cid: "LOC1"

print("--- Save on the dashboard (Dec 11: the workflow sends by default; the switch and the merge fields hidden)")
calendars._token = lambda cid: ("https://ghl.test", "TOK")
calendars.team_member_email = lambda cid, cal, user=None: {"CAL-EM": "dr.amal@clinic.com"}.get(cal, "")
got = []
pats = []
calendars.set_booking_alerts = lambda cid, cal, emails, patient=None, profound_sends=False: (
    got.append((cal, emails, profound_sends)), pats.append(patient))
email_sender.configured = lambda: True
g.have.clear()
_reg_vault = __import__("vault")


def _unset(reg):   # the clinic as it is after the deploy: no CFG_GHL_WORKFLOW_EMAIL (test_part19 set "0" for its tests)
    reg = dict(reg or {})
    reg["bk100001"] = dict(reg["bk100001"], settings={k: v for k, v in (reg["bk100001"].get("settings") or {}).items()
                                                      if k not in ("CFG_GHL_WORKFLOW_EMAIL", "CFG_GHL_WORKFLOW_SET")})
    return reg


_reg_vault.update(*clinic_registry.REG, _unset)
check("nothing set: the GHL workflow sends the booking email (on by default)", booking_bcc.workflow_sends("bk100001"))
FORM = dict(BASE_FORM, **{"alerts_CAL-EM": "front@clinic.com", "bcc_CAL-EM": "hidden@clinic.com", "patient_CAL-EM": "1"})
r = a.post(base, data=dict(FORM, csrf=csrf_of(a.get(base))))
st = clinic_registry.get("bk100001")["settings"]
vals = {cv["name"]: cv["value"] for cv in g.have}
check("Save writes the custom values to GHL", vals.get("Booking CC - Emergencies") == "front@clinic.com"
      and vals.get("Booking BCC - Emergencies", "").startswith("hidden@clinic.com, ")
      and all(x in vals.get("Booking BCC - Emergencies", "") for x in DEFAULT))
check("(Dec 11) the workflow's To: the calendar's team member, as \"Booking To - Emergencies\"",
      vals.get("Booking To - Emergencies") == "dr.amal@clinic.com"
      and json.loads(st.get("CFG_GHL_BOOKING_WF_TO") or "{}") == {"CAL-EM": "dr.amal@clinic.com"})
check("and keeps their merge fields (not shown)", json.loads(st.get("CFG_GHL_BOOKING_VALUES") or "{}").get("CAL-EM", {})
      .get("cc") == "{{custom_values.booking_cc__emergencies}}")
check("the patient's GHL calendar email switched off too: the workflow emails the patient (Dec 11)", pats == [False])
check("GHL's calendar email switched off, the Profound server's own email not sent (no 'To' kept)",
      got == [("CAL-EM", ["front@clinic.com"], True)] and json.loads(st.get("CFG_GHL_BOOKING_TO") or "{}") == {})
got.clear()
r = a.post(base, data=dict(FORM, csrf=csrf_of(a.get(base))))
check("set once: a Save with nothing changed doesn't set the calendars again", got == [])
_reg_vault.update(*clinic_registry.REG, _unset)   # a clinic whose alerts were saved before this deploy
got.clear()
r = a.post(base, data=dict(FORM, csrf=csrf_of(a.get(base))))
check("after the deploy, the first Save sets every calendar for the workflow even with nothing changed",
      got == [("CAL-EM", ["front@clinic.com"], True)])
clinic_registry.update_settings("bk100001", {"CFG_GHL_PATIENT_SET": "3", "CFG_GHL_BOOKING_WF_TO": "{}"})
got.clear()   # a clinic saved before the workflow's To was kept
r = a.post(base, data=dict(FORM, csrf=csrf_of(a.get(base))))
check("its first Save after this deploy: every calendar set again, the team member kept for the workflow's To",
      got == [("CAL-EM", ["front@clinic.com"], True)] and json.loads(clinic_registry.get("bk100001")["settings"]
                                                                       .get("CFG_GHL_BOOKING_WF_TO") or "{}")
      == {"CAL-EM": "dr.amal@clinic.com"})
pg = a.get(base).get_data(as_text=True)
card = pg[pg.index('id="alerts"'):].split("</section>")[0]
check("the card: no switch, no merge fields, no workflow talk",
      'name="ghl_workflow' not in card and "custom_values" not in card and "In GHL" not in card and "workflow" not in card)
check("the Profound team's 4 emails shown like the 'To' (not boxes to edit)",
      all(f'<span class="to" data-prof>BCC: {x}<' in card for x in DEFAULT) and 'name="bcc_profound"' not in card)

print("--- a clinic switched off (CFG_GHL_WORKFLOW_EMAIL 0): as before Dec 11")
clinic_registry.update_settings("bk100001", {booking_bcc.WORKFLOW: "0"})
got.clear()
r = a.post(base, data=dict(FORM, csrf=csrf_of(a.get(base)), to="alerts"))
st = clinic_registry.get("bk100001")["settings"]
check("the Profound server sends its one email, GHL's switched off, the team member kept as 'To'",
      not booking_bcc.workflow_sends("bk100001") and got == [("CAL-EM", ["front@clinic.com"], True)]
      and json.loads(st["CFG_GHL_BOOKING_TO"]) == {"CAL-EM": "dr.amal@clinic.com"})
clinic_registry.update_settings("bk100001", {booking_bcc.WORKFLOW: "1"})

print("--- the front door, workflow on: no email of its own, the notes (phone, email) deleted")
folder = os.path.join(ROOT, "bk100001")
booking_bcc.queue({"cal": "CAL-EM", "name": "Molly Bell", "phone": "1", "email": "m@x.co"}, folder)
sent = []
n = booking_bcc.send_pending(["bk100001"], ROOT, lists_for=lambda cid: {"CAL-EM": ["h@x.co"]}, name_of=lambda cid: "T",
                             send=lambda *a_: sent.append(a_) or True, everyone=lambda: ["lina@profound.test"],
                             to_for=lambda cid: {"CAL-EM": "dr@x.co"}, cc_for=lambda cid: {},
                             send_mail=lambda *a_: sent.append(a_) or True)
check("nothing sent, and the note is gone", n == 0 and sent == [] and booking_bcc.pending(folder) == [])

print("--- GHL refuses the custom values: everything else is saved, the page says why")
custom_values.requests = GHL(code=401)
r = a.post(base, data=dict(BASE_FORM, csrf=csrf_of(a.get(base)),
                           **{"alerts_CAL-EM": "new@clinic.com", "patient_CAL-EM": "1"}))
h = r.get_data(as_text=True)
check("the alerts are saved anyway", (json.loads(clinic_registry.get("bk100001")["settings"]["CFG_GHL_BOOKING_ALERTS"])
                                      .get("CAL-EM") == ["new@clinic.com"]))
check("the page names the problem and what to do", "custom values" in h and "Connect GHL" in h)

print("\nall passed" if not failed else f"\n{failed} FAILED")
sys.exit(1 if failed else 0)

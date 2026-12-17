"""Enter on the Online booking page saves, never deletes; the main Save keeps typed booking alerts (Dec 4, part 31):
python test_part31.py
Found Dec 4: the first button of the page's main form was a booking form's "Delete", so Enter in any box (clinic name,
location, the booking alerts' emails...) deleted a form; and emails typed in Booking alerts were lost when the page's
Save was used instead of "Save booking alerts". Now: a hidden Save comes first (Enter = Save), and Save also sets the
booking alerts that changed (nothing in GHL when nothing changed)."""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_part19.py"), encoding="utf-8").read()
exec(src.split('print("--- Profound sees everything")')[0])   # bk100001: form "emergency" on CAL-EM, clinic access open

applied = []
calendars.set_booking_alerts = lambda cid, cal, emails, patient=None: applied.append((cal, emails, patient))


def main_form(pg):
    m = pg[pg.index('enctype="multipart/form-data"'):]
    return m[:m.index("</form>")]


def first_submit(form_html):
    for m in re.finditer(r"<button([^>]*)>(.*?)</button>", form_html, re.S):
        if 'type="button"' not in m.group(1):
            return m.group(1), re.sub(r"<[^>]+>", "", m.group(2)).strip()
    return None, None


def alerts():
    return json.loads(st().get("CFG_GHL_BOOKING_ALERTS") or "{}"), json.loads(st().get("CFG_GHL_PATIENT_EMAIL") or "{}")


forms = json.loads(st()["CFG_SCHEDULER_FORMS"])          # a second calendar on the form: CAL-HY
forms[0]["svc_calendars"]["hygiene-x"] = {"ghl_calendar_id": "CAL-HY", "name": "Hygiene", "ghl_user_id": "U-1"}
clinic_registry.update_settings("bk100001", {"CFG_SCHEDULER_FORMS": json.dumps(forms)})
BASE_FORM = dict(BASE_FORM, **{"alerts_CAL-HY": "", "patient_CAL-HY": "1"})   # Hygiene's boxes as the card shows them
print("--- Enter")
pg = a.get(base).get_data(as_text=True)
check("the page has a form Delete in its main form (what Enter used to press)", ">Delete</button>" in main_form(pg))
attrs, label = first_submit(main_form(pg))
check("Profound: the main form's first button is its own Save (Enter = Save), never Delete or another action",
      attrs is not None and "formaction" not in attrs and label == "Save")
ca = login("admin@clinic.com")
attrs, label = first_submit(main_form(ca.get(base).get_data(as_text=True)))
check("a clinic account: the same (Enter sends the page, not a comment)", attrs is not None and "formaction" not in attrs)

print("--- Save keeps the booking alerts typed")
applied.clear()
r = a.post(base, data=dict(BASE_FORM, csrf=csrf_of(a.get(base)), **{"alerts_CAL-EM": "", "patient_CAL-EM": "1"}))
check("never saved, left as shown (no emails, patient on): Save sets nothing in GHL", r.status_code == 200
      and applied == [] and alerts() == ({}, {}))
r = a.post(base, data=dict(BASE_FORM, csrf=csrf_of(a.get(base))))
check("a Save without the alerts' boxes (a page opened before a calendar was added): nothing set in GHL",
      r.status_code == 200 and applied == [] and alerts() == ({}, {}))
r = a.post(base, data=dict(BASE_FORM, csrf=csrf_of(a.get(base)), **{"alerts_CAL-EM": "Me@Clinic.com",
                                                                    "patient_CAL-EM": "1"}))
check("Save (or Enter) with an email typed in Booking alerts: set in GHL and kept (only that calendar's: the other, "
      "untouched, isn't)",
      r.status_code == 200 and applied == [("CAL-EM", ["me@clinic.com"], True)]
      and alerts()[0].get("CAL-EM") == ["me@clinic.com"] and alerts()[1].get("CAL-EM") is True)
check("(Dec 17) ... the form's page shows it", 'value="me@clinic.com"' in a.get(base + "/forms/emergency").get_data(as_text=True))
applied.clear()
r = a.post(base, data=dict(BASE_FORM, csrf=csrf_of(a.get(base)), **{"alerts_CAL-EM": "me@clinic.com",
                                                                    "patient_CAL-EM": "1"}))
check("nothing changed in Booking alerts: nothing set in GHL", r.status_code == 200 and applied == [])
r = a.post(base, data=dict(BASE_FORM, csrf=csrf_of(a.get(base)), **{"alerts_CAL-EM": "me@clinic.com"}))
check("no switch sent (Dec 11: the patient is always emailed): nothing changed, nothing set in GHL", applied == []
      and alerts()[1].get("CAL-EM") is True)
applied.clear()
before = dict(st())
r = a.post(base, data=dict(BASE_FORM, csrf=csrf_of(a.get(base)), c_name="Renamed", **{"alerts_CAL-EM": "me@clinic"}))
h = r.get_data(as_text=True)
check("a wrong email in Booking alerts: refused on the page, nothing saved (not the rest either)",
      r.status_code == 200 and "me@clinic" in h and not applied and dict(st()) == before)


def failing(cid, cal, emails, patient=None):
    raise RuntimeError("HTTP 403: no access")


calendars.set_booking_alerts = failing
r = a.post(base, data=dict(BASE_FORM, csrf=csrf_of(a.get(base)), **{"alerts_CAL-EM": "z@clinic.com"}))
h = r.get_data(as_text=True)
check("GHL refuses the alerts: the rest is saved, the page names the calendar and GHL's reason",
      r.status_code == 200 and "Emergencies" in h and "HTTP 403" in h and alerts()[0].get("CAL-EM") == ["me@clinic.com"])
calendars.set_booking_alerts = lambda cid, cal, emails, patient=None: applied.append((cal, emails, patient))
applied.clear()
r = ca.post(base, data=dict(BASE_FORM, csrf=csrf_of(ca.get(base)), **{"alerts_CAL-EM": "x@clinic.com"}))
check("a clinic account's Save never touches the booking alerts", applied == [])

if failed:
    print(f"{failed} failed")
    sys.exit(1)
print("\nALL PART 31 TESTS PASSED")

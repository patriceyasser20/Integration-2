"""What a clinic's own account sees on the Online booking tab (Dec 3, part 19):  python test_part19.py
A clinic account (and Profound viewing as one) doesn't see the GHL tracking ID, nor the forms' link and website code:
each form has a Preview button instead. Saving Clinic details from a clinic account keeps the tracking ID as it is."""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_booking_forms_screen.py"), encoding="utf-8").read()
exec(src.split('print("--- Task 4: the Forms section")')[0])   # a booking-only clinic (bk100001), boss signed in
os.environ["DASHBOARD_CLINIC_ACCESS"] = "1"                     # clinic accounts may sign in
plain_probe = clinics.PROBE


def probe(cid):   # as on the server: the clinic's saved settings come back through its probe
    out = plain_probe(cid)
    for k, v in ((clinic_registry.get(cid) or {}).get("settings") or {}).items():
        if k.startswith("CFG_"):
            try:
                v = json.loads(v)
            except ValueError:
                pass
            out["settings"][k[4:]] = {"secret": False, "value": v}
    return out


clinics.PROBE = probe

BASE_FORM = {"c_name": "Bright Smile", "open_1": "1", "from_1": "09:00", "to_1": "12:00", "step": "60", "notice": "4",
             "window": "60"}
r = a.post(base, data=dict(BASE_FORM, csrf=csrf_of(a.get(base)), c_tracking="tk_1b8336aa0011"))
r = save(base + "/forms/new", title="Emergency", hours_mode="clinic", type_emergency="1", svc_cal_emergency="CAL-EM")
assert r.status_code == 302, r.get_data(as_text=True)[:300]


def clinic():
    return json.loads(st()["CFG_SCHEDULER_CLINIC"])


check("set up: the tracking ID saved by Profound", clinic().get("tracking_id") == "tk_1b8336aa0011")
LINK = "https://pc.example.com/c/bk100001/scheduler?form=emergency"


def forms_card(page):
    return page[page.index('id="forms"'):]


# Dec 11: a GHL workflow sends the booking email by default; the tests built on this one (booking alerts, CC / BCC,
# the Profound server's own email) cover a clinic switched back to the Profound server's email ("0")
import clinic_registry as _cr  # noqa: E402
_cr.update_settings("bk100001", {"CFG_GHL_WORKFLOW_EMAIL": "0", "CFG_GHL_PATIENT_SET": "4"})   # (and the patient's
# email already set: these tests are about what changed on a Save)


print("--- Profound sees everything")
pg = a.get(base).get_data(as_text=True)
check("the tracking ID field", 'name="c_tracking"' in pg and "GHL tracking ID" in pg)
fc = forms_card(pg)
check("each form's link and website code, and a Preview",
      f'value="{LINK}"' in fc and "Website code" in fc and "&lt;iframe" in fc
      and re.search(rf'<a [^>]*href="{re.escape(LINK)}"[^>]*target="_blank"[^>]*>Preview</a>', fc) is not None)

for who, cl in (("a clinic admin", login("admin@clinic.com")), ("Profound viewing as the clinic", None)):
    if cl is None:
        cl = a
        with cl.session_transaction() as sess:
            sess["view_as"] = {"role": "clinic_admin", "clinic": "bk100001"}
    print(f"--- {who}")
    pg = cl.get(base).get_data(as_text=True)
    check("no tracking ID (field, label or value)", 'name="c_tracking"' not in pg and "tracking" not in pg.lower()
          and "tk_1b8336aa0011" not in pg)
    check("the rest of Clinic details is there", 'name="c_name"' in pg and 'name="c_phone"' in pg)
    fc = forms_card(pg)
    check("no link or website code: a Preview button opens the form in a new tab",
          "Website code" not in fc and "&lt;iframe" not in fc and f'value="{LINK}"' not in fc and "data-copy" not in fc
          and re.search(rf'<a [^>]*href="{re.escape(LINK)}"[^>]*target="_blank"[^>]*>Preview</a>', fc) is not None)

with a.session_transaction() as sess:
    sess.pop("view_as", None)
print("--- a clinic admin saves Clinic details")
ca = login("admin@clinic.com")
r = ca.post(base, data=dict(BASE_FORM, csrf=csrf_of(ca.get(base)), c_phone="905-555-0100"))
check("saved, and the tracking ID kept", r.status_code == 200 and clinic().get("phone") == "905-555-0100"
      and clinic().get("tracking_id") == "tk_1b8336aa0011")
r = ca.post(base, data=dict(BASE_FORM, csrf=csrf_of(ca.get(base)), c_tracking="tk_evil00000000"))
check("a tracking ID sent from a clinic account anyway: ignored", clinic().get("tracking_id") == "tk_1b8336aa0011")
r = ca.post(base, data=dict(BASE_FORM, csrf=csrf_of(ca.get(base)), c_tracking=""))
check("... an empty one doesn't remove it either", clinic().get("tracking_id") == "tk_1b8336aa0011")
r = a.post(base, data=dict(BASE_FORM, csrf=csrf_of(a.get(base)), c_tracking=""))
check("Profound can still remove it (empty box)", "tracking_id" not in clinic())

if failed:
    print(f"{failed} failed")
    sys.exit(1)
print("\nALL PART 19 TESTS PASSED")

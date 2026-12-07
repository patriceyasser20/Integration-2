"""The practice system's login on the dashboard (Dec 7: Mississauga's Oryx password changed). Every clinic with a
practice system shows what it signs in with: Open Dental's customer key; Oryx's office, user name and password. The
user name and office are shown; the password and the customer key are hidden until "Show" (recorded in the activity
log). Each has its own Edit: change one without typing the others again. Saved encrypted, and the clinic restarts to
use it. A login set on Render (a variable or its Secret File) wins: it can only be changed there, so no Edit.
    python test_pms_login.py"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_clinic_form.py"), encoding="utf-8").read()
exec(src.split("# the rest of this test uses fixed ids")[0])   # dashboard, an admin signed in (a), staff (s)
os.environ["CLINICS"] = "demo,rend"   # demo: its key a Render variable; rend: a Render clinic, its key not set there
clinic_registry.merge_into(os.environ)
failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


clinic_registry.add("ox200001", "Mississauga Smiles", "oryx", {"ORYX_OFFICE": "mississaugasmiles"},
                    {"ORYX_USERNAME": "fadi@profound.test", "ORYX_PASSWORD": "OLD-PASS-1"}, "t")
clinic_registry.add("od200001", "Welland Dental", "opendental", {}, {"OPENDENTAL_CUSTOMER_KEY": "OLD-KEY-9"}, "t")
restarted = []
clinic_registry.apply = lambda cid: restarted.append(cid) or (True, "")


def card(page):
    m = re.search(r'<div class="card" id="pmslogin">(.*?)</div><!--pmslogin-->', page, re.S)
    return m.group(1) if m else ""


print("--- an Oryx clinic run from the dashboard (Setup)")
SET = "/dashboard/clinics/ox200001/setup"
c = card(a.get(SET).get_data(as_text=True))
check("its login on Setup: office and user name shown, the password hidden", "mississaugasmiles" in c
      and "fadi@profound.test" in c and "OLD-PASS-1" not in c and "••••" in c)
check("each with its own Edit, and Show for the password", c.count(">Edit<") == 3 and ">Show<" in c)
r = a.post("/dashboard/clinics/ox200001/login", data={"csrf": csrf_of(a.get(SET)), "action": "show", "field": "ORYX_PASSWORD"})
check("Show: the password appears, and it's in the activity log (never the value)",
      "OLD-PASS-1" in card(r.get_data(as_text=True))
      and "viewed the Oryx password" in open(os.path.join(ROOT, "dashboard", "audit.jsonl")).read()
      and "OLD-PASS-1" not in open(os.path.join(ROOT, "dashboard", "audit.jsonl")).read())
check("shown once: opening the page again hides it", "OLD-PASS-1" not in card(a.get(SET).get_data(as_text=True)))
r = a.post("/dashboard/clinics/ox200001/login", data={"csrf": csrf_of(a.get(SET)), "action": "save",
                                                      "field": "ORYX_PASSWORD", "value": " NEW-PASS-2 "})
s_ = clinic_registry.settings_of("ox200001")
check("Edit the password only: saved (spaces trimmed), the user name and office untouched",
      s_["ORYX_PASSWORD"] == "NEW-PASS-2" and s_["ORYX_USERNAME"] == "fadi@profound.test" and s_["ORYX_OFFICE"] == "mississaugasmiles")
check("...encrypted, never in the activity log", b"NEW-PASS-2" not in open(os.environ["VAULT_SQLITE"], "rb").read()
      and "NEW-PASS-2" not in open(os.path.join(ROOT, "dashboard", "audit.jsonl")).read()
      and "changed the Oryx password" in open(os.path.join(ROOT, "dashboard", "audit.jsonl")).read())
check("...the clinic restarts to use it, and the page says Saved", restarted == ["ox200001"] and 'class="saved"' in r.get_data(as_text=True))
check("...the clinic's program gets it", os.environ.get("OX200001__ORYX_PASSWORD") == "NEW-PASS-2"
      or clinic_registry.effective("ox200001", "ORYX_PASSWORD") == "NEW-PASS-2")
r = a.post("/dashboard/clinics/ox200001/login", data={"csrf": csrf_of(a.get(SET)), "action": "save",
                                                      "field": "ORYX_USERNAME", "value": "api@mississauga.test"})
s_ = clinic_registry.settings_of("ox200001")
check("Edit the user name only: the new password kept", s_["ORYX_USERNAME"] == "api@mississauga.test" and s_["ORYX_PASSWORD"] == "NEW-PASS-2")
r = a.post("/dashboard/clinics/ox200001/login", data={"csrf": csrf_of(a.get(SET)), "action": "save",
                                                      "field": "ORYX_PASSWORD", "value": "  "})
check("an empty value: refused, nothing changed", "can't be empty" in html.unescape(r.get_data(as_text=True))
      and clinic_registry.settings_of("ox200001")["ORYX_PASSWORD"] == "NEW-PASS-2")
r = a.post("/dashboard/clinics/ox200001/login", data={"csrf": csrf_of(a.get(SET)), "action": "save",
                                                      "field": "OPENDENTAL_CUSTOMER_KEY", "value": "X"})
check("a field this clinic doesn't have: refused", r.status_code == 400 and "OPENDENTAL_CUSTOMER_KEY" not in clinic_registry.settings_of("ox200001"))

print("--- an Open Dental clinic run from the dashboard")
SET = "/dashboard/clinics/od200001/setup"
c = card(a.get(SET).get_data(as_text=True))
check("its customer key hidden, with Show and Edit", "OLD-KEY-9" not in c and ">Show<" in c and c.count(">Edit<") == 1)
a.post("/dashboard/clinics/od200001/login", data={"csrf": csrf_of(a.get(SET)), "action": "save",
                                                  "field": "OPENDENTAL_CUSTOMER_KEY", "value": "NEW-KEY-3"})
check("Edit: the new key saved", clinic_registry.settings_of("od200001")["OPENDENTAL_CUSTOMER_KEY"] == "NEW-KEY-3")

print("--- clinics set up on Render")
page = a.get("/dashboard/clinics/rend/login").get_data(as_text=True)
c = card(page)
check("its own page for the login (no Setup page): Open Dental's customer key, not set yet",
      "Customer key" in c and "not set" in c and ">Edit<" in c)
a.post("/dashboard/clinics/rend/login", data={"csrf": csrf_of(a.get("/dashboard/clinics/rend/login")), "action": "save",
                                             "field": "OPENDENTAL_CUSTOMER_KEY", "value": "REND-KEY"})
check("Edit: kept in the encrypted store, and the clinic's program gets it (Render has none)",
      clinic_registry.effective("rend", "OPENDENTAL_CUSTOMER_KEY") == "REND-KEY"
      and b"REND-KEY" not in open(os.environ["VAULT_SQLITE"], "rb").read())
c = card(a.get("/dashboard/clinics/demo/login").get_data(as_text=True))
check("a key set on Render: shown as 'set on Render', no Edit (Render wins)", "set on Render" in c and ">Edit<" not in c)
r = a.post("/dashboard/clinics/demo/login", data={"csrf": csrf_of(a.get("/dashboard/clinics/demo/login")), "action": "save",
                                                 "field": "OPENDENTAL_CUSTOMER_KEY", "value": "SHOULD-NOT"})
check("...and saving it anyway is refused", "change it there" in r.get_data(as_text=True)
      and os.environ["DEMO__OPENDENTAL_CUSTOMER_KEY"] == "k")
tabs = a.get("/dashboard/opendental/rend/problems").get_data(as_text=True)
check("the clinic's tabs lead to it (Practice login)", "/dashboard/clinics/rend/login" in tabs)

print("--- only Profound admins")
check("staff can't open or save it", s.get("/dashboard/clinics/rend/login").status_code == 403
      and s.post("/dashboard/clinics/ox200001/login", data={"action": "show", "field": "ORYX_PASSWORD"}).status_code in (400, 403))

print("\nall passed" if not failed else f"\n{failed} FAILED")
sys.exit(1 if failed else 0)

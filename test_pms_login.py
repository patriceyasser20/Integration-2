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
check("each with its own Edit, and an eye button (not the word Show) for the password",
      c.count(">Edit<") == 3 and ">Show<" not in c and len(re.findall(r'<button type="button"[^>]*data-reveal="ORYX_PASSWORD"', c)) == 1
      and 'aria-label="Show the password"' in c and "<svg" in c)
check("the eye doesn't send the page (no reload): a plain button, outside any form",
      not re.search(r"<form[^>]*>(?:(?!</form>).)*data-reveal", c, re.S))
r = a.post("/dashboard/clinics/ox200001/login", data={"csrf": csrf_of(a.get(SET)), "action": "show", "field": "ORYX_PASSWORD"},
           headers={"X-Requested-With": "fetch"})
check("the eye asks for the value in the background: just the value back, logged",
      r.status_code == 200 and r.get_json() == {"value": "OLD-PASS-1"}
      and open(os.path.join(ROOT, "dashboard", "audit.jsonl")).read().count("viewed the Oryx password") == 1)
r = a.post("/dashboard/clinics/ox200001/login", data={"action": "show", "field": "ORYX_PASSWORD"}, headers={"X-Requested-With": "fetch"})
check("...never without the page's security code", r.status_code in (400, 403) and b"OLD-PASS-1" not in r.get_data())
js = open(os.path.join(HERE, "dashboard", "static", "ui.js"), encoding="utf-8").read()
import shutil, subprocess  # noqa: E402
if shutil.which("node"):
    handler = js[js.index("// Practice login (Dec 7)"):]
    run = r"""
var handlers = [], posted = [];
var document = {addEventListener: function(t, f){ if (t === "click") handlers.push(f); },
                getElementById: function(id){ return id === "pmscsrf" ? {value: "TOK"} : null; },
                querySelector: function(s){ return s.indexOf("ORYX_PASSWORD") >= 0 ? span : null; }};
var span = {textContent: "••••••••"};
var btn = {attrs: {"data-reveal": "ORYX_PASSWORD", "data-url": "/login", "aria-label": "Show the password"}, innerHTML: "EYE",
           getAttribute: function(n){ return this.attrs[n]; }, setAttribute: function(n, v){ this.attrs[n] = v; },
           hasAttribute: function(n){ return n in this.attrs; }, removeAttribute: function(n){ delete this.attrs[n]; }};
function fetch(url, o){ posted.push([url, o.body, o.headers["X-Requested-With"]]); return Promise.resolve({ok: true, json: function(){ return Promise.resolve({value: "PW-1"}); }}); }
function URLSearchParams(o){ this.s = Object.keys(o).map(function(k){ return k + "=" + o[k]; }).join("&"); } URLSearchParams.prototype.toString = function(){ return this.s; };
""" + handler + r"""
function click(){ handlers.forEach(function(f){ f({target: {closest: function(s){ return s === "[data-reveal]" ? btn : null; }}, preventDefault: function(){}}); }); }
click();
setTimeout(function(){
  var r = [span.textContent, btn.attrs["aria-label"], btn.innerHTML !== "EYE", posted.length, posted[0] && posted[0][2]];
  click();
  r.push(span.textContent, btn.attrs["aria-label"], posted.length);
  console.log(JSON.stringify(r));
}, 20);
"""
    got = subprocess.run(["node", "-e", run], capture_output=True, text=True, encoding="utf-8")   # (Windows: not cp1252)
    want = '["PW-1","Hide the password",true,1,"fetch"]'
    out = got.stdout.strip()
    check("ui.js: the eye shows the value in place and becomes a crossed eye (Hide); the crossed eye hides it again "
          "without asking the server", out.startswith(want[:-1]) and out.endswith(',"••••••••","Show the password",1]'))
    if not (out.startswith(want[:-1]) and out.endswith(',"••••••••","Show the password",1]')):
        print(got.stdout, got.stderr)
r = a.post("/dashboard/clinics/ox200001/login", data={"csrf": csrf_of(a.get(SET)), "action": "show", "field": "ORYX_PASSWORD"})
check("Show without the page's script: the password appears, and it's in the activity log (never the value)",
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

print("--- a login kept under both spellings (Dec 7: Mississauga still signed in with the OLD password)")
# A clinic moved from Render keeps its Oryx login as CFG_ORYX_PASSWORD too: the program reads CFG_<NAME> first, so
# changing only ORYX_PASSWORD left the old one in use (Oryx: "requiresUserLogin").
clinic_registry.add("ox200002", "Moved Oryx", "oryx", {"ORYX_OFFICE": "moved"},
                    {"ORYX_USERNAME": "u@x.test", "ORYX_PASSWORD": "OLD-A", "CFG_ORYX_PASSWORD": "OLD-A"}, "t")
clinic_registry.set_login("ox200002", "ORYX_PASSWORD", "NEW-B")
st = vault.get("ox200002", clinic_registry.SECRET)
check("every spelling kept is changed", st.get("ORYX_PASSWORD") == "NEW-B" and st.get("CFG_ORYX_PASSWORD") == "NEW-B")
import launcher  # noqa: E402
env = launcher.child_environment("ox200002", launcher.clinic_ids(os.environ) + ["ox200002"], os.environ, 0, ROOT)
check("the clinic's program gets the new one under the name it reads first (CFG_)",
      env.get("CFG_ORYX_PASSWORD", env.get("ORYX_PASSWORD")) == "NEW-B" and env.get("ORYX_PASSWORD", "NEW-B") == "NEW-B")
clinic_registry.add("ox200003", "Stale Oryx", "oryx", {"ORYX_OFFICE": "stale"},
                    {"ORYX_USERNAME": "u@x.test", "ORYX_PASSWORD": "NEWER", "CFG_ORYX_PASSWORD": "OLDER"}, "t")
clinic_registry.merge_into(os.environ)
check("the page shows what the program really uses (CFG_ first), not a value it ignores",
      clinic_registry.effective("ox200003", "ORYX_PASSWORD") == "OLDER")

print("--- an Open Dental clinic run from the dashboard")
SET = "/dashboard/clinics/od200001/setup"
c = card(a.get(SET).get_data(as_text=True))
check("its customer key hidden, with the eye and Edit", "OLD-KEY-9" not in c and 'data-reveal="OPENDENTAL_CUSTOMER_KEY"' in c
      and c.count(">Edit<") == 1)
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

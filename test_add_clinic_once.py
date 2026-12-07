"""Add a clinic: one click = one clinic (Dec 7: "Save and continue" clicked twice while the page was slow made a
second Trio Dentistry, BK891990, left unfinished). The form carries a one-time code: the same code sent again (a
second click, a refresh that re-sends) goes to the clinic the first one made instead of adding another; the button
also ignores clicks once the form is on its way.  python test_add_clinic_once.py"""
import os
import shutil
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_clinic_form.py"), encoding="utf-8").read()
exec(src.split("# the rest of this test uses fixed ids")[0])   # dashboard, fake GHL, an admin signed in (a)
failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


def once_of(page):
    m = re.search(r'name="once" value="([^"]+)"', page)
    return m.group(1) if m else ""


def added():
    return [ln for ln in open(os.path.join(ROOT, "dashboard", "audit.jsonl"), encoding="utf-8")
            if '"added clinic"' in ln] if os.path.exists(os.path.join(ROOT, "dashboard", "audit.jsonl")) else []


page = a.get("/dashboard/clinics/new").get_data(as_text=True)
once = once_of(page)
check("the form has a one-time code and is marked to send once", bool(once) and "data-once" in page)
check("each opening of the form gets a new code", once != once_of(a.get("/dashboard/clinics/new").get_data(as_text=True)))

form = {"csrf": csrf_of(a.get("/dashboard/clinics/new")), "name": "Trio Dentistry", "pms": "opendental",
        "OPENDENTAL_CUSTOMER_KEY": "K", "once": once}
before = set(clinic_registry.clinics())
r1 = a.post("/dashboard/clinics/new", data=form)
r2 = a.post("/dashboard/clinics/new", data=form)                    # the second click
new = set(clinic_registry.clinics()) - before
check("the first click adds the clinic and opens its Setup", r1.status_code == 302 and len(new) == 1
      and r1.headers["Location"].endswith(f"/dashboard/clinics/{next(iter(new), '?')}/setup"))
check("the second click with the same code adds nothing and opens the same clinic's Setup",
      r2.status_code == 302 and r2.headers["Location"] == r1.headers["Location"]
      and set(clinic_registry.clinics()) - before == new)
check("the activity log has one 'added clinic' for it", len(added()) == 1)

# a refused try (a missing key) doesn't use the code up: fixed and sent again, it adds the clinic
once2 = once_of(a.get("/dashboard/clinics/new").get_data(as_text=True))
before = set(clinic_registry.clinics())
bad = a.post("/dashboard/clinics/new", data=dict(form, once=once2, OPENDENTAL_CUSTOMER_KEY=""))
good = a.post("/dashboard/clinics/new", data=dict(form, once=once2))
check("a refused try keeps the code: the corrected form still adds the clinic",
      bad.status_code == 200 and good.status_code == 302 and len(set(clinic_registry.clinics()) - before) == 1)

# a new opening of the form (a new code) may add another clinic with the same name on purpose
before = set(clinic_registry.clinics())
r = a.post("/dashboard/clinics/new", data=dict(form, once=once_of(a.get("/dashboard/clinics/new").get_data(as_text=True))))
check("a new code adds a new clinic (same name allowed)", r.status_code == 302 and len(set(clinic_registry.clinics()) - before) == 1)

# two clicks at the SAME moment while saving is slow: still one clinic
real_add = clinic_registry.add


def slow_add(*args, **kw):
    time.sleep(0.6)
    return real_add(*args, **kw)


clinic_registry.add = slow_add
once3 = once_of(a.get("/dashboard/clinics/new").get_data(as_text=True))
b = app.test_client()
login(b, "boss@profoundmarketing.com")
before, out = set(clinic_registry.clinics()), []
ts = [threading.Thread(target=lambda c=c: out.append(c.post("/dashboard/clinics/new", data=dict(
    form, csrf=csrf_of(c.get("/dashboard/clinics/new")), once=once3)))) for c in (a, b)]
for t in ts:
    t.start()
for t in ts:
    t.join()
clinic_registry.add = real_add
check("two clicks at the same moment while it's slow: one clinic, both open it",
      len(set(clinic_registry.clinics()) - before) == 1 and len(out) == 2
      and all(x.status_code == 302 for x in out) and out[0].headers["Location"] == out[1].headers["Location"])

js = open(os.path.join(HERE, "dashboard", "static", "ui.js"), encoding="utf-8").read()
check("ui.js: a form marked data-once ignores a second submit", "data-once" in js)
if shutil.which("node"):
    handler = js[js.index("// One click (Dec 7)"):]
    run = r"""
var subs = [], shows = [];
var window = {addEventListener: function(t, f){ if (t === "pageshow") shows.push(f); }};
var document = {addEventListener: function(t, f){ if (t === "submit") subs.push(f); },
                querySelectorAll: function(){ return [form]; }};
var btn = {disabled: false, textContent: "Save and continue"};
var form = {attrs: {"data-once": ""}, hasAttribute: function(n){ return n in this.attrs; },
            setAttribute: function(n, v){ this.attrs[n] = v; }, removeAttribute: function(n){ delete this.attrs[n]; },
            querySelectorAll: function(s){ return s.indexOf("submit") >= 0 ? [btn] : []; }};
function ev(){ return {target: form, stopped: false, preventDefault: function(){ this.stopped = true; }}; }
""" + handler + r"""
var e1 = ev(), e2 = ev();
subs.forEach(function(f){ f(e1); }); subs.forEach(function(f){ f(e2); });
var r = [e1.stopped, e2.stopped, btn.disabled];
shows.forEach(function(f){ f({persisted: true}); });
r.push(btn.disabled);
var e3 = ev(); subs.forEach(function(f){ f(e3); }); r.push(e3.stopped);
var other = {attrs: {}, hasAttribute: function(n){ return n in this.attrs; }}; var e4 = {target: other, stopped: false,
    preventDefault: function(){ this.stopped = true; }};
subs.forEach(function(f){ f(e4); }); subs.forEach(function(f){ f(e4); }); r.push(e4.stopped);
console.log(JSON.stringify(r));
"""
    got = subprocess.run(["node", "-e", run], capture_output=True, text=True)
    check("ui.js run: 1st submit goes, 2nd is stopped, button greyed; back-button page is usable again; "
          "other forms untouched", got.stdout.strip() == "[false,true,true,false,false,false]")
    if got.stdout.strip() != "[false,true,true,false,false,false]":
        print(got.stdout, got.stderr)
else:
    print("(node not installed: the ui.js run is skipped)")

shutil.rmtree(ROOT, ignore_errors=True)
print("\nall passed" if not failed else f"\n{failed} FAILED")
sys.exit(1 if failed else 0)

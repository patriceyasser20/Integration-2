"""GHL's external tracking on the online booking form (Dec 2): a clinic's tracking ID (Settings > External Tracking in
its GHL) is saved with its clinic details; the booking form then loads GHL's tracking script once (unless the
website already has it), so GHL records the visit and the patient-info form, named after the booking form.
    python test_tracking.py"""
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dashboard import booking   # noqa: E402

TK = "tk_1b83360346154c35b5ae4b546671eb2a"
SNIPPET = ('<script\n  src="https://link.msgsndr.com/js/external-tracking.js"\n  data-tracking-id="' + TK + '">\n'
           '</script>')
cur = {"clinic": {"name": "Aroma", "tracking_id": "tk_old0000000000000000"}}

out = booking._clinic_details({"c_name": "Aroma", "c_tracking": TK}, cur)
assert out["tracking_id"] == TK, out
out = booking._clinic_details({"c_name": "Aroma", "c_tracking": SNIPPET}, cur)
assert out["tracking_id"] == TK, "the whole snippet pasted: its tracking ID is kept"
out = booking._clinic_details({"c_name": "Aroma", "c_tracking": ""}, cur)
assert "tracking_id" not in out, "emptied: no tracking any more"
for bad in ("abc", "tk_", "tk_12 34", 'tk_123456789"><script>', "<script src=x></script>"):
    try:
        booking._clinic_details({"c_name": "Aroma", "c_tracking": bad}, cur)
        raise AssertionError(f"accepted {bad!r}")
    except ValueError as ex:
        assert "tracking" in str(ex), ex
print("ok  dashboard: the tracking ID (or the whole pasted snippet) saved with the clinic details; junk refused")

page = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "dashboard", "templates", "_booking_body.html"),
            encoding="utf-8").read()
assert 'name="c_tracking"' in page and "External Tracking" in page
print("ok  dashboard: the Clinic details card has the tracking ID box")

src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "scheduler_widget.js"), encoding="utf-8").read()
assert "S.cfg = c; track(c.clinic || {}); preload(); render();" in src
assert "<form class=\"card\" novalidate data-form name=\"' + esc(formName()) + '\">" in src
js = src.split("function track(", 1)[1]
js = "function track(" + js.split("\n  }\n", 1)[0] + "\n  }\n"
test = r"""
var added = [], existing = null;
var document = {
  querySelector: function (q) { return q === 'script[data-tracking-id]' ? existing : null; },
  createElement: function (t) { return { tag: t, attrs: {}, setAttribute: function (k, v) { this.attrs[k] = v; } }; },
  body: { appendChild: function (el) { added.push(el); } }
};
""" + js + r"""
track({ tracking_id: "%s" });
var a = added.length === 1 && added[0].tag === "script" && added[0].src === "https://link.msgsndr.com/js/external-tracking.js"
  && added[0].attrs["data-tracking-id"] === "%s";
track({ tracking_id: "%s" });
var once = added.length === 1;
added = []; existing = {}; track.done = false; track({ tracking_id: "%s" });
var site = added.length === 0;
existing = null; track.done = false; track({}); track({ tracking_id: 'x"><img>' });
var none = added.length === 0;
console.log(JSON.stringify({ a: a, once: once, site: site, none: none }));
""" % (TK, TK, TK, TK)
res = json.loads(subprocess.run(["node", "-e", test], capture_output=True, text=True, check=True).stdout)
assert res == {"a": True, "once": True, "site": True, "none": True}, res
import config   # noqa: E402
import scheduler   # noqa: E402
from flask import Flask   # noqa: E402
config.SCHEDULER_CLINIC = {"name": "Aroma", "tracking_id": TK}
app = Flask(__name__)
scheduler.init(app, lambda k, v: None)
j = app.test_client().get("/scheduler/config").get_json()
assert j["clinic"]["tracking_id"] == TK, j.get("clinic")
print("ok  booking form: loads GHL's tracking script with the clinic's ID, once; not when the website already has "
      "it; never with no ID or a bad one")
# GHL's tracker can't see inside the booking form's shadow DOM: once a patient's appointment is booked (Dec 11:
# after Reserve appointment worked; Dec 10: not at Continue any more) the form hands it an off-screen copy of each
# patient's contact fields only (no birth date, gender or notes), which GHL's own watcher catches; then removed
assert "S.step = 2; render();" in src and "ghlMirror(S.f)" not in src
_bk = src.split("function book()", 1)[1]
assert "ghlMirror" not in _bk.split("fetch(", 1)[0] and "mirrorBooked(all, x.j.appointments);" in _bk
assert "if (rows && !(r && r.ok)) return;" in src and "if (!g) return ghlMirror(p.f);" in src   # booked only
# (Dec 11) only the phone / email the patient's own contact has (test_family_workflow.py runs it in a browser)
js = src.split("function ghlMirror(", 1)[1]
js = "function ghlMirror(" + js.split("\n  }\n", 1)[0] + "\n  }\n"
fake = r"""
var body = [], submitted = [], tracker = null, siteScript = null;
function el(tag) { return { tag: tag, kids: [], attrs: {}, style: {}, listeners: {},
  setAttribute: function (k, v) { this.attrs[k] = v; }, appendChild: function (c) { this.kids.push(c); },
  addEventListener: function (k, f) { this.listeners[k] = f; },
  requestSubmit: function () { var ev = { prevented: false, preventDefault: function () { this.prevented = true; } };
    this.listeners.submit(ev); submitted.push({ form: this, prevented: ev.prevented }); },
  remove: function () { var i = body.indexOf(this); if (i >= 0) body.splice(i, 1); } }; }
var window = { get _lcTracking() { return tracker; } };
var document = { createElement: el, querySelector: function (q) { return q === 'script[data-tracking-id]' ? siteScript : null; },
  body: { appendChild: function (c) { body.push(c); } } };
var S = { cfg: { title: "Emergency" } };
function formName() { return "Online booking - " + S.cfg.title; }
""" + js + r"""
var f = { first_name: "Jan", last_name: "Mark", phone: "416 555 0123", email: "jan@x.ca", birth_date: "1990-01-01",
          gender: "Female", notes: "toothache" };
var off = ghlMirror(f) === false && body.length === 0;
tracker = { tracker: {} };
var on = ghlMirror(f) === true && body.length === 1;
var fm = body[0], names = fm.kids.filter(function (k) { return k.tag === "input"; }).map(function (k) { return k.name + "=" + k.value; });
var hidden = fm.kids.some(function (k) { return k.type === "hidden"; }) || /display\s*:\s*none|visibility\s*:\s*hidden|opacity\s*:\s*0/.test(fm.style.cssText);
setTimeout(function () {
  var sent = submitted.length === 1 && submitted[0].prevented;
  setTimeout(function () {
    console.log(JSON.stringify({ off: off, on: on, id: fm.id, name: fm.attrs.name, names: names, hidden: hidden,
      offscreen: /left\s*:\s*-\d+px/.test(fm.style.cssText), sent: sent, removed: body.length === 0 }));
  }, 2100);
}, 20);
"""
res = json.loads(subprocess.run(["node", "-e", fake], capture_output=True, text=True, check=True).stdout)
assert res == {"off": True, "on": True, "id": "Online booking - Emergency", "name": "Online booking - Emergency",
               "names": ["first_name=Jan", "last_name=Mark", "phone=416 555 0123", "email=jan@x.ca"],
               "hidden": False, "offscreen": True, "sent": True, "removed": True}, res
print("ok  booking form: at Next Step GHL's tracker gets an off-screen copy of the contact fields only (name, phone, "
      "email), submitted once (the page doesn't move) and then removed; nothing without GHL's tracker on the page")
print("\nALL TRACKING TESTS PASSED")

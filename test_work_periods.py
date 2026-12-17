"""Opening hours as Work · Exclude · Work (Dec 7): each day a first work period, the excluded time between, and a
second work period, on the clinic's hours (Setup / Online booking) and on a booking form's own hours. Saved exactly as
before (the day's hours + its excluded time).  python test_work_periods.py"""
import json
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_ghl_only_dashboard.py"), encoding="utf-8").read()
exec(src.split('puts.clear()\nr = a.post(base + "/booking", data=form)')[0])   # bk100001, a form on CAL-1, admin (a)
from werkzeug.datastructures import MultiDict  # noqa: E402

from dashboard import booking_forms, work_periods as wp  # noqa: E402
from dashboard import calendars as _cals  # noqa: E402
_cals.set_booking_alerts = lambda *x, **k: None   # (Dec 17) a Setup Save sets the calendars' GHL email once: no GHL here
_cals.team_member_email = lambda *x, **k: ""
failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


print("--- the three ranges, and back")
check("a day with a lunch: 9-12, 12-13 excluded, 13-5", wp.rows("09:00", "17:00", ["12:00", "13:00"])
      == (["09:00", "12:00"], ["12:00", "13:00"], ["13:00", "17:00"]))
check("a day without one: one work period, the rest empty", wp.rows("09:00", "17:00", None)
      == (["09:00", "17:00"], ["", ""], ["", ""]))


def day0(**kw):
    f = {"open_0": "1", "w1f_0": "", "w1t_0": "", "w2f_0": "", "w2t_0": "", "ex_from_0": "", "ex_to_0": ""}
    f.update({k + "_0": v for k, v in kw.items()})
    out, err = wp.to_old_fields(MultiDict(f))
    return err or (out.get("from_0"), out.get("to_0"), out.get("ex_from_0"), out.get("ex_to_0"))


check("two work periods: the day 9-5, the time between excluded",
      day0(w1f="09:00", w1t="12:00", w2f="13:00", w2t="17:00") == ("09:00", "17:00", "12:00", "13:00"))
check("...with the Exclude typed to match: the same", day0(w1f="09:00", w1t="12:00", w2f="13:00", w2t="17:00",
                                                           ex_from="12:00", ex_to="13:00") == ("09:00", "17:00", "12:00", "13:00"))
check("one work period and an Exclude inside it: kept as typed",
      day0(w1f="09:00", w1t="17:00", ex_from="12:00", ex_to="13:00") == ("09:00", "17:00", "12:00", "13:00"))
check("two periods that touch (no gap): one day, nothing excluded",
      day0(w1f="09:00", w1t="12:00", w2f="12:00", w2t="17:00") == ("09:00", "17:00", "", ""))
check("an Exclude that isn't the gap between them: explained", "time between the two work periods (12:00–13:00)"
      in day0(w1f="09:00", w1t="12:00", w2f="13:00", w2t="17:00", ex_from="12:30", ex_to="13:00"))
check("the second period starting before the first ends: explained", "must start after the first one ends"
      in day0(w1f="09:00", w1t="14:00", w2f="13:00", w2t="17:00"))
check("half a second period: explained", "both times of the second work period" in day0(w1f="09:00", w1t="12:00", w2f="13:00"))
old = MultiDict({"open_0": "1", "from_0": "09:00", "to_0": "17:00"})
check("a page opened before this change (no work periods sent): read as before", wp.to_old_fields(old) == (old, None))

print("--- the clinic's hours on the page")
SETUP = "/dashboard/clinics/bk100001/setup"
clinic_registry.update_settings("bk100001", {"CFG_SCHEDULER_HOURS": json.dumps({"0": [["09:00", "17:00"]]}),
                                             "CFG_SCHEDULER_BREAKS": json.dumps({"0": [["12:00", "13:00"]]})})
_real_probe = clinics.PROBE


def probe_settings(cid):   # the settings as the clinic reads them (this test's probe reads none)
    d = _real_probe(cid)
    st = (clinic_registry.get(cid) or {}).get("settings") or {}
    d["settings"] = {k[4:]: {"secret": False, "value": json.loads(v)} for k, v in st.items()
                     if k.startswith("CFG_SCHEDULER_")}
    return d


clinics.PROBE = probe_settings
page = a.get(SETUP).get_data(as_text=True)
hrs = page[page.index('id="hours"'):]
hrs = hrs[:hrs.index("</table>")]
mon = re.search(r'<tr[^>]*data-row="0".*?</tr>', hrs, re.S)
mon = mon.group(0) if mon else ""


def val(name):
    m = re.search(rf'name="{name}" value="([^"]*)"', mon)
    return m.group(1) if m else None


check("Monday shows Work 9-12, Exclude 12-1, Work 1-5", [val(x) for x in ("w1f_0", "w1t_0", "ex_from_0", "ex_to_0", "w2f_0", "w2t_0")]
      == ["09:00", "12:00", "12:00", "13:00", "13:00", "17:00"])
check("in that order on the row, labelled Work, Exclude, Work",
      mon.find('name="w1f_0"') < mon.find('name="ex_from_0"') < mon.find('name="w2f_0"') and mon.count(">Work<") == 2 and ">Exclude<" in mon)
tue = re.search(r'<tr[^>]*data-row="1".*?</tr>', hrs, re.S).group(0)
check("a day without a lunch: one work period, the second empty",
      re.search(r'name="w2f_1" value=""', tue) is not None and re.search(r'name="w1t_1" value="17:00"', tue) is not None)
form = dict(form, csrf=csrf_of(a.get(SETUP)), **{"from": "setup"})
for k in ("from_0", "to_0", "from_5", "to_5"):
    form.pop(k, None)
form.update(w1f_0="08:00", w1t_0="11:30", ex_from_0="11:30", ex_to_0="12:30", w2f_0="12:30", w2t_0="16:00",
            w1f_5="13:00", w1t_5="17:00", w2f_5="", w2t_5="")
r = a.post(base + "/booking", data=form)
st = clinic_registry.get("bk100001")["settings"]
check("saved as before: Monday 8-4 with 11:30-12:30 excluded, Saturday 1-5",
      r.status_code == 302 and json.loads(st["CFG_SCHEDULER_HOURS"]) == {"0": [["08:00", "16:00"]], "5": [["13:00", "17:00"]]}
      and json.loads(st["CFG_SCHEDULER_BREAKS"]) == {"0": [["11:30", "12:30"]]})
form["csrf"] = csrf_of(a.get(SETUP))
r = a.post(base + "/booking", data=dict(form, ex_from_0="11:00"))
check("a mismatch: the page explains it and nothing is saved", r.status_code == 200
      and "time between the two work periods" in r.get_data(as_text=True)
      and json.loads(clinic_registry.get("bk100001")["settings"]["CFG_SCHEDULER_BREAKS"]) == {"0": [["11:30", "12:30"]]})

print("--- a booking form's own hours")
own = MultiDict({"hours_mode": "own", "open_2": "1", "w1f_2": "10:00", "w1t_2": "12:00", "ex_from_2": "", "ex_to_2": "",
                 "w2f_2": "14:00", "w2t_2": "18:00"})
check("a form's own hours: Wednesday 10-6 with 12-2 excluded", booking_forms._hours_and_break(own)
      == ({"2": [["10:00", "18:00"]]}, {"2": [["12:00", "14:00"]]}, None))
ed = a.get(base + "/booking/forms/main").get_data(as_text=True)
ownh = ed[ed.index('id="ownhours"'):]
check("the form editor's own hours show Work · Exclude · Work too",
      all(f'name="{n}_0"' in ownh for n in ("w1f", "w1t", "ex_from", "ex_to", "w2f", "w2t")))

js = open(os.path.join(HERE, "dashboard", "static", "ui.js"), encoding="utf-8").read()
if shutil.which("node"):
    handler = js[js.index("// Work · Exclude · Work (Dec 7)"):]
    run = r"""
var inputs = {}, handlers = {};
function inp(n, v){ inputs[n] = {name: n, value: v, focus: function(){}}; return inputs[n]; }
var row = {q: function(n){ return inputs[n]; }, getAttribute: function(){ return "0"; },
           querySelector: function(s){ var m = s.match(/name=([a-z_0-9]+)/); return m ? inputs[m[1]] : null; }};
["w1f_0","w1t_0","ex_from_0","ex_to_0","w2f_0","w2t_0"].forEach(function(n){ inp(n, ""); inputs[n].closest = function(){ return row; }; });
var document = {addEventListener: function(t, f){ (handlers[t] = handlers[t] || []).push(f); }};
""" + handler + r"""
function set(n, v, t){ inputs[n].value = v; (handlers[t || "change"] || []).forEach(function(f){ f({target: inputs[n]}); }); }
inputs.w1f_0.value = "09:00"; inputs.w1t_0.value = "17:00";
set("ex_from_0", "12:00"); set("ex_to_0", "13:00");
var r1 = [inputs.w1t_0.value, inputs.w2f_0.value, inputs.w2t_0.value];
set("w1t_0", "11:30"); var r2 = inputs.ex_from_0.value;
var btn = {closest: function(s){ return s.indexOf("data-row") >= 0 ? row : null; }};
(handlers.click || []).forEach(function(f){ f({target: {closest: function(s){ return s.indexOf("data-exclear") >= 0 ? btn : null; }}}); });
var r3 = [inputs.w1t_0.value, inputs.w2f_0.value, inputs.w2t_0.value, inputs.ex_from_0.value];
console.log(JSON.stringify([r1, r2, r3]));
"""
    got = subprocess.run(["node", "-e", run], capture_output=True, text=True)
    want = '[["12:00","13:00","17:00"],"11:30",["17:00","","",""]]'
    check("ui.js: typing an Exclude splits the day into the two work periods; moving the first period's end moves the "
          "Exclude; × joins them back into one", got.stdout.strip() == want)
    if got.stdout.strip() != want:
        print(got.stdout, got.stderr)
else:
    print("(node not installed: the ui.js run is skipped)")

print("\nall passed" if not failed else f"\n{failed} FAILED")
sys.exit(1 if failed else 0)

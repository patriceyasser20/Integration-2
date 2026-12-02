"""The form editor, part 5 (Dec 2):  python test_part5.py
"Add service" instead of three empty rows, services dragged into order, a red trash icon instead of the Remove box,
switches instead of tick boxes, the pictures in a drop-down, no "All visit types" box, a Preview button, and website
code as an iframe (works on Lovable and any other site)."""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_booking_forms_od_screen.py"), encoding="utf-8").read()
exec(src.split("before = {k: st()[k]")[0])          # an Open Dental clinic (od100001) on the dashboard, boss signed in
from dashboard import booking_forms  # noqa: E402


def types_now():
    return json.loads(st()["CFG_SCHEDULER_TYPES"])


def forms_now():
    return json.loads(st().get("CFG_SCHEDULER_FORMS") or "[]")


ids0 = [t["id"] for t in types_now()]
assert len(ids0) >= 2, ids0

# ── 1. the editor's look ──
ed = a.get(base + "/forms/new").get_data(as_text=True)
assert 'name="all_types"' not in ed and "All visit types" not in ed and "Or tick the ones" not in ed
assert 'name="new_name_0"' not in ed                                         # no empty rows any more
tpl = ed.split('<template id="newsvc">')[1].split("</template>")[0]           # one blank row, copied by "Add service"
for n in ("new_name___i__", "new_min___i__", "new_icon___i__", "new_codes___i__", "new_op___i__"):
    assert f'name="{n}"' in tpl, n
assert 'class="trash"' in tpl and 'class="grip"' in tpl
assert re.search(r'<button type="button"[^>]*data-add-svc[^>]*>\+ Add service</button>', ed)
assert re.search(r'<input type="hidden" name="order" value="' + ",".join(ids0) + '"', ed), "the order, as saved"
for i in ids0:
    row = ed.split(f'data-id="{i}"')[1].split("</tr>")[0]
    assert re.search(r'<tr class="svc-row" data-id="' + re.escape(i) + '"', ed) and 'class="grip"' in row
    trash = re.search(r'<label class="trash"[^>]*>\s*<input type="checkbox" class="vh" name="remove_' + re.escape(i), row)
    assert trash, i                                                           # the red trash icon is the Remove box
    assert re.search(r'<details class="icpick">\s*<summary[^>]*>', row) and f'name="icon_{i}"' in row
assert " Remove</label>" not in ed
assert "/dashboard/static/form_editor.js" in ed
assert "data-preview" not in ed                                              # a new form has nothing to preview yet
css = ed.split("<style>")[-1].split("</style>")[0]
assert re.search(r"input\[type=checkbox\]:not\(\.vh\)\{[^}]*appearance:none", ed)   # switches (every page since part 8)
assert ".trash" in css and "var(--red)" in css.split(".trash")[1][:200]
print("ok  editor: Add service (no empty rows), drag handles and order, red trash, switches, picture drop-down")

ed = a.get(base + "/forms/main").get_data(as_text=True)
pv = re.search(r'<a [^>]*data-preview[^>]*>Preview</a>', ed)
assert pv and 'href="https://pc.example.com/c/od100001/scheduler"' in pv.group(0) and 'target="_blank"' in pv.group(0)
assert ed.index("Save form") < ed.index("data-preview")                     # beside Save form
for i in ids0:                                                               # Form 1 offers every service: all on
    assert re.search(r'name="type_' + re.escape(i) + r'" value="1"[^>]*checked', ed), i
print("ok  Preview opens the saved form in a new tab; Form 1 shows every service switched on")

# ── 2. saving ──
main = dict(title="", hours_mode="clinic", **{f"type_{i}": "1" for i in ids0})
r = save(base + "/forms/main", **main)
assert r.status_code == 302 and forms_now()[0]["types"] == "*"            # still every service, new ones included
r = save(base + "/forms/main", **dict(main, **{f"type_{ids0[0]}": None}))
assert r.status_code == 302 and forms_now()[0]["types"] == ids0[1:]        # one switched off: a list
r = save(base + "/forms/main", **main)
assert forms_now()[0]["types"] == ids0                                      # all on again, but it was a list: a list
r = save(base + "/forms/new", title="Kids", hours_mode="clinic", **{f"type_{i}": "1" for i in ids0})
assert r.status_code == 302 and forms_now()[-1]["types"] == ids0          # a new form: always its list
print("ok  'every service' (*) is kept only on a form that had it and still has every service on")

rev = list(reversed(ids0))
r = save(base + "/forms/main", **main, order=",".join(rev))
assert r.status_code == 302 and [t["id"] for t in types_now()] == rev     # dragged: the clinic's order changes
r = save(base + "/forms/main", **main, order="nope," + rev[0])
assert [t["id"] for t in types_now()] == rev                               # unknown / missing ids: order kept
r = save(base + "/forms/main", **main, order="new_7," + ",".join(rev),
         new_name_7="Whitening", new_min_7="60", new_icon_7="sparkle", new_codes_7="", new_op_7="")
assert r.status_code == 302, r.get_data(as_text=True)[-300:]
assert [t["id"] for t in types_now()] == ["whitening"] + rev               # any row number; placed where dragged
assert "whitening" in forms_now()[0]["types"]
r = save(base + "/forms/main", **main, new_name_12="Too far", new_min_12="30", new_icon_12="tooth")
assert "Too far" not in json.dumps(types_now())                            # row numbers stop at 10 (MAX_TYPES)
print("ok  drag order saved to the clinic's services (new ones too); any 'Add service' row number up to 10")

# ── 3. website code: an iframe only (Dec 2: works on Lovable and any other site) ──
e = booking_forms.embed("https://pc.example.com", "od100001", "kids")
assert e == {"link": "https://pc.example.com/c/od100001/scheduler?form=kids",
             "code": '<iframe src="https://pc.example.com/c/od100001/scheduler?form=kids" title="Book an appointment" width="100%" height="1500" frameborder="0" loading="lazy"></iframe>'}
legacy = booking_forms.embed("https://pc.example.com", "od100001", "main", legacy=True)
assert legacy["code"] == '<iframe src="https://pc.example.com/c/od100001/scheduler" title="Book an appointment" width="100%" height="1500" frameborder="0" loading="lazy"></iframe>'
page = a.get(base).get_data(as_text=True)
card = page.split('id="forms"')[1]
assert "react-" not in card and "React site" not in card and "BookingForm" not in card
assert "&lt;iframe src=" in card and "widget.js" not in card and "&lt;script" not in card
assert re.search(r'<p class="small"[^>]*>Website code \(an iframe: paste it where the form should appear\)</p>', card)
widget = open(os.path.join(HERE, "scheduler_widget.js"), encoding="utf-8").read()
start = widget.index("if (!host) return;")
assert "if (host.shadowRoot) return;" in widget[start:start + 200]      # loaded twice (React): one form, no error
print("ok  website code: one iframe of the form's page (any site, Lovable too); the widget still loads once")

# ── 4. the editor's script: loaded from the dashboard (the security rules allow no script in the page) ──
js = open(os.path.join(HERE, "dashboard", "static", "form_editor.js"), encoding="utf-8").read()
for hook in ("data-add-svc", "newsvc", "__i__", "pointerdown", "name=order", "data-preview", "icpick", "ArrowUp"):
    assert hook in js, hook
print("\nALL PART 5 TESTS PASSED")

"""Polish (Dec 2, part 6):  python test_part6.py
A successful save says just "Saved" (green); the Activity log is the sidebar's last item; Change password only in the
account menu; the Clinic details card laid out with the logo on its own, without the two lines of text at its end."""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_booking_forms_od_screen.py"), encoding="utf-8").read()
exec(src.split("before = {k: st()[k]")[0])          # an Open Dental clinic (od100001) on the dashboard, boss signed in
from dashboard import booking  # noqa: E402

HOURS = dict(c_name="Welland", step="30", notice="4", window="60", closed="",
             open_0="1", from_0="09:00", to_0="17:00")

# ── 1. "Saved" ──
r = save(base, **HOURS).get_data(as_text=True)
note = re.search(r'<div class="saved" role="status">(.*?)</div>', r, re.S)
assert note and re.sub(r"<svg.*?</svg>", "", note.group(1), flags=re.S).strip() == "Saved", r[-600:]
assert "Applied:" not in r and "restarted with the new settings" not in r
real_over = booking.overridden
booking.overridden = lambda cid, names=booking.NAMES: ["SCHEDULER_STEP_MINUTES"]   # something still needs doing
r = save(base, **HOURS).get_data(as_text=True)
booking.overridden = real_over
assert 'class="saved"' not in r and "Saved. Note:" in r and "also set on Render" in r   # then the words stay
base_css = r.split("<style>")[1].split("</style>")[0]
assert re.search(r"\.saved\{[^}]*color:var\(--green\)[^}]*border:1\.5px solid var\(--green\)", base_css)
src_app = open(os.path.join(HERE, "dashboard", "app.py"), encoding="utf-8").read()
assert src_app.count("note = _saved(cid") == 2 and "note=_saved(cid)" in src_app          # online booking, chairs, pipeline
forms_card = open(os.path.join(HERE, "dashboard", "templates", "_forms_card.html"), encoding="utf-8").read()
assert "Paste the code below" not in forms_card and 'class="saved"' in forms_card
print("ok  a successful save says just 'Saved' (green); a warning keeps its words")

# ── 2. the sidebar ──
page = a.get(base).get_data(as_text=True)
side = page.split('<nav class="side"')[1].split("<main>")[0]   # (the open clinic's sub-menu is a nav too, Dec 4)
links = re.findall(r"<a [^>]*>(?:<svg.*?</svg>)?([^<]+)</a>", side, re.S)
assert links[-1] == "Activity log", links
assert "Change password" not in side and ">You<" not in side
acc = page.split('class="account')[1].split("</details>")[0]
assert ">Change password</a>" in acc
print("ok  sidebar: Activity log last; Change password only in the account menu")

# ── 3. Clinic details ──
card = page.split("Clinic details</h3>")[1].split('<div class="card">')[0]
assert "With it, GHL records" not in card and "Customer Booked Appointment" not in card
assert 'class="cdgrid"' in card and 'class="logobox"' in card and 'class="cdfields"' in card
assert re.search(r'<label class="upl"><input type="file" class="vh" name="c_logo_file"[^>]*data-logo-file>Upload logo</label>', card)
for n in ("c_name", "c_phone", "c_email", "c_address", "c_tracking"):
    assert f'name="{n}"' in card, n
assert card.index('name="c_name"') < card.index('name="c_phone"') < card.index('name="c_address"') < card.index('name="c_tracking"')
assert "External Tracking" in card                                    # where to find the ID: in its label
ui = open(os.path.join(HERE, "dashboard", "static", "ui.js"), encoding="utf-8").read()
assert "data-logo-file" in ui and "readAsDataURL" in ui and "1024 * 1024" in ui   # preview (data: is allowed), size check
print("ok  Clinic details: logo on its own with Upload logo, the fields in a grid, the two lines of text gone")
print("\nALL PART 6 TESTS PASSED")

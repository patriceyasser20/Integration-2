"""Polish (Dec 2, part 8):  python test_part8.py
The Setup page is a normal clinic tab (the clinic's tabs on it; the sidebar shows the clinic, not "Add a clinic");
no Lunch break on a form (each day's Exclude does it: the clinic's Opening hours, or the form's own hours); every tick
box is a switch; an Open Dental schedule day (Saturday) lines up with the other days; the services' "Icon" column."""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_booking_forms_od_screen.py"), encoding="utf-8").read()
exec(src.split("before = {k: st()[k]")[0])          # an Open Dental clinic (od100001) on the dashboard, boss signed in
from dashboard import booking_forms  # noqa: E402

# ── 1. Setup: a normal tab ──
page = a.get("/dashboard/clinics/od100001/setup").get_data(as_text=True)
tabs = page.split('<nav class="tabs"')[1].split("</nav>")[0]
assert re.search(r'data-tab="setup" class="on"', tabs), tabs                   # the clinic's tabs, Setup on
assert "data-tab=\"overview\"" in tabs and 'data-tab="booking"' in tabs
side = page.split('<nav class="side"')[1].split("</nav>")[0]
add = re.search(r'<a href="/dashboard/clinics/new" class="([^"]*)"', side)
assert add and "on" not in add.group(1).split(), add.group(0)                  # "Add a clinic" not lit
assert re.search(r'class="on" href="/dashboard/opendental/od100001"', side)    # the clinic is
assert "<h1>Set up " not in page and page.count("<h1>") == 1
page = a.get("/dashboard/clinics/new").get_data(as_text=True)
side = page.split('<nav class="side"')[1].split("</nav>")[0]
assert re.search(r'<a href="/dashboard/clinics/new" class="on"', side)          # lit on its own page only
print("ok  Setup: the clinic's tabs with Setup on; the sidebar shows the clinic, not 'Add a clinic'")

# ── 2. no Lunch break on a form; its own hours have Exclude per day ──
ed = a.get(base + "/forms/new").get_data(as_text=True)
assert "Lunch break" not in ed and 'name="break_on"' not in ed and 'name="break_from"' not in ed
own = ed.split('id="ownhours"')[1].split("</table>")[0]
assert 'name="ex_from_0"' in own and 'name="ex_to_6"' in own and "Exclude" in own
r = save(base + "/forms/new", title="Mornings", hours_mode="own", open_0="1", from_0="08:00", to_0="13:00",
         ex_from_0="10:00", ex_to_0="10:30", open_1="1", from_1="08:00", to_1="12:00", ex_from_1="", ex_to_1="",
         **{"type_np-exam": "1"})
assert r.status_code == 302, r.get_data(as_text=True)[-400:]
fm = [x for x in json.loads(st()["CFG_SCHEDULER_FORMS"]) if x["id"] == "mornings"][0]
assert fm["hours"] == {"0": [["08:00", "13:00"]], "1": [["08:00", "12:00"]]} and fm["breaks"] == {"0": [["10:00", "10:30"]]}
ed = a.get(base + "/forms/mornings").get_data(as_text=True)
assert 'name="ex_from_0" value="10:00"' in ed and 'name="ex_to_0" value="10:30"' in ed
for bad, says in [(dict(ex_from_0="12:00", ex_to_0="14:00"), "inside"), (dict(ex_from_0="10:30", ex_to_0="10:00"), "before"),
                  (dict(ex_from_0="10:00", ex_to_0=""), "both")]:
    r = save(base + "/forms/mornings", title="Mornings", hours_mode="own", open_0="1", from_0="08:00", to_0="13:00",
             **{"type_np-exam": "1"}, **bad)
    assert r.status_code == 200 and says in r.get_data(as_text=True), (bad, r.get_data(as_text=True)[-300:])
r = save(base + "/forms/mornings", title="Mornings", hours_mode="clinic", **{"type_np-exam": "1"})
fm = [x for x in json.loads(st()["CFG_SCHEDULER_FORMS"]) if x["id"] == "mornings"][0]
assert fm["hours"] is None and fm["breaks"] is None                     # the clinic's hours: the clinic's Exclude
old = {"0": [["09:00", "17:00"]]}                                       # a form saved before (one break, every day)
assert booking_forms.day_breaks(old, [["12:00", "13:00"]]) == {"0": [["12:00", "13:00"]]}
assert booking_forms.day_breaks(old, {"0": [["12:00", "13:00"]]}) == {"0": [["12:00", "13:00"]]}
assert booking_forms.day_breaks(old, None) == {}
import scheduler  # noqa: E402
from datetime import date  # noqa: E402
mon, tue = date(2026, 12, 7), date(2026, 12, 8)                          # the booking form reads both ways
assert scheduler._form_day_breaks({"breaks": {"0": [["12:00", "13:00"]]}}, mon) == [["12:00", "13:00"]]
assert scheduler._form_day_breaks({"breaks": {"0": [["12:00", "13:00"]]}}, tue) == []
assert scheduler._form_day_breaks({"breaks": [["12:00", "13:00"]]}, tue) == [["12:00", "13:00"]]   # an older form
assert scheduler._form_day_breaks({}, mon) == [] and scheduler._form_day_breaks(None, mon) == []
sched = open(os.path.join(HERE, "scheduler.py"), encoding="utf-8").read()
assert "for span in _form_day_breaks(f, day):" in sched
print("ok  no Lunch break: a form's own hours have Exclude per day (checked like the clinic's); old breaks still work")

# ── 3. switches everywhere ──
page = a.get(base).get_data(as_text=True)
css = "".join(x.split("</style>")[0] for x in page.split("<style>")[1:])
base_css = page.split("<style>")[1].split("</style>")[0]
assert re.search(r"input\[type=checkbox\]:not\(\.vh\)\{[^}]*appearance:none", base_css)   # for every page
assert "input[type=checkbox]:not(.vh):checked::after" in base_css
print("ok  every tick box is a switch (all pages)")

# ── 4. an Open Dental schedule day lines up ──
clinic_registry.update_settings("od100001", {"CFG_SCHEDULER_OD_SCHEDULE_DAYS": json.dumps([5])})
page = a.get(base).get_data(as_text=True)
hrs = page.split('<table class="hrs">')[1].split("</table>")[0]
rows = re.findall(r"<tr[^>]*>(.*?)</tr>", hrs, re.S)
assert len(rows) == 7 and all(r.count("<td") == 3 for r in rows), [r.count("<td") for r in rows]   # day | hours | exclude
sat = rows[5]
assert 'class="odday"' in sat and "Open Dental schedule" in sat and 'name="ex_from_5"' in sat.split("<td")[3]
assert "Untick" not in page
print("ok  Opening hours: every day in three columns (day, hours, exclude); Saturday's Open Dental schedule lines up")

# ── 5. "Icon" ──
ed = a.get(base + "/forms/main").get_data(as_text=True)
head = ed.split('class="small muted"><th></th>')[1].split("</tr>")[0]
assert ">Icon</th>" in head and "Picture" not in ed and ": picture" not in ed and ": icon (" in ed
print("ok  services: the 'Icon' column")
print("\nALL PART 8 TESTS PASSED")

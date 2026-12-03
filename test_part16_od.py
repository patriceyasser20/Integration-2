"""Part 16 on an Open Dental / Oryx clinic's form editor (Dec 3):  python test_part16_od.py
Each service's name box is wide enough for a whole name, e.g. "New Patient Exam and Cleaning (Adult)"."""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_booking_forms_od_screen.py"), encoding="utf-8").read()
exec(src.split("before = {k: st()[k]")[0])          # an Open Dental clinic (od100001) on the dashboard, boss signed in

ed = a.get(base + "/forms/new").get_data(as_text=True)
rows = re.findall(r'<tr class="svc-row" data-id="([^"]+)">(.*?)</tr>', ed, re.S)
assert rows and all(re.search(r'<input type="text" class="svcname" name="name_', r) for _i, r in rows), rows[:1]
assert 'style="width:170px"' not in ed and ".svcname{width:320px" in ed
assert '<input type="text" class="svcname" name="new_name___i__"' in ed            # an added row too
print("ok  every service's name box (and an added one) is wide enough for a whole name")
print("\nALL PART 16 (OPEN DENTAL) TESTS PASSED")

"""No time offered twice (Dec 2, part 12):  python test_part12.py
Aroma's booking form listed 1:00-4:00 PM twice: a weekday saved as 9:00-5:00 (12-1 excluded) while its old second
part, 1:00-5:00, was still "kept as is". The booking form now merges overlapping hours, and the Opening hours card
shows a split day as one range with its gap as the Exclude (no "kept as is" hours any more)."""
import json
import os
import sys
from datetime import date, datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_booking_forms_od_screen.py"), encoding="utf-8").read()
exec(src.split("before = {k: st()[k]")[0])          # an Open Dental clinic (od100001) on the dashboard, boss signed in
import config  # noqa: E402
import scheduler  # noqa: E402
from dashboard import booking  # noqa: E402

# ── 1. the booking form: overlapping hours merged, every time once ──
FRI = date(2026, 12, 11)
config.PMS = "opendental"
config.SCHEDULER_OD_SCHEDULE_DAYS = []
config.SCHEDULER_HOURS = {4: [("09:00", "17:00"), ("13:00", "17:00")]}          # what Aroma has
config.SCHEDULER_BREAKS = {4: [["12:00", "13:00"]]}
config.SCHEDULER_STEP_MINUTES, config.SCHEDULER_CLOSED_DATES = 60, []
scheduler._cur_form = lambda: None
assert scheduler._windows(FRI) == [(540, 720), (780, 1020)], scheduler._windows(FRI)
starts = [c.strftime("%H:%M") for c in scheduler._candidates(FRI, 60, datetime.min)]
assert starts == ["09:00", "10:00", "11:00", "13:00", "14:00", "15:00", "16:00"], starts
config.SCHEDULER_HOURS = {4: [("13:00", "17:00"), ("09:00", "13:30"), ("09:00", "12:00")]}   # any order, any overlap
config.SCHEDULER_BREAKS = {}
assert scheduler._windows(FRI) == [(540, 1020)], scheduler._windows(FRI)
starts = [c.strftime("%H:%M") for c in scheduler._candidates(FRI, 60, datetime.min)]
assert len(starts) == len(set(starts)) == 8, starts
print("ok  booking form: overlapping hours merged, every time offered once (Aroma's 1-4 PM twice is gone)")

# ── 2. the Opening hours card: a split day is one range, its gap the Exclude ──
clinic_registry.update_settings("od100001", {
    "CFG_SCHEDULER_HOURS": json.dumps({"0": [["09:00", "12:00"], ["13:00", "17:00"]],               # split
                                       "1": [["09:00", "17:00"], ["13:00", "17:00"]],               # Aroma's
                                       "2": [["08:00", "10:00"], ["11:00", "12:00"], ["13:00", "16:00"]]}),
    "CFG_SCHEDULER_BREAKS": json.dumps({"1": [["12:00", "13:00"]]}), "CFG_SCHEDULER_OD_SCHEDULE_DAYS": "[]"})
page = a.get(base).get_data(as_text=True)
assert "13:00–17:00 (kept as is)" not in page and "13:00-17:00 (kept as is)" not in page
for d, frm, to, exf, ext in ((0, "09:00", "17:00", "12:00", "13:00"), (1, "09:00", "17:00", "12:00", "13:00"),
                             (2, "08:00", "16:00", "10:00", "11:00")):   # (Dec 7: shown as Work · Exclude · Work)
    assert f'name="w1f_{d}" value="{frm}"' in page and f'name="w2t_{d}" value="{to}"' in page, d
    assert f'name="w1t_{d}" value="{exf}"' in page and f'name="w2f_{d}" value="{ext}"' in page, d
    assert f'name="ex_from_{d}" value="{exf}"' in page and f'name="ex_to_{d}" value="{ext}"' in page, d
assert "12:00–13:00 (kept as is)" in page                                 # Wednesday's second gap: kept, as before
r = save(base, c_name="Welland", step="30", notice="4", window="60", closed="",
         open_0="1", from_0="09:00", to_0="17:00", ex_from_0="12:00", ex_to_0="13:00",
         open_1="1", from_1="09:00", to_1="17:00", ex_from_1="12:00", ex_to_1="13:00",
         open_2="1", from_2="08:00", to_2="16:00", ex_from_2="10:00", ex_to_2="11:00")
assert 'class="saved"' in r.get_data(as_text=True), r.get_data(as_text=True)[-400:]
st_now = st()
assert json.loads(st_now["CFG_SCHEDULER_HOURS"]) == {"0": [["09:00", "17:00"]], "1": [["09:00", "17:00"]],
                                                     "2": [["08:00", "16:00"]]}           # one range a day, no overlap
assert json.loads(st_now["CFG_SCHEDULER_BREAKS"]) == {"0": [["12:00", "13:00"]], "1": [["12:00", "13:00"]],
                                                      "2": [["10:00", "11:00"], ["12:00", "13:00"]]}
c = clinics.info("od100001", fresh=True)
assert booking.current(c)["hours"][1]["more"] == []
print("ok  Opening hours: a split day shows as one range with its gap excluded; saved without overlap, same times")
print("\nALL PART 12 TESTS PASSED")

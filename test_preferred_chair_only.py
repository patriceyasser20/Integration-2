"""A service books only into its preferred chair, with two switches (Dec 14, Patrice):  python test_preferred_chair_only.py
Before, a service tried its preferred chair first and went to any other free chair when that one was busy (Nicolas's
Dental Emergency, preferred Operatory 2, landed in Operatory 1). Now: preferred chair busy -> that time isn't offered
and can't be booked. "Any chair" (no preferred chair) books into any free chair as before. A preferred chair that
isn't bookable online any more (taken out of the map, or "online": false) falls back to any chair, so the service
never disappears from the form. Booking-only clinics' forms are not touched.
Switches (Dec 14, 10:13 AM): per service "Only this chair" (on by default); off -> "If busy, move to" a chair the
clinic picks (or any free chair). Per clinic "Allow double booking" (PREVENT_DOUBLE_BOOKING false): a busy time is
still offered and booked into the service's chair (its preferred one, else the first chair)."""
import os
import sys
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import config  # noqa: E402
import scheduler  # noqa: E402

fails = []


def check(name, ok):
    print(("PASS " if ok else "FAIL ") + name)
    if not ok:
        fails.append(name)


def cal_of(busy, s, e, want_op=None, type_id=None):
    c = scheduler._free_calendar(busy, s, e, want_op, type_id)
    return c and c["ghl_calendar_id"]


s, e = datetime(2026, 12, 15, 13, 0), datetime(2026, 12, 15, 13, 30)
saved = (config.CALENDAR_MAP, getattr(config, "PMS", None), scheduler._cur_form)
saved_dbl = getattr(config, "PREVENT_DOUBLE_BOOKING", True)
try:
    config.PMS = "opendental"
    config.CALENDAR_MAP = [{"op": 1, "ghl_calendar_id": "OP1"}, {"op": 2, "ghl_calendar_id": "OP2"},
                           {"op": 3, "ghl_calendar_id": "OP3"}, {"op": 9, "ghl_calendar_id": "HYG", "online": False}]
    scheduler._cur_form = lambda: {"id": "main", "ops": [], "types": "*"}     # an Open Dental clinic's form
    op2_busy = {"OP2": [(s, e)]}
    print("--- Open Dental")
    check("preferred chair free: books into it", cal_of({}, s, e, want_op="2") == "OP2")
    check("preferred chair 2 busy: NOT moved to chair 1 (Nicolas's case), the time is not free",
          cal_of(op2_busy, s, e, want_op="2") is None)
    check("...the same when the preferred chair comes as a number", cal_of(op2_busy, s, e, want_op=2) is None)
    check("other chairs busy, preferred free: books into the preferred one",
          cal_of({"OP1": [(s, e)], "OP3": [(s, e)]}, s, e, want_op="2") == "OP2")
    check("Any chair (no preferred chair): any free chair, as before",
          cal_of(op2_busy, s, e) == "OP1" and cal_of({"OP1": [(s, e)]}, s, e, want_op="") == "OP2")
    check("preferred chair no longer in the map: any free chair (the service doesn't vanish)",
          cal_of({}, s, e, want_op="7") == "OP1")
    check("preferred chair not bookable online (hygiene, online false): any free chair",
          cal_of({}, s, e, want_op="9") == "OP1")
    held = scheduler._with_holds({"OP1": [], "OP2": [], "OP3": []}, [(s, e)], "2")
    check("a held time (another patient on the same booking) uses up the preferred chair only",
          held["OP2"] == [(s, e)] and held["OP1"] == [] and
          scheduler._free_calendar(held, s, e, "2") is None)

    print("--- the service's switch: Only this chair OFF -> If busy, move to")
    config.SCHEDULER_TYPES = [{"id": "emergency", "name": "Dental Emergency", "minutes": 30, "op": 2,
                               "op_only": False, "op_else": 3},
                              {"id": "anyfree", "name": "Cleaning", "minutes": 30, "op": 2, "op_only": False},
                              {"id": "strict", "name": "Exam", "minutes": 30, "op": 2}]
    check("chair 2 busy, move to chair 3: chair 3", cal_of(op2_busy, s, e, "2", "emergency") == "OP3")
    check("chair 2 busy AND chair 3 busy: not chair 1 (only the chair picked)",
          cal_of({"OP2": [(s, e)], "OP3": [(s, e)]}, s, e, "2", "emergency") is None)
    check("chair 2 free: still chair 2 first", cal_of({}, s, e, "2", "emergency") == "OP2")
    check("move to 'Any free chair': the first free one", cal_of(op2_busy, s, e, "2", "anyfree") == "OP1")
    check("no switch saved yet (older services): only the preferred chair", cal_of(op2_busy, s, e, "2", "strict") is None)

    print("--- the clinic's switch: Allow double booking")
    config.PREVENT_DOUBLE_BOOKING = False
    check("allowed: the busy preferred chair is booked anyway (two appointments at once)",
          cal_of(op2_busy, s, e, "2", "strict") == "OP2")
    check("allowed: a free chair to move to still comes before double booking",
          cal_of(op2_busy, s, e, "2", "emergency") == "OP3")
    check("allowed, every chair busy, Any chair: the first chair",
          cal_of({"OP1": [(s, e)], "OP2": [(s, e)], "OP3": [(s, e)]}, s, e) == "OP1")
    config.PREVENT_DOUBLE_BOOKING = True
    check("not allowed (the default): the busy chair isn't booked", cal_of(op2_busy, s, e, "2", "strict") is None)
    del config.SCHEDULER_TYPES

    print("--- Oryx (preferred calendar)")
    config.PMS = "oryx"
    check("preferred calendar busy: not offered", cal_of(op2_busy, s, e, want_op="2") is None)
    check("preferred calendar free: books there", cal_of({"OP1": [(s, e)]}, s, e, want_op="2") == "OP2")

    print("--- booking-only clinic (not touched)")
    config.PMS = "ghl_only"
    scheduler._cur_form = lambda: {"id": "bk", "calendar": {"ghl_calendar_id": "CB"}, "types": ["x"]}
    check("its form's own calendar, whatever the service says", cal_of({}, s, e, want_op="2") == "CB")

    print("--- (Dec 28, Aroma) the chair's second switch: patients only see free times (ONLINE_FREE_OPS)")
    config.PMS = "opendental"
    config.CALENDAR_MAP = [{"op": n, "ghl_calendar_id": f"OP{n}"} for n in (1, 2, 3)]
    scheduler._cur_form = lambda: {"id": "main", "ops": [], "types": "*"}
    config.SCHEDULER_TYPES = [{"id": "emergency", "name": "Dental Emergency", "minutes": 30, "op": 2,
                               "op_only": False, "op_else": 3}, {"id": "strict", "name": "Exam", "minutes": 30, "op": 2}]
    config.PREVENT_DOUBLE_BOOKING, config.DOUBLE_BOOK_OPS = False, None
    check("not set: a taken time is still offered, as before", cal_of(op2_busy, s, e, "2", "strict") == "OP2")
    config.ONLINE_FREE_OPS = ["2"]
    check("on for chair 2: its taken time is not offered or booked online", cal_of(op2_busy, s, e, "2", "strict") is None)
    check("...a free time is, as always", cal_of({}, s, e, "2", "strict") == "OP2")
    check("...a visit that touches only part of the time is taken too",
          cal_of({"OP2": [(s - timedelta(minutes=20), s + timedelta(minutes=5))]}, s, e, "2", "strict") is None)
    check("...another chair keeps offering taken times", cal_of({"OP1": [(s, e)]}, s, e, "1", "x") == "OP1")
    check("...chair 2 busy, may move to chair 3: chair 3 when it's free", cal_of(op2_busy, s, e, "2", "emergency") == "OP3")
    config.ONLINE_FREE_OPS = '["2", "3"]'
    check("...both on (as text): both busy = not offered",
          cal_of({"OP2": [(s, e)], "OP3": [(s, e)]}, s, e, "2", "emergency") is None)
    config.ONLINE_FREE_OPS = [2]
    config.DOUBLE_BOOK_OPS = ["2"]
    import chair_rules
    check("the front desk's double booking in chair 2 stays allowed (the sync leaves it alone)", chair_rules.double_ok(2))
    check("...and with the chair's own list too, online only free times", cal_of(op2_busy, s, e, "2", "strict") is None)
    from flask import Flask
    app = Flask("t")
    app.register_blueprint(scheduler.bp)
    day = datetime.now().date() + timedelta(days=5)
    ten = datetime.combine(day, datetime.min.time()) + timedelta(hours=10)
    kept = {k: getattr(scheduler, k) for k in ("_busy", "_open_windows", "_clients")}
    scheduler._busy = lambda *x, **k: {"OP2": [(ten, ten + timedelta(minutes=30))]}
    scheduler._open_windows = lambda d: [(9 * 60, 12 * 60)]
    scheduler._clients = lambda: (None, None)

    def offered():
        j = app.test_client().get("/scheduler/availability?type=strict").get_json()
        return "10:00" in j["days"][day.isoformat()], "11:00" in j["days"][day.isoformat()]

    def booked():   # the whole answer, so a wrong field in here isn't mistaken for a refusal
        r = app.test_client().post("/scheduler/book", json={
            "type": "strict", "date": day.isoformat(), "time": "10:00", "first_name": "A", "last_name": "B", "phone": "18325550123",
            "email": "a@b.co", "birth_date": "1990-01-01", "gender": "Female", "existing": "no"})
        return r.status_code
    try:
        check("the form itself: 10:00 is taken, so it isn't shown; 11:00 is", offered() == (False, True))
        made = []
        scheduler._contact = lambda *x, **k: made.append(1) or "c"
        check("...and a page still open that tries it is refused (409), with nothing made in GHL",
              (booked(), made) == (409, []))
        config.ONLINE_FREE_OPS = None
        check("...switched off: 10:00 is shown again", offered() == (True, True))
    finally:
        for k, v in kept.items():
            setattr(scheduler, k, v)
    config.ONLINE_FREE_OPS = "not a list"
    check("an unreadable setting: as if not set", cal_of(op2_busy, s, e, "2", "strict") == "OP2")
    config.DOUBLE_BOOK_OPS = config.ONLINE_FREE_OPS = None
finally:
    config.CALENDAR_MAP, config.PMS, scheduler._cur_form = saved
    config.PREVENT_DOUBLE_BOOKING = saved_dbl
    config.DOUBLE_BOOK_OPS = config.ONLINE_FREE_OPS = None

print("--- the form editor's wording")
html = open(os.path.join(HERE, "dashboard", "templates", "booking_form.html"), encoding="utf-8").read()
check("(Dec 17: shorter) says each service books into its chair, and moves only with 'Only this chair' off",
      "tries its preferred" not in html and "Each service books into its {{ 'calendar' if oryx else 'chair' }}" in html
      and "off, it moves to another when that one is busy." in html)

print("--- Setup: the Save bar keeps a gap above the next box (Remove this clinic)")
body = open(os.path.join(HERE, "dashboard", "templates", "_booking_body.html"), encoding="utf-8").read()
import re  # noqa: E402
sb = re.search(r"\.savebar\{([^}]*)\}", body)
check("the Save bar has the same 18px below it as every card", sb is not None and "margin-bottom:18px" in sb.group(1))

print("\n" + ("all passed" if not fails else f"{len(fails)} FAILED"))
sys.exit(1 if fails else 0)

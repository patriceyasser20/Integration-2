"""Part 35 in the booking form (Dec 4):  python test_part35_sched.py
Every online booking leaves its note for the BCC copies (booking_bcc.queue): who, the service, when, the calendar.
One patient or several; never the phone, email or birth date; a note that can't be written never breaks a booking."""
import os

src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_scheduler.py"), encoding="utf-8").read()
exec(src.split('print("--- 1. config')[0])   # fake Open Dental / GHL, the scheduler app (c), book(), BODY, DAY
import booking_bcc  # noqa: E402
import scheduler  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


notes = []
booking_bcc.queue = lambda entry, folder=None: notes.append(dict(entry))
config.CALENDAR_MAP = [dict(x, name=f"Chair {x['op']}") for x in config.CALENDAR_MAP]
D2 = (d + timedelta(days=7)).isoformat()

scheduler._hits.clear()
r = book(time="09:00")
check("one patient: one note (who, the service, when, the calendar and its name)", r.status_code == 200
      and notes == [{"cal": ghl.created[-1][0], "cal_name": f"Chair {1 if ghl.created[-1][0] == 'CAL1' else 2}",
                     "name": "Zed Tester", "type": r.get_json()["type"], "when": r.get_json()["when"]}])
check("... never the phone, email or birth date", not any(
    v in str(notes) for v in ("416", "zed@test.com", "1990")))
notes.clear()
scheduler._hits.clear()
r = c.post("/scheduler/book_many", json={"appointments": [dict(BODY, date=D2, time="10:00", first_name="Mia"),
                                                          dict(BODY, date=D2, time="10:00", first_name="Leo")]})
check("several patients: one note each", r.status_code == 200 and [n["name"] for n in notes] == ["Mia Tester", "Leo Tester"])


def broken(entry, folder=None):
    raise OSError("disk full")


booking_bcc.queue = broken
scheduler._hits.clear()
r = book(time="11:00")
check("the note can't be written: still booked", r.status_code == 200)
scheduler._hits.clear()
r = c.post("/scheduler/book_many", json={"appointments": [dict(BODY, date=D2, time="11:00", first_name="Ava")]})
check("... several patients too", r.status_code == 200 and r.get_json()["appointments"][0]["ok"])

if failed:
    print(f"{failed} failed")
    raise SystemExit(1)
print("\nALL PART 35 (BOOKING FORM) TESTS PASSED")

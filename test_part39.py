"""The phone and email typed on the form, on the GHL appointment itself (Dec 4, part 39):  python test_part39.py
The team's booking email (GHL's own, its text set in GHL) shows them from the appointment's description, so they're
there even when the patient's contact couldn't get them (shared with a family member). One patient or several; a
GHL client that can't take a description still books."""
import os

src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_scheduler.py"), encoding="utf-8").read()
exec(src.split('print("--- 1. config')[0])
import ghl_client  # noqa: E402
import scheduler  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


made = []
old_create = ghl.create_calendar_appointment


def create(cal, contact, s, e, title, user_id=None, notify=True, description=None):
    made.append(description)
    return old_create(cal, contact, s, e, title, user_id=user_id, notify=notify)


ghl.create_calendar_appointment = create
D2 = (d + timedelta(days=7)).isoformat()
scheduler._hits.clear()
r = book(time="09:00")
check("one patient: the appointment's description has the phone and email typed", r.status_code == 200
      and made[-1] == "Phone: +14165550199<br>\nEmail: zed@test.com")
ghl.owners = {"zed@test.com": ("OLDA", "Allan", "Lewis")}
scheduler._hits.clear()
r = book(time="10:00", first_name="Janat")
check("... also when the contact couldn't get them (shared): still on the appointment",
      r.status_code == 200 and ghl.contacts[-1][3] == "" and "zed@test.com" in made[-1])
ghl.owners = {}
scheduler._hits.clear()
r = c.post("/scheduler/book_many", json={"appointments": [dict(BODY, date=D2, time="10:00", first_name="Mia"),
                                                          dict(BODY, date=D2, time="10:00", first_name="Leo")]})
check("several patients: each appointment has them (the second shares them: still there)", r.status_code == 200
      and made[-2:] == ["Phone: +14165550199<br>\nEmail: zed@test.com",   # (Dec 12) Leo's: whose they are
                        "Phone: +14165550199 (belongs to Mia Tester)<br>\nEmail: zed@test.com (belongs to Mia Tester)"])
ghl.create_calendar_appointment = old_create
scheduler._hits.clear()
check("a GHL client without 'description': still booked", book(time="11:00").status_code == 200)

print("--- GHL's create call")
import requests  # noqa: E402
sent = []


class R:
    status_code, content = 200, b"x"

    def json(self):
        return {"id": "EV1"}

    def raise_for_status(self):
        pass


real = requests.request
requests.request = lambda m, url, headers=None, timeout=None, **kw: sent.append(kw.get("json")) or R()
try:
    gc = ghl_client.GHLClient.__new__(ghl_client.GHLClient)
    gc.base_url, gc.headers = "https://ghl.test", {}
    gc.create_calendar_appointment("CAL", "C1", "s", "e", "T", description="Phone: 1\nEmail: a@b.c")
    check("sent as the appointment's description", sent[-1].get("description") == "Phone: 1\nEmail: a@b.c")
    gc.create_calendar_appointment("CAL", "C1", "s", "e", "T")
    check("none given: no description sent", "description" not in sent[-1])
finally:
    requests.request = real

if failed:
    print(f"{failed} failed")
    raise SystemExit(1)
print("\nALL PART 39 TESTS PASSED")

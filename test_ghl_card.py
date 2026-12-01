"""Booking-only clinics: a booking made straight in the GHL calendar (not on our form) also gets its card in the
pipeline. No network.

    python test_ghl_card.py

Plan: docs/superpowers/plans/2026-12-01-booking-only-clinics.md (Part 1, Task 4)
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import config  # noqa: E402
import booking_card  # noqa: E402
import pms  # noqa: E402
import webhook_server as ws  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


config.GHL_PIPELINE_ID, config.GHL_STAGE_ID_NEW_APPOINTMENT = "PIPE", "S_BOOKED"
booking_card.log = lambda m: None


class EventGHL:
    """GHL with calendar events and the pipeline's cards."""

    def __init__(self, events):
        self.events, self.opps, self.created = events, [], []

    def get_calendar_appointment(self, event_id):
        return dict(self.events[event_id])

    def get_contact(self, contact_id):
        return {"id": contact_id, "firstName": "Ann", "lastName": "Lee"}

    def search_opportunities_by_contact(self, contact_id, pipeline_id=None, status=None):
        return [o for o in self.opps if o["contactId"] == contact_id]

    def create_opportunity(self, contact_id, name, monetary_value=0, source=None, custom_fields=None, stage_id=None):
        o = {"id": f"OPP{len(self.opps) + 1}", "contactId": contact_id, "status": "open", "pipelineStageId": stage_id}
        self.opps.append(o)
        self.created.append((contact_id, name, stage_id))
        return o


g = EventGHL({
    "E1": {"id": "E1", "contactId": "C1", "appointmentStatus": "confirmed", "title": "Cleaning"},
    "E2": {"id": "E2", "contactId": "C2", "appointmentStatus": "cancelled"},
    "E3": {"id": "E3", "title": "Lunch"},   # a staff blocked slot: no contact
})
check("a confirmed booking in the GHL calendar -> one card in Appointment Booked, named after the contact",
      booking_card.card_for_event(g, "E1") == "OPP1" and g.created == [("C1", "Ann Lee", "S_BOOKED")])
check("the same booking again (GHL sends several events) -> still one card",
      booking_card.card_for_event(g, "E1") == "OPP1" and len(g.created) == 1)
check("a cancelled booking -> no card", booking_card.card_for_event(g, "E2") is None and len(g.created) == 1)
check("a blocked slot (no contact) -> no card", booking_card.card_for_event(g, "E3") is None and len(g.created) == 1)


class GoneGHL(EventGHL):
    def get_calendar_appointment(self, event_id):
        raise RuntimeError("404 not found")


check("an event GHL can't find (deleted) -> None, never an error", booking_card.card_for_event(GoneGHL({}), "E9") is None)


class LaggyGHL(EventGHL):
    """GHL's search doesn't list a card made a moment ago yet."""

    def search_opportunities_by_contact(self, contact_id, pipeline_id=None, status=None):
        return []


lg = LaggyGHL({"E7": {"id": "E7", "contactId": "C7", "appointmentStatus": "confirmed"}})
first = booking_card.ensure_card(lg, "C7", "Ann Lee")          # the form, at booking time
again = booking_card.card_for_event(lg, "E7")                  # GHL's webhook for the same booking, a second later
check("form booking + GHL's webhook for it, before GHL's search lists the new card -> still one card",
      first == again and len(lg.created) == 1)

# ── the /ghl route ──
queued = []
ws.enqueue = lambda kind, key, attempt=1: queued.append((kind, key))
ws.WEBHOOK_SECRET = "s3"
client = ws.app.test_client()


def post(body):
    queued.clear()
    return client.post("/ghl?secret=s3", json=body).status_code


real_pms, real_two_way = ws.PMS, ws.TWO_WAY
try:
    ws.PMS, ws.TWO_WAY = pms.capabilities("ghl_only"), False
    check("booking-only clinic: a calendar event queues its card", post({"appointment_id": "E1"}) == 200
          and queued == [("ghl_card", "E1")])
    check("booking-only clinic: a card / contact event changes nothing", post({"opportunity_id": "O1"}) == 200
          and queued == [])
    ws.PMS, ws.TWO_WAY = pms.capabilities("opendental"), True
    check("Open Dental clinic: unchanged (the booking goes to Open Dental)", post({"appointment_id": "E1"}) == 200
          and queued == [("ghl_appt", "E1")])
    ws.PMS, ws.TWO_WAY = pms.capabilities("oryx"), False
    check("Oryx clinic: unchanged (nothing queued)", post({"appointment_id": "E1"}) == 200 and queued == [])
finally:
    ws.PMS, ws.TWO_WAY = real_pms, real_two_way

src = open(os.path.join(HERE, "webhook_server.py"), encoding="utf-8").read()
check("the worker runs booking_card.card_for_event for \"ghl_card\"",
      'kind == "ghl_card"' in src and "booking_card.card_for_event(ghl, key)" in src)

# ── start-up and the practice-system addresses (Task 5) ──
import types  # noqa: E402
started = []


def fake_module(name):
    m = types.ModuleType(name)
    m.start = lambda *a, **k: started.append(name)
    sys.modules[name] = m


fake_module("win_dates_job")
fake_module("production_job")
waitress = types.ModuleType("waitress")
waitress.serve = lambda *a, **k: started.append("serve")
sys.modules["waitress"] = waitress


class NoThread:
    def __init__(self, *a, target=None, name=None, args=(), **k):
        self.what = name or getattr(target, "__name__", "?")

    def start(self):
        started.append("thread:" + self.what)


class NoTimer(NoThread):
    def __init__(self, delay, fn, args=()):
        self.what = "timer:" + fn.__name__

    def start(self):
        started.append(self.what)


saved = {k: getattr(ws, k) for k in ("watch_parent", "start_heartbeat", "start_keepalive")}
real_thread, real_timer = ws.threading.Thread, ws.threading.Timer
real_snap = (ws.snapshots.watch, ws.snapshots.start)
real_pms_start = ws.pms.start
try:
    ws.watch_parent = ws.start_heartbeat = ws.start_keepalive = lambda *a, **k: None
    ws.snapshots.watch = lambda *a: started.append("snapshots.watch")
    ws.snapshots.start = lambda *a: started.append("snapshots.start")
    ws.pms.start = lambda *a: started.append("pms.start")
    real_ghl_cls, ws.GHLClient = ws.GHLClient, object
    ws.threading.Thread, ws.threading.Timer = NoThread, NoTimer
    os.environ.pop("DATA_DIR", None)

    def start_with(value, two_way):
        started.clear()
        queued.clear()
        ws.PMS, ws.TWO_WAY = pms.capabilities(value), two_way
        ws.main()
        return list(started), list(queued)

    s, q = start_with("ghl_only", False)
    check("booking-only start-up: no catch-up, no 15-minute timer, no win dates, no production, no polling",
          q == [] and not any(x.startswith("timer:") for x in s)
          and not {"win_dates_job", "production_job", "pms.start"} & set(s))
    check("booking-only start-up: the pipeline count, the workers and the web server still start",
          {"snapshots.watch", "snapshots.start", "serve"} <= set(s) and s.count("thread:worker") == 2)
    s, q = start_with("opendental", True)
    check("Open Dental start-up unchanged: catch-up, timer, win dates, production",
          ("catchup", "startup") in q and "timer:payment_timer" in s
          and {"win_dates_job", "production_job"} <= set(s))
    s, q = start_with("oryx", False)
    check("Oryx start-up unchanged: win dates, production, polling",
          {"win_dates_job", "production_job", "pms.start"} <= set(s))

    ws.PMS, ws.TWO_WAY = pms.capabilities("ghl_only"), False
    check("booking-only: /opendental answers 404", client.post("/opendental?secret=s3", json={}).status_code == 404)
    check("booking-only: /pms answers 404", client.post("/pms?secret=s3", json={}).status_code == 404)
finally:
    for k, v in saved.items():
        setattr(ws, k, v)
    ws.threading.Thread, ws.threading.Timer = real_thread, real_timer
    ws.snapshots.watch, ws.snapshots.start = real_snap
    ws.pms.start = real_pms_start
    ws.GHLClient = real_ghl_cls
    ws.PMS, ws.TWO_WAY = real_pms, real_two_way

if failed:
    print(f"{failed} failed")
    sys.exit(1)
print("all passed")

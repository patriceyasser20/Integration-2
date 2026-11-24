"""Open Dental not answering (the office computer that runs the eConnector asleep or off): ONE log line per outage
instead of one error per lead, and a catch-up once it answers again (at the 15-minute check, or sooner when an Open
Dental change arrives).
    python test_od_outage.py"""
import os
import sys

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import handlers  # noqa: E402

lines = []
handlers.log = lines.append


class OD:
    def __init__(self):
        self.up, self.calls = True, 0

    def get_appointments(self, date_start=None, date_end=None, offset=0, **kw):
        self.calls += 1
        if not self.up:
            raise requests.HTTPError("400 Client Error: Bad Request for url: https://api.opendental.com/api/v1/appointments")
        return []


od = OD()
print("--- 1. Open Dental answers: nothing to say")
assert handlers.od_outage_check(od) == "up" and not lines, lines

print("--- 2. it stops answering: ONE line for the whole outage, one small read per check")
od.up = False
assert [handlers.od_outage_check(od) for _ in range(3)] == ["down", "down", "down"]
down = [l for l in lines if "isn't answering" in l]
assert len(down) == 1, lines
assert "eConnector" in down[0] and "asleep" in down[0] and "checks what it missed" in down[0], down[0]
assert od.calls == 4, od.calls

print("--- 3. it answers again: 'back' once (the caller runs the catch-up), then normal")
od.up = True
assert handlers.od_outage_check(od) == "back"
assert len([l for l in lines if "answers again" in l]) == 1, lines
assert handlers.od_outage_check(od) == "up"

print("--- 4. an Open Dental change arriving during an outage = back at once; the catch-up runs once, not twice")
assert handlers.od_event_received() is False                  # normal times: nothing
od.up = False
handlers.od_outage_check(od)
assert handlers.od_event_received() is True                   # the first change after the outage
assert handlers.od_event_received() is False                  # the next ones: nothing more
od.up = True
assert handlers.od_outage_check(od) == "up"                   # the webhook already started the catch-up
assert len([l for l in lines if "answers again" in l]) == 2, lines

print("\nALL OPEN DENTAL OUTAGE TESTS PASSED")

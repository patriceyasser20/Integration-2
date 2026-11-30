"""An Open Dental appointment without a real date (a patient note, date 0001-01-01) never gets a blocked slot and
never makes the calendar ask GHL anything.  Run: python test_calendar_undated.py

Found Nov 30 2026 (Aroma, appointment 40721, status PtNote): the calendar asked GHL for a booking and a slot in the
year 1, GHL answered 422 and the job failed ("FAILED od_apt 40721 ... block-slots").
"""
import json
import os
import tempfile

import config
import handlers
import calendar_sync as cs

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


tmp = tempfile.mkdtemp()
cs.BLOCKS_FILE = os.path.join(tmp, "block_map.json")
handlers.CONTACTS_FILE = os.path.join(tmp, "contacts.json")
handlers.MAP_FILE = os.path.join(tmp, "apt_map.json")
config.CALENDAR_MAP = [{"ghl_calendar_id": "CAL1", "op": 1, "prov": 1}]
config.GHL_TIMEZONE = ""
config.GHL_TIMEZONE_OFFSET = "-05:00"


class OD:
    def __init__(self, appt):
        self.appt = appt

    def get_appointment(self, n):
        return dict(self.appt)

    def get_patient(self, n):
        return {"FName": "Ann", "LName": "Note"}

    def get_procedures_for_appointment(self, n):
        return []


class GHL:
    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        def call(*a, **k):
            self.calls.append(name)
            raise AssertionError(f"GHL was asked: {name}")
        return call


for status, when in (("PtNote", "0001-01-01 00:00:00"), ("Scheduled", "0001-01-01 00:00:00"),
                     ("PtNoteCompleted", ""), ("Scheduled", None)):
    od, ghl = OD({"AptNum": 40721, "PatNum": 7, "AptStatus": status, "AptDateTime": when, "Op": 1, "Pattern": "XX"}), GHL()
    try:
        cs.od_block_event(40721, od, ghl)
        ok = True
    except Exception as e:
        ok = False
        print("   ", type(e).__name__, str(e)[:120])
    check(f"{status} dated {when!r}: no error", ok)
    check(f"{status} dated {when!r}: GHL never asked", ghl.calls == [])
    st = json.load(open(cs.BLOCKS_FILE)) if os.path.exists(cs.BLOCKS_FILE) else {"od": {}}
    check(f"{status} dated {when!r}: no blocked slot saved", "40721" not in st.get("od", {}))

if failed:
    print(f"{failed} failed")
    raise SystemExit(1)
print("all passed")

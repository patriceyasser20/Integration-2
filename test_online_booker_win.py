"""(Dec 28, Aroma) Somebody books online, the booking doesn't reach the practice system (cancelled, or it waits), and the
front desk adds them by hand: they came through us, a marketing win. Offline.   python test_online_booker_win.py
Before, the online booking's GHL contact had no card and no status, so they were taken for the clinic's own patient.
The rule (Patrice): in GHL before they were the clinic's patient = a win. The clinic's patient first = the clinic's own,
also when they book online later."""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.chdir(tempfile.mkdtemp())
import requests  # noqa: E402
import config  # noqa: E402
import config_defaults  # noqa: E402
for _k in dir(config_defaults):
    if _k.isupper():
        setattr(config, _k, getattr(config_defaults, _k))
config.GHL_PIPELINE_ID, config.GHL_STAGE_ID_NEW_APPOINTMENT = "P", "BOOKED"
config.GHL_STAGE_ID_TREATMENT_STARTED, config.GHL_STAGE_ID_EXISTING_PATIENT = "TREAT", "EXIST"
config.CARDS_FOR_EXISTING_PATIENTS, config.VALUE_MODE, config.GHL_TIMEZONE = False, "fees", "America/Chicago"
import handlers  # noqa: E402

handlers.log = lambda m: None
fails = []


def check(name, ok):
    print(("PASS " if ok else "FAIL ") + name)
    if not ok:
        fails.append(name)


class GHL:
    def __init__(self, made, tags=("online booking",)):
        self.made, self.tags, self.cards, self.down = made, list(tags), [], 0

    def get_contact(self, c):
        if self.down:
            raise requests.ConnectionError("GHL is down")
        return {"id": c, "firstName": "Ann", "lastName": "Test", "phone": "+18325550123", "email": "a@b.co",
                "tags": list(self.tags), "dateAdded": self.made}

    def add_contact_tags(self, c, t):
        self.tags += [x for x in t if x not in self.tags]

    def search_opportunities_by_contact(self, c, p=None, status=None):
        return list(self.cards)

    def get_opportunity(self, i):
        return next(c for c in self.cards if c["id"] == i)

    def create_opportunity(self, contact_id=None, name="", monetary_value=0, stage_id=None, **k):
        c = {"id": f"o{len(self.cards) + 1}", "name": name, "monetaryValue": monetary_value, "status": "open",
             "pipelineId": "P", "pipelineStageId": stage_id or "BOOKED"}
        self.cards.append(c)
        return {"opportunity": c}

    def update_opportunity(self, i, monetary_value=None, stage_id=None, **k):
        c = self.get_opportunity(i)
        if monetary_value is not None:
            c["monetaryValue"] = monetary_value
        if stage_id:
            c["pipelineStageId"] = stage_id
        return c

    def lead_holding(self, *a, **k):
        return {"id": "C", "firstName": "Ann", "lastName": "Test"}

    def is_dup_record(self, *a):
        return False

    def get_custom_field_ids(self, model=None):
        return {}

    def get_custom_field_defs(self, model="opportunity"):
        return []

    def __getattr__(self, n):
        if n.startswith("__"):
            raise AttributeError(n)
        return lambda *a, **k: {}


class OD:
    PATIENT_TAG = "Open Dental Patient"

    def __init__(self, entered):
        self.entered, self.status = entered, "Scheduled"

    def get_appointment(self, n):
        return {"AptNum": n, "PatNum": 5, "Op": 2, "AptStatus": self.status, "confirmed": "Unconfirmed",
                "AptDateTime": "2099-12-28 10:00:00", "Pattern": "X" * 12}

    def get_appointments(self, **k):
        return [self.get_appointment(1)]

    def get_patient(self, n):
        return {"PatNum": 5, "FName": "Ann", "LName": "Test", "WirelessPhone": "8325550123", "Email": "a@b.co"}

    def patient_created_at(self, n):
        return self.entered

    def find_patient_by_phone_or_email(self, **k):
        return self.get_patient(5)

    def get_procedures_for_appointment(self, n):
        return [{"ProcCode": "D0140", "descript": "Exam", "ProcFee": "95.00", "ProcStatus": "C", "ProcNum": 1}]

    def get_patient_procedures(self, n):
        return []

    def get_payments(self, n):
        return []

    def patient_source_of(self, n):
        return ""


def fresh(**contact):
    for f in os.listdir("."):
        os.remove(f)
    if contact:
        handlers.save_contacts({"C": contact})


def by_hand(made, entered, tags=("online booking",), **contact):
    """The front desk adds them and their appointment by hand -> (status, columns of their cards)."""
    fresh(**contact)
    g, od = GHL(made, tags), OD(entered)
    handlers.od_appointment_event(41303, od, g)
    return handlers.load_contacts()["C"].get("status"), [c["pipelineStageId"] for c in g.cards]


WIN, OWN = ("new", ["BOOKED"]), ("existing", [])
print("--- added by hand after booking online")
check("booked online Dec 26, added Dec 28: a marketing win, with a card in Appointment Booked",
      by_hand("2026-12-26T12:22:28.760Z", "2026-12-28") == WIN)
check("...since the day they booked online", handlers.load_contacts()["C"].get("since") == "2026-12-26")
check("...the form's own notes about them (gender, phone) don't get in the way",
      by_hand("2026-12-26T12:22:28.760Z", "2026-12-28", gender="Female", typed={}) == WIN)
check("the tag as the form writes it (capitals)", by_hand("2026-12-26T12:22:28Z", "2026-12-28", ("Online Booking",)) == WIN)
check("the same day (Open Dental only says the day): a win", by_hand("2026-12-28T20:00:00Z", "2026-12-28") == WIN)
check("the clinic's day, not UTC's: 9 PM on the 26th in Texas is the 27th in UTC; added on the 26th: a win",
      by_hand("2026-12-27T03:00:00Z", "2026-12-26") == WIN)
fresh()
g, od = GHL("2026-12-26T12:22:28Z"), OD("2026-12-28")
handlers.od_appointment_event(41303, od, g)
od.status = "Complete"
handlers.od_appointment_event(41303, od, g)
check("the visit is complete: Treatment Started, with its value",
      [(c["pipelineStageId"], c["monetaryValue"]) for c in g.cards] == [("TREAT", 95.0)])

print("--- still the clinic's own patient")
check("the clinic's patient since 2024, books online now", by_hand("2026-12-26T12:22:28Z", "2024-03-01") == OWN)
check("...the day before counts too", by_hand("2026-12-26T18:00:00Z", "2026-12-25") == OWN)
check("a contact that never booked online", by_hand("2026-12-26T12:22:28Z", "2026-12-28", ("open dental patient",)) == OWN)
check("the practice system doesn't say when they were added: as before", by_hand("2026-12-26T12:22:28Z", "") == OWN)
check("GHL doesn't say when the contact was made: as before", by_hand("", "2026-12-28") == OWN)
check("already known as the clinic's own: never changed by this",
      by_hand("2026-12-26T12:22:28Z", "2026-12-28", status="existing", pat_num=5) == OWN)

print("--- a practice system that gives the time too (Oryx)")
check("added an hour after booking online: a win", by_hand("2026-12-28T14:00:00Z", "2026-12-28T15:00:00Z") == WIN)
check("added an hour before: the clinic's own", by_hand("2026-12-28T16:00:00Z", "2026-12-28T15:00:00Z") == OWN)
check("a time without a zone is the clinic's: 9:29 AM in Texas is after 14:00 UTC, before 16:00 UTC",
      by_hand("2026-12-28T14:00:00Z", "2026-12-28 09:29:33") == WIN
      and by_hand("2026-12-28T16:00:00Z", "2026-12-28 09:29:33") == OWN)

print("--- the online booking waited (Open Dental off), and they were added by hand meanwhile")


def waited(made, entered):
    fresh()
    g = GHL(made)
    return handlers._resolve_patient(OD(entered), "C", "Ann", "Test", "+18325550123", "a@b.co", ghl=g, tags=g.tags)[1]


check("found there when it's written: a win", waited("2026-12-26T12:22:28Z", "2026-12-28") == "new")
check("...since the day they booked online", handlers.load_contacts()["C"].get("since") == "2026-12-26")
check("the clinic's patient since 2024 books online: the clinic's own", waited("2026-12-26T12:22:28Z", "2024-03-01") == "existing")

print("--- GHL doesn't answer at that moment")
fresh()
g = GHL("2026-12-26T12:22:28Z")
g.down = 1
try:
    handlers._od_contact_status("C", 5, {}, ghl=g, od=OD("2026-12-28"))
    said = "decided"
except requests.ConnectionError:
    said = "tried again"
check("nothing is decided for good: the change is tried again", said == "tried again"
      and not (handlers.load_contacts().get("C") or {}).get("status"))



def gone(c):
    r = requests.Response()
    r.status_code = 404
    raise requests.HTTPError("404", response=r)




def busy(c):
    r = requests.Response()
    r.status_code = 500
    raise requests.HTTPError("500", response=r)


g.down, g.get_contact = 0, busy
try:
    handlers._od_contact_status("C", 5, {}, ghl=g, od=OD("2026-12-28"))
    said = "decided"
except requests.HTTPError:
    said = "tried again"
check("...the same when GHL answers with an error", said == "tried again")
g.get_contact = gone
check("the contact was deleted in GHL: decided as before, not tried for ever",
      handlers._od_contact_status("C", 5, {}, ghl=g, od=OD("2026-12-28")) == "existing")
check("a date from GHL without a zone is read as UTC", by_hand("2026-12-26T12:22:28", "2026-12-28") == WIN)

print("\n" + ("all passed" if not fails else f"{len(fails)} FAILED"))
sys.exit(1 if fails else 0)

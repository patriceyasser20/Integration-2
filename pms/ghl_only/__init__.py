"""No practice system ("booking form only"): for a clinic that doesn't want its practice system connected. Patients book
on the online form or in the GHL calendar within the hours set for the clinic; each booking gets its GHL contact,
appointment and card (booking_card.py); GHL's own calendar notification tells the clinic, which enters it in its own
system. Nothing is read from or written to any practice system. See
docs/superpowers/specs/2026-12-01-booking-only-clinics-design.md."""

import requests

from pms.base import Capabilities

CAPABILITIES = Capabilities(label="No practice system", writes_appointments=False, pushes_events=True, has_pms=False)


class Client:
    """Answers like a practice system that has nothing in it."""

    def get_appointments(self, date_start=None, date_end=None, offset=0, **kw):
        return []

    def get_appointment(self, apt_num):
        r = requests.Response()
        r.status_code = 404
        raise requests.HTTPError(f"404: no practice system (appointment {apt_num})", response=r)

    def get_patient(self, pat_num):
        return {}

    def get_procedures_for_appointment(self, apt_num):
        return []


def make_client():
    return Client()

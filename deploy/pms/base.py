"""
What every practice management system (PMS) adapter provides. The shared code (the GHL side: busy blocks, booking
form, pipeline, contacts, multi-clinic server) only ever talks to a PMS through this.

AN ADAPTER is a folder pms/<name>/ whose __init__.py defines:

    CAPABILITIES       a Capabilities(...) saying what this PMS can do (below)
    make_client()      the client object (one per server process is fine)
    start(ghl)         optional: background work for a PMS that is READ by polling (e.g. Oryx); returns the client
    nudge()            optional: "look now" (an event or the booking form asked); harmless when not polling

THE CLIENT answers in the shapes the shared code uses (they come from Open Dental, the first PMS):

  always (reading)
    get_appointments(date_start, date_end, offset=0) -> [{"AptNum", "AptDateTime" "YYYY-MM-DD HH:MM:SS",
                                                          "Pattern" ("X" per 5 minutes), "Op", "AptStatus", "PatNum"}]
    get_appointment(apt_num)                          -> one of those; raises requests.HTTPError (404) when gone
    get_patient(pat_num)                              -> {"FName", "LName", ...}
    get_procedures_for_appointment(apt_num)           -> [{"ProcCode", "descript", "ProcFee"}]  ([] if unknown)
    get_operatories()                                 optional: [{"OperatoryNum", "OpName"}] for chair names
    patient_source_of(pat_num)                        optional: the PATIENT SOURCE, where the patient heard about
                                                      the clinic ("Google search", "Instagram"), "" if not recorded.
                                                      Goes to the GHL card's and contact's Source. Never a dentist's
                                                      referral, and never called "referral" here: a referral is a
                                                      dentist sending a patient to another dentist.
    patient_created_at(pat_num)                       optional: when the patient was created in the PMS (ISO text),
                                                      "" if unknown. Goes to the "Patient Created ..." contact fields.

  only when CAPABILITIES.writes_appointments (Open Dental: see pms/opendental/client.py for the full list)
    find_patient_by_phone_or_email, create_patient, create_appointment, update_appointment, attach_procedure,
    break_appointment, set_confirmed, get_patient_procedures, get_payments, ...

ADDING A PMS: copy pms/oryx (read-only) or pms/opendental (two-way) as a starting point, give it a name in
pms/__init__.py (ADAPTERS and REQUIRED_SETTINGS), and set CFG_PMS=<name> for the clinic. Nothing else changes.
"""

from contextlib import nullcontext
from dataclasses import dataclass


# A PMS that takes only some bookings (Oryx, Dec 31): its __init__.py has writing(), see pms/__init__.py and pms/oryx/bookings.py.

def booking(od, apt_datetime, **what):
    """with booking(od, when, prov_num=, op=, pattern=, codes=): around creating a patient, their appointment and its
    procedures. A client that writes whole bookings (Open Dental on the clinic's computer) needs it all first; for any
    other client this does nothing. codes: with the default one when none was picked (Open Dental needs one); picked=: only
    what was picked, and note=: a line for the front desk (Oryx uses these two)."""
    make = getattr(od, "booking", None)
    return make(apt_datetime, **what) if make else nullcontext()


def whole_jobs(od):
    """This client writes whole jobs (see pms/opendental/client.py), not single changes."""
    ask = getattr(od, "whole_jobs", None)
    return bool(ask and ask())


@dataclass(frozen=True)
class Capabilities:
    label: str                   # shown to people: "Open Dental", "Oryx"
    writes_appointments: bool    # GHL / website bookings are created, moved and cancelled in the PMS
    pushes_events: bool          # the PMS tells us about changes itself (webhooks); otherwise we poll it
    has_pms: bool = True         # False: no practice system at all (pms/ghl_only: booking form + GHL only)

"""Open Dental: two-way. Open Dental sends API events to /opendental; bookings and changes are written into it.
The event handling and pipeline rules live in the shared code (webhook_server.py, handlers.py, calendar_sync.py)."""

from pms.base import Capabilities

CAPABILITIES = Capabilities(label="Open Dental", writes_appointments=True, pushes_events=True)


def make_client():
    from pms.opendental.client import OpenDentalClient
    return OpenDentalClient()

"""Oryx: read-only (Oryx API v1.3 is a reporting API). Oryx is read every few seconds and its appointments become busy
blocks in GHL; online / GHL bookings stay in GHL and the front desk is alerted to enter them in Oryx."""

from pms.base import Capabilities

CAPABILITIES = Capabilities(label="Oryx", writes_appointments=False, pushes_events=False)


def make_client():
    from pms.oryx.client import get_client
    return get_client()


def start(ghl):
    from pms.oryx import sync
    return sync.start(ghl)


def nudge():
    from pms.oryx import sync
    sync.nudge()

"""Oryx: read every few seconds through the clinic's computer; its appointments become busy blocks in GHL. Online / GHL bookings
stay in GHL and the front desk is alerted to enter them in Oryx, except those that bookings.py lets in (ORYX_WRITES, Dec 31: for
now only the test patients'). So writes_appointments stays False: it says how the clinic works for everybody else."""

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


def writing():
    """The bookings that may go into Oryx (see bookings.py), or None: none."""
    from pms.oryx import bookings as w
    return w if w.on() else None

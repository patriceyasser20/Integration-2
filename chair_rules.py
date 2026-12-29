"""Double booking, per chair (Dec 17, Patrice: "maybe clinics want only one chair to be double-booked").

DOUBLE_BOOK_OPS: the chairs (Open Dental operatory numbers / Oryx calendar ids) where two appointments may share a time.
On those chairs the booking form still offers a taken time, and a double booking made in Open Dental is left as it is.
Dec 27: an online booking (or a move in GHL) onto a taken time is written there too; before, the sync cancelled it again.
Only another appointment of the same patient at that time still stops it.
Every other chair of the form page: a taken time isn't offered, and an online booking onto one is cancelled. The clinic's own
appointments are never moved in any chair (Dec 28; before, a double booking made in Open Dental went to the Unscheduled List):
where an online booking and another appointment share a time there, the Problems page says so (calendar_sync._tell_shared).
A chair that was never on the form page (DOUBLE_BOOK_CHAIRS says which were; a list saved before Dec 28 has none: the
chairs patients book online) keeps the clinic's one switch, PREVENT_DOUBLE_BOOKING. Dec 28, Aroma: saving the form listed
its two online chairs, every other chair of the clinic silently stopped allowing it, and the front desk's own appointments
there went to the Unscheduled List.
ONLINE_FREE_OPS (Dec 28, Aroma): of those chairs, the ones where the front desk may double book in Open Dental but the
online form only offers free times. Only the form asks: a booking that got through is never cancelled because of it.
Not set at all (a clinic not saved since): the clinic's old one switch, PREVENT_DOUBLE_BOOKING (False = every chair).
"""
import json

import config


def _ops(name):
    """A saved list of chairs as {op as text}, or None when it isn't set (or can't be read)."""
    raw = getattr(config, name, None)
    if raw is None or raw == "":
        return None
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return None
    return {str(x) for x in raw} if isinstance(raw, (list, tuple, set)) else None


def allowed_ops():
    """The chairs that allow double booking ({op as text}), or None when the clinic still uses its one switch."""
    return _ops("DOUBLE_BOOK_OPS")


def _one_switch():
    """The clinic's one switch: True = double booking is allowed (PREVENT_DOUBLE_BOOKING is off)."""
    return getattr(config, "PREVENT_DOUBLE_BOOKING", True) is False


def _decided():
    """The chairs somebody could switch on the form page ({op as text}): only for these does a missing name mean "no"."""
    seen = _ops("DOUBLE_BOOK_CHAIRS")
    if seen is not None:
        return seen
    return {str(c.get("op")) for c in getattr(config, "CALENDAR_MAP", None) or []
            if isinstance(c, dict) and "op" in c and str(c.get("op")) != "*" and c.get("online") is not False}


def online_double_ok(op):
    """True when the online form may offer a time that's already taken in this chair."""
    return double_ok(op) and str(op) not in (_ops("ONLINE_FREE_OPS") or ())


def double_ok(op):
    """True when this chair may hold two appointments at once."""
    ops = allowed_ops()
    if ops is not None and (str(op) in ops or str(op) in _decided()):
        return str(op) in ops
    return _one_switch()


def any_double():
    """True when at least one chair may hold two appointments at once."""
    ops = allowed_ops()
    return _one_switch() or bool(ops)


def any_guarded():
    """True when at least one chair keeps double bookings out (calendar_sync.overlap_sweep has something to look at)."""
    ops = allowed_ops()
    if not _one_switch():
        return True   # (a list naming every chair still costs only a quick look)
    return ops is not None and bool(_decided() - ops)

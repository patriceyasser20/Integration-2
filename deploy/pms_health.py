"""Is this clinic's practice system (Open Dental / Oryx) answering? Kept in memory by the clinic process and written
into heartbeat.json ("pms_down_since"), so the front door's watchdog (server_alerts.py) can email when it has been
down a while (Dec 4). failed() at each failed look, ok() when it answers again."""
import time

_down = {"since": None}


def failed(now=None):
    if _down["since"] is None:
        _down["since"] = time.time() if now is None else now


def ok():
    _down["since"] = None


def down_since():
    return _down["since"]

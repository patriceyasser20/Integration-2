"""The clinic's own clock. Every "is it over?", "from today on" and "today's date" about a clinic asks here.

The practice system keeps its times as plain clinic-local times ("2026-12-23 15:30:00"), but the program runs elsewhere: the
server is on UTC (4 or 5 hours ahead of Toronto), a test computer can be anywhere. Comparing a clinic's time with
datetime.now() is therefore wrong by hours, and after 7 or 8 PM in Toronto "today" is already tomorrow (Dec 23: found when
a 3:30 PM booking was refused as "in the past"). test_clinic_clock.py keeps datetime.now() out of the sync's files.

The zone is the clinic's GHL_TIMEZONE ("America/Toronto": follows summer time by itself), or GHL_TIMEZONE_OFFSET when no name
is set. The dashboard, which looks at many clinics, passes the name of the one it shows.
"""
import os
from datetime import datetime, timedelta, timezone

DEFAULT = "America/Toronto"


def zone(name=None):
    """The clinic's time zone: the one named, else this process's clinic (its settings)."""
    from zoneinfo import ZoneInfo
    if not name:
        import config
        name = getattr(config, "GHL_TIMEZONE", "")
    if name:
        return ZoneInfo(name)
    off = getattr(config, "GHL_TIMEZONE_OFFSET", "+00:00")
    sign = -1 if off.startswith("-") else 1
    h, _, m = off.lstrip("+-").partition(":")
    return timezone(sign * timedelta(hours=int(h), minutes=int(m or 0)))


def now(name=None):
    """The clinic's time now, as the practice system writes it (no zone attached)."""
    return datetime.now(zone(name)).replace(tzinfo=None)


def today(name=None):
    return now(name).date()


def day(name=None):
    """The clinic's today, "2026-12-23"."""
    return today(name).isoformat()


def shared():
    """The name of the zone the clinics share: for a page or a step that isn't about one clinic yet."""
    return os.environ.get("DASHBOARD_TIMEZONE") or os.environ.get("GHL_TIMEZONE") or DEFAULT

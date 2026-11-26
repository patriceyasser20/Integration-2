"""
One-off clean-up of the "Busy (Open Dental)" blocked slots in the GHL calendars. It finds two kinds of extras:

  1. DUPLICATES: same calendar entry, same start, same end, same title. One of each group is kept.
  2. SHADOWS: a grey slot sitting exactly on top of a real GHL booking of the same patient (the booking already
     holds the time, so the grey slot is a second copy of the same appointment).

Run it on your computer (it talks straight to GHL, the server doesn't have to be stopped):

    python tools/dedupe_blocks.py            # only LISTS what it would delete
    python tools/dedupe_blocks.py --delete   # really deletes them

Real bookings are never deleted. Slots whose title has no patient name (BLOCK_DETAIL = "minimal") are only checked
for duplicates, never for shadows.
"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))   # the program's files: one folder up from tools/

import sys
from datetime import datetime, timedelta

import calendar_sync as cs
import config
import pms
from ghl_client import GHLClient

cs.BLOCK_TITLE = f"Busy ({pms.capabilities().label})"   # the same title the server uses for this clinic

DAYS_BACK = 1
DAYS_AHEAD = 90
CHUNK_DAYS = 31


def _events(ghl, days_back, days_ahead):
    """{calendar_id: [event, ...]} for every calendar entry (bookings and blocked slots), the next days_ahead days."""
    today = datetime.now(cs._tz()).replace(hour=0, minute=0, second=0, microsecond=0)
    out = {}
    for cal in config.CALENDAR_MAP:
        cur, end = today - timedelta(days=days_back), today + timedelta(days=days_ahead)
        seen = {}
        while cur < end:
            nxt = min(cur + timedelta(days=CHUNK_DAYS), end)
            for ev in cs._events_for(ghl, cal, cur.timestamp() * 1000, nxt.timestamp() * 1000):
                seen[ev["id"]] = ev
            cur = nxt
        out[cal["ghl_calendar_id"]] = list(seen.values())
    return out


def _span(ev):
    try:
        return cs._local(ev["startTime"]), cs._local(ev["endTime"])
    except (KeyError, ValueError):
        return None


def find_extras(ghl, days_back=DAYS_BACK, days_ahead=DAYS_AHEAD):
    """[(id, start, end, title, why)] of the blocked slots that are safe to delete."""
    names = {}
    extras = {}
    for cal_id, evs in _events(ghl, days_back, days_ahead).items():
        blocks, bookings = [], {}
        for ev in evs:
            span = _span(ev)
            if not span:
                continue
            title = str(ev.get("title", ""))
            if title.startswith(cs.BLOCK_TITLE) and not ev.get("contactId"):
                blocks.append((ev, span, title))
            elif ev.get("contactId") and cs._event_status(ev) not in ("cancelled", "canceled", "invalid", "noshow", "no_show"):
                bookings.setdefault(span, []).append(ev)
        groups = {}
        for ev, span, title in blocks:
            groups.setdefault((span, title), []).append(ev["id"])
        for (span, title), ids in groups.items():
            for eid in sorted(ids)[1:]:
                extras[eid] = (span[0], span[1], title, "duplicate")
        for ev, span, title in blocks:
            parts = [p.strip().lower() for p in title.split("|")]
            if len(parts) < 2 or not parts[1] or ev["id"] in extras:
                continue
            for b in bookings.get(span, []):
                if cs._contact_name(ghl, b["contactId"], names) == parts[1]:
                    extras[ev["id"]] = (span[0], span[1], title, "same time as the booking of the same patient")
                    break
    return [(eid, *v) for eid, v in sorted(extras.items(), key=lambda kv: kv[1][0])]


def main(argv):
    really = "--delete" in argv
    ghl = GHLClient()
    extras = find_extras(ghl)
    if not extras:
        print("No extra blocked slots found.")
        return 0
    for eid, s, e, title, why in extras:
        print(f"{s:%Y-%m-%d %H:%M} - {e:%H:%M}  {title}   [{why}]")
    if not really:
        print(f"\n{len(extras)} extra slot(s) found. Nothing deleted. Run again with --delete to remove them.")
        return 0
    done = 0
    for eid, *_ in extras:
        try:
            ghl.delete_calendar_event(eid)
            done += 1
        except Exception as ex:
            print(f"  couldn't delete {eid}: {ex}")
    print(f"\nDeleted {done} of {len(extras)} extra slot(s).")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

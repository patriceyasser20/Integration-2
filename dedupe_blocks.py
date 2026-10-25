"""
One-off clean-up: remove DUPLICATE "Busy (Open Dental)" blocked slots from the GHL calendars.

A duplicate = same calendar entry, same start, same end, same title. One of each group is kept, the others deleted.
Run it on your computer (it talks straight to GHL, so the server doesn't have to be stopped):

    python dedupe_blocks.py            # only LISTS what it would delete
    python dedupe_blocks.py --delete   # really deletes them

Run it while the Render server is not busy (no one booking / no Open Dental changes for a minute).
"""

import sys
from datetime import datetime, timedelta

import calendar_sync as cs
import config
from ghl_client import GHLClient

DAYS_BACK = 1
DAYS_AHEAD = 90
CHUNK_DAYS = 31


def find_duplicates(ghl, days_back=DAYS_BACK, days_ahead=DAYS_AHEAD):
    """[(keep_id, [delete_ids], start, end, title)] for every group of identical blocked slots."""
    today = datetime.now(cs._tz()).replace(hour=0, minute=0, second=0, microsecond=0)
    groups = {}
    for cal in config.CALENDAR_MAP:
        cur = today - timedelta(days=days_back)
        end = today + timedelta(days=days_ahead)
        while cur < end:
            nxt = min(cur + timedelta(days=CHUNK_DAYS), end)
            for ev in cs._events_for(ghl, cal, cur.timestamp() * 1000, nxt.timestamp() * 1000):
                title = str(ev.get("title", ""))
                if not title.startswith(cs.BLOCK_TITLE) or ev.get("contactId"):
                    continue          # a real booking, or not ours: never touched
                try:
                    s, e = cs._local(ev["startTime"]), cs._local(ev["endTime"])
                except (KeyError, ValueError):
                    continue
                groups.setdefault((cal["ghl_calendar_id"], s, e, title), {})[ev["id"]] = ev
            cur = nxt
    out = []
    for (cal_id, s, e, title), evs in sorted(groups.items(), key=lambda kv: kv[0][1]):
        ids = sorted(evs)
        if len(ids) > 1:
            out.append((ids[0], ids[1:], s, e, title))
    return out


def main(argv):
    really = "--delete" in argv
    ghl = GHLClient()
    dups = find_duplicates(ghl)
    if not dups:
        print("No duplicate blocked slots found.")
        return 0
    total = sum(len(d[1]) for d in dups)
    for keep, extra, s, e, title in dups:
        print(f"{s:%Y-%m-%d %H:%M} - {e:%H:%M}  {title}: {len(extra)} extra cop{'y' if len(extra) == 1 else 'ies'}")
    if not really:
        print(f"\n{total} duplicate slot(s) found. Nothing deleted. Run again with --delete to remove them.")
        return 0
    done = 0
    for keep, extra, s, e, title in dups:
        for eid in extra:
            try:
                ghl.delete_calendar_event(eid)
                done += 1
            except Exception as ex:
                print(f"  couldn't delete {eid}: {ex}")
    print(f"\nDeleted {done} of {total} duplicate slot(s).")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

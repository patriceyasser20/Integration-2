"""Put the appointment's day into "Opportunity Creation Date (Custom)" on every card that has it empty.
Run on the Render Shell.

    python fill_creation_date.py welland                         DRY RUN, nothing is changed
    python fill_creation_date.py welland --apply --limit 1       writes ONE card, to check GHL accepts it
    python fill_creation_date.py welland --apply                 fills every empty one
    python fill_creation_date.py welland --apply --overwrite-wrong   also corrects dates that differ (see below)

Despite its name, that field holds the day of the patient's appointment. For each card the day is taken from,
in this order:
  1. the card's own "Appointment Date Time" field (what the sync keeps up to date),
  2. the appointments the sync linked to the card (apt_map.json), the latest one,
  3. the card's name, "Appointment - First Last - 2026-11-24 17:30:00".
A card with none of these (a lead that never booked) is left empty.

A card that already has the right day is left alone. Cards whose day differs from the appointment are only
LISTED (by card id, no patient names) unless --overwrite-wrong is given.

From the new handlers.py on, the sync fills the field by itself on every card it makes or updates.
"""
import json
import os
import re
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime, timezone

CID = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else ""
APPLY = "--apply" in sys.argv
OVERWRITE = "--overwrite-wrong" in sys.argv
LIMIT = int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else 0

if os.environ.get("CDATE_CHILD") != "1":
    if not CID:
        print(__doc__); sys.exit(1)
    sys.path.insert(0, os.getcwd())
    import launcher
    ids = list(dict.fromkeys(launcher.clinic_ids(os.environ) + [CID]))
    env = launcher.child_environment(CID, ids, os.environ, 0, "/tmp/cdate_data")
    env["CDATE_CHILD"] = "1"
    env["PYTHONPATH"] = os.getcwd()
    sys.exit(subprocess.run([sys.executable, __file__] + sys.argv[1:], env=env).returncode)

import requests

import config
import envconfig
envconfig.apply()
from ghl_client import GHLClient

g = GHLClient()


def tz():
    name = getattr(config, "GHL_TIMEZONE", "") or os.environ.get("GHL_TIMEZONE", "")
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception:
        return timezone.utc


TZ = tz()


def call(method, url, **kw):
    r = None
    for attempt in range(6):
        r = requests.request(method, url, headers=g.headers, timeout=45, **kw)
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(8 * (attempt + 1)); continue
        time.sleep(0.12)
        return r
    return r


def all_cards():
    """Every opportunity in the clinic's pipeline (any status), page by page."""
    out, seen, page = [], set(), 1
    after, after_id = None, None
    while True:
        params = {"location_id": config.GHL_LOCATION_ID, "pipeline_id": config.GHL_PIPELINE_ID, "limit": 100}
        if after_id:
            params.update(startAfter=after, startAfterId=after_id)
        else:
            params["page"] = page
        r = call("GET", f"{g.base_url}/opportunities/search", params=params)
        if r.status_code >= 400:
            print(f"  couldn't list cards: HTTP {r.status_code} {r.text[:200]}"); break
        data = r.json()
        rows = data.get("opportunities") or []
        new = [o for o in rows if o.get("id") not in seen]
        for o in new:
            seen.add(o["id"])
        out += new
        if len(rows) < 100 or not new:
            break
        meta = data.get("meta") or {}
        if meta.get("startAfterId"):
            after, after_id = meta.get("startAfter"), meta.get("startAfterId")
        else:
            page += 1
    return out


NAME_DT = re.compile(r"(\d{4}-\d{2}-\d{2})[ T]\d{2}:\d{2}")


def field_value(card, fid):
    for f in card.get("customFields") or []:
        if f.get("id") != fid:
            continue
        for k in ("fieldValueDate", "fieldValue", "value", "fieldValueString"):
            v = f.get(k)
            if v not in (None, "", []):
                return v
    return None


def day_of(v):
    """Any date GHL gives back (epoch ms, ISO text, "2026-11-24 17:30") -> "2026-11-24" at the clinic, or None."""
    if v in (None, "", []):
        return None
    if isinstance(v, (int, float)) or str(v).isdigit():
        return datetime.fromtimestamp(int(v) / 1000, tz=timezone.utc).astimezone(TZ).strftime("%Y-%m-%d")
    t = str(v).strip()
    if "T" in t and (t.endswith("Z") or "+" in t[10:]):
        try:
            return datetime.fromisoformat(t.replace("Z", "+00:00")).astimezone(TZ).strftime("%Y-%m-%d")
        except ValueError:
            pass
    m = re.match(r"\d{4}-\d{2}-\d{2}", t)
    return m.group(0) if m else None


def linked_days():
    """opp_id -> day of the latest appointment the sync linked to it."""
    path = f"/var/data/{CID}/apt_map.json"
    out = {}
    try:
        for e in json.load(open(path)).values():
            oid, dt = e.get("opp_id"), str(e.get("datetime") or "")
            if oid and re.match(r"\d{4}-\d{2}-\d{2}", dt) and dt[:10] > out.get(oid, ""):
                out[oid] = dt[:10]
    except (OSError, ValueError):
        pass
    return out


def appointment_day(card, adt_id, linked):
    """(day, where it came from) or (None, None)."""
    d = day_of(field_value(card, adt_id)) if adt_id else None
    if d:
        return d, "Appointment Date Time"
    if card.get("id") in linked:
        return linked[card["id"]], "linked appointment"
    m = NAME_DT.search(str(card.get("name") or ""))
    if m:
        return m.group(1), "card name"
    return None, None


def main():
    print(f'Clinic "{CID}"   GHL location {config.GHL_LOCATION_ID}   time zone {TZ}   '
          + ("WRITING" if APPLY else "DRY RUN"))
    import handlers
    fid = handlers.appt_day_field_id(g)
    if not fid:
        print('This clinic has no opportunity field named "Opportunity Creation Date" (or GHL_CUSTOM_FIELD_APPT_DAY '
              "points nowhere). Nothing to do.")
        return 1
    adt_id = g.get_custom_field_ids("opportunity").get(
        handlers._field_key("GHL_CUSTOM_FIELD_APPT_DATETIME", "appointment_date_time"))
    print(f"Field id {fid}   (Appointment Date Time field: {adt_id or 'none'})")
    linked = linked_days()
    cards = all_cards()
    print(f"{len(cards)} card(s) in the pipeline.\n")

    todo, wrong, tally, where = [], [], Counter(), Counter()
    for c in cards:
        want, src = appointment_day(c, adt_id, linked)
        have = day_of(field_value(c, fid))
        if not want:
            tally["no appointment on the card (left empty)" if not have else "no appointment found, has a day (left)"] += 1
        elif not have:
            tally["empty -> will be filled"] += 1
            where[src] += 1
            todo.append((c["id"], want))
        elif have == want:
            tally["already right"] += 1
        else:
            tally["has a DIFFERENT day than the appointment"] += 1
            wrong.append((c["id"], have, want))
    for k, v in tally.most_common():
        print(f"  {v:5}  {k}")
    if where:
        print("  day taken from: " + ", ".join(f"{k} {v}" for k, v in where.most_common()))

    if wrong:
        print(f"\nCards whose day isn't their appointment's (first 15; open a few in GHL):")
        for oid, have, want in wrong[:15]:
            print(f"    {oid}   has {have}   appointment {want}")
        if OVERWRITE:
            todo += [(oid, want) for oid, have, want in wrong]
        else:
            print("  Left alone. Add --overwrite-wrong to set them to the appointment day.")

    if LIMIT:
        todo = todo[:LIMIT]
    if not APPLY:
        print(f"\nWould write {len(todo)} card(s). Nothing was changed. Add --apply to write.")
        return 0

    ok = failed = 0
    for i, (oid, day) in enumerate(todo, 1):
        r = call("PUT", f"{g.base_url}/opportunities/{oid}", json={"customFields": [{"id": fid, "field_value": day}]})
        if r is not None and r.status_code < 400:
            ok += 1
        else:
            failed += 1
            print(f"  FAILED {oid}: {getattr(r, 'status_code', '?')} {(getattr(r, 'text', '') or '')[:200]}")
        if i % 100 == 0:
            print(f"  ... {i}/{len(todo)}")
    print(f"\nWrote {ok} card(s), {failed} failed.")
    if LIMIT and ok:
        print("Open that card in GHL and check the date shows right, then run again without --limit.")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())

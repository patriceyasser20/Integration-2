"""Find the real lead date of marketing wins that have no date in the sync's list, from GHL.
Run on the Render Shell. It NEVER changes GHL, Oryx / Open Dental or the sync's own files.

    python win_dates.py mississauga                 DRY RUN: reads GHL, prints what it found, writes nothing
    python win_dates.py mississauga --save          also saves the dates to /var/data/<clinic>/win_dates.json
    options: --start 2026-10-30   the integration's start day, to count wins before / after it (default 2026-10-01)
             --check ID,ID        print what was found for these contacts only
             --all                ALSO the wins that already have a date (the day the sync linked them, which can
                                  be later than the lead): lists every one whose GHL lead date is earlier

The lead date is the EARLIEST of: the day the GHL contact was added, and the day each of its cards was created
(any pipeline, any status). It also reads the contact's "Patient Created" field (the day the patient was made in
Oryx / Open Dental): a patient created BEFORE the lead was already a patient when the lead came in. When that field
is empty, the practice system itself is asked (read-only) when the patient was created, else their first completed
visit. The dashboard reads win_dates.json only for wins that have no date of their own;
contact_map.json is not touched, so the live sync works exactly as before. Only ids, dates and counts are printed.
"""
import json
import os
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime

CID = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else ""
SAVE = "--save" in sys.argv


def arg(name, default):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv and sys.argv.index(name) + 1 < len(sys.argv) else default


START = arg("--start", "2026-10-01")
CHECK = [c for c in (arg("--check", "") or "").split(",") if c]
ALL = "--all" in sys.argv

if os.environ.get("WINDATES_CHILD") != "1":
    if not CID:
        print(__doc__); sys.exit(1)
    sys.path.insert(0, os.getcwd())
    import launcher
    launcher.load_encrypted_store(os.environ)   # the keys kept in the encrypted store, as the server loads them
    ids = list(dict.fromkeys(launcher.clinic_ids(os.environ) + [CID]))
    env = launcher.child_environment(CID, ids, os.environ, 0, "/tmp/windates_data")
    env["WINDATES_CHILD"] = "1"
    env["PYTHONPATH"] = os.getcwd()
    sys.exit(subprocess.run([sys.executable, __file__] + sys.argv[1:], env=env).returncode)

import requests

import config
import envconfig
envconfig.apply()
from ghl_client import GHLClient

g = GHLClient()
_PMS = []


def pms_created(pat_num):
    """When the patient was created in Oryx / Open Dental (read-only), "" if it can't say."""
    if not pat_num:
        return ""
    try:
        if not _PMS:
            import pms
            _PMS.append(pms.make_client())
        c = _PMS[0]
        made = day(c.patient_created_at(pat_num)) if hasattr(c, "patient_created_at") else ""
        return made or first_visit(c, pat_num)
    except Exception:
        return ""


def first_visit(c, pat_num):
    """The patient's first COMPLETED visit ever (a patient with no creation date, e.g. one from 2008), or ""."""
    try:
        page = c.get_appointments(date_start="2000-01-01", date_end=datetime.now().strftime("%Y-%m-%d"),
                                  pat_num=int(pat_num))
    except TypeError:
        return ""          # a client that can't ask for one patient: not worth reading every appointment
    done = sorted(str(a.get("AptDateTime") or "")[:10] for a in page or []
                  if str(a.get("PatNum")) == str(pat_num) and str(a.get("AptDateTime") or "")[:4] > "1900"
                  and (a.get("AptStatus") == "Complete"
                       or any(str(k).lower() == "confirmed" and str(v).strip().lower() == "arrived"
                              for k, v in a.items())))
    return done[0] if done else ""
DIR = os.environ.get("WINDATES_DIR") or f"/var/data/{CID}"     # the nightly job passes the clinic's own folder


def call(method, url, **kw):
    r = None
    for attempt in range(6):
        try:
            r = requests.request(method, url, headers=g.headers, timeout=45, **kw)
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout):
            time.sleep(5 * (attempt + 1)); continue
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(8 * (attempt + 1)); continue
        time.sleep(0.12)
        return r
    return r


def day(v):
    """A GHL date (ISO text or milliseconds) as YYYY-MM-DD, or ''."""
    if v in (None, ""):
        return ""
    try:
        if isinstance(v, (int, float)) or str(v).isdigit():
            return datetime.utcfromtimestamp(int(v) / 1000).date().isoformat()
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        return str(v)[:10]


def patient_created_fields():
    """[(id, dataType)] of the contact fields named "Patient Created ...", Date fields first."""
    r = call("GET", f"{g.base_url}/locations/{config.GHL_LOCATION_ID}/customFields", params={"model": "contact"})
    out = []
    for f in (r.json().get("customFields") or []) if r is not None and r.status_code < 400 else []:
        if "patient created" in str(f.get("name", "")).lower():
            out.append((f.get("id"), str(f.get("dataType") or "").upper()))
    return sorted(out, key=lambda x: "DATE" not in x[1])


PC_FIELDS = []


def patient_created(contact):
    """The contact's Patient Created day ("" if empty)."""
    vals = {f.get("id"): f.get("value", f.get("fieldValue")) for f in contact.get("customFields") or []}
    for fid, _ in PC_FIELDS:
        d = day(vals.get(fid))
        if d:
            return d
    return ""


def lead_date(cid):
    """(earliest date, where it came from, contact added, [card dates], patient created) or raises when GHL can't
    be read."""
    r = call("GET", f"{g.base_url}/contacts/{cid}")
    if r is None or r.status_code >= 400:
        raise RuntimeError(f"contact not readable (HTTP {getattr(r, 'status_code', '?')})")
    contact = r.json().get("contact") or {}
    added = day(contact.get("dateAdded"))
    pc = patient_created(contact)
    r = call("GET", f"{g.base_url}/opportunities/search",
             params={"location_id": config.GHL_LOCATION_ID, "contact_id": cid, "status": "all", "limit": 100})
    if r is None or r.status_code >= 400:
        raise RuntimeError(f"cards not readable (HTTP {getattr(r, 'status_code', '?')})")
    cards = sorted(d for d in (day(o.get("createdAt")) for o in r.json().get("opportunities") or []) if d)
    options = [(d, "card") for d in cards[:1]] + [(added, "contact")] * bool(added)
    if not options:
        return "", "", added, cards, pc
    best = min(options)
    return best[0], best[1], added, cards, pc


def main():
    cm = json.load(open(f"{DIR}/contact_map.json"))
    PC_FIELDS[:] = patient_created_fields()
    print(f"Patient Created field(s) in GHL: {', '.join(f'{i} ({t.lower()})' for i, t in PC_FIELDS) or 'NONE'}")
    todo = [k for k, v in cm.items() if isinstance(v, dict) and v.get("status") == "new" and (ALL or not v.get("since"))]
    linked = {k: str(cm[k].get("since") or "")[:10] for k in todo}
    if CHECK:
        todo = [k for k in todo if k in CHECK] + [k for k in CHECK if k not in todo and print(f"{k}: not an undated win")]
    print(f"{CID}: {len(todo)} marketing win(s){'' if ALL else ' with no date'}. Integration start: {START}. "
          f"{'Saving to win_dates.json.' if SAVE else 'DRY RUN: nothing is saved.'}\n")
    found, failed, months, src, earlier, pcs = {}, [], Counter(), Counter(), [], []
    pms_used = [0]
    for i, k in enumerate(todo, 1):
        try:
            d, where, added, cards, pc = lead_date(k)
            if not pc:
                pc = pms_created(cm.get(k, {}).get("pat_num"))
                pms_used[0] += bool(pc)
        except RuntimeError as e:
            failed.append(f"{k}: {e}")
            continue
        if not d:
            failed.append(f"{k}: no date in GHL")
            continue
        found[k] = {"lead": d, "from": where}
        if pc:
            found[k]["patient_created"] = pc
            pcs.append((pc, d, k))
        if ALL and linked[k] and d < linked[k]:
            earlier.append((d, linked[k], k))
        months[d[:7]] += 1
        src[where] += 1
        if CHECK:
            print(f"{k}: lead {d} (from the {where})   contact added {added or '?'}   cards created {', '.join(cards) or 'none'}"
                  f"   patient created {pc or '-'}")
        elif i % 25 == 0:
            print(f"  ... {i} / {len(todo)}")
    before = sum(1 for v in found.values() if v["lead"] < START)
    print(f"\nFound a date for {len(found)} of {len(todo)} (from a card: {src['card']}, from the contact: {src['contact']})")
    print(f"  lead BEFORE {START}: {before}      lead on or after {START}: {len(found) - before}")
    print("  by month of the lead:")
    for m in sorted(months):
        print(f"    {m}: {months[m]}")
    already = [x for x in pcs if x[0] < x[1]]
    print(f"\nPatient created date known for {len(pcs)} of {len(found)} "
          f"(from GHL's field: {len(pcs) - pms_used[0]}, asked the practice system: {pms_used[0]}). Already a patient when the lead came in "
          f"(patient created before the lead): {len(already)}"
          f"   of them with a lead on or after {START}: {sum(1 for _, d, _ in already if d >= START)}")
    if ALL:
        print(f"\nWins whose GHL lead came BEFORE the day the sync linked them: {len(earlier)}")
        print(f"  of them, the lead came before {START} while the sync linked them on or after it: "
              f"{sum(1 for d, l, _ in earlier if d < START <= l)}")
        print(f"  linked in November but the lead was Oct 30-31: "
              f"{sum(1 for d, l, _ in earlier if '2026-10-30' <= d <= '2026-10-31' and l >= '2026-11-01')}")
        for d, l, k in sorted(earlier)[:40]:
            print(f"  {k}  lead {d}  linked {l}")
    if failed:
        print(f"\nNot found ({len(failed)}):")
        for line in failed[:20]:
            print("  " + line)
    if SAVE and found:
        path = f"{DIR}/win_dates.json"
        old = {}
        if os.path.exists(path):
            old = json.load(open(path))
        old.update(found)
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(old, f)
        os.replace(tmp, path)
        print(f"\nSaved {len(found)} date(s) to {path}. contact_map.json was not changed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
